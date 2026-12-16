"""Huddle web app: pages, forms and the small JSON API the draft room uses."""
from __future__ import annotations

import json
import logging
import os
import secrets
import threading
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlparse
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from . import __version__, auth, db, league, nfl, plexauth, scoring, worker
from .league import RuleError

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("huddle")

HERE = Path(__file__).parent
TZ = ZoneInfo(os.environ.get("TZ", "America/New_York") or "America/New_York")
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").rstrip("/")

templates = Jinja2Templates(directory=str(HERE / "templates"))


def _kick(iso):
    if not iso:
        return ""
    d = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(TZ)
    return d.strftime("%a %-I:%M %p")


def _ago(iso):
    if not iso:
        return ""
    d = datetime.fromisoformat(iso.replace(" ", "T"))
    if d.tzinfo is None:
        d = d.replace(tzinfo=ZoneInfo("UTC"))
    return d.astimezone(TZ).strftime("%b %-d, %-I:%M %p")


templates.env.filters["kick"] = _kick
templates.env.filters["when"] = _ago
templates.env.filters["pts"] = lambda v: f"{v:.2f}" if isinstance(v, (int, float)) else "–"
templates.env.globals["version"] = __version__
templates.env.filters["wk"] = nfl.week_short
templates.env.filters["wkname"] = nfl.week_name
templates.env.globals["asset_v"] = __import__("hashlib").sha1(
    b"".join((HERE / "static" / f).read_bytes() for f in ("style.css", "draft.js"))).hexdigest()[:10]


class LoginRequired(Exception):
    pass


class Forbidden(Exception):
    pass


@asynccontextmanager
async def lifespan(app):
    db.init()
    stop = threading.Event()
    threads = []
    if os.environ.get("HUDDLE_WORKER", "1") != "0":
        for fn in (worker.draft_loop, worker.nfl_loop):
            t = threading.Thread(target=fn, args=(stop,), daemon=True, name=fn.__name__)
            t.start()
            threads.append(t)
    yield
    stop.set()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def same_origin_posts(request: Request, call_next):
    """Refuse cross-site form posts (the session cookie is SameSite=Lax as a second layer)."""
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        src = request.headers.get("origin") or request.headers.get("referer")
        host = request.headers.get("host", "")
        if not src or urlparse(src).netloc != host:
            return HTMLResponse("Cross-site request blocked.", status_code=403)
    resp = await call_next(request)
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    return resp


app.add_middleware(SessionMiddleware, secret_key=auth.secret_key(), session_cookie="huddle",
                   max_age=60 * 60 * 24 * 30, same_site="lax",
                   https_only=os.environ.get("COOKIE_SECURE", "false").lower() == "true")
app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")


@app.exception_handler(LoginRequired)
async def _login_required(request: Request, exc):
    return RedirectResponse("/login?next=" + quote(str(request.url.path)), status_code=303)


@app.exception_handler(Forbidden)
async def _forbidden(request: Request, exc):
    return render(request, "message.html", {"title": "Not allowed", "text": str(exc) or "You can't open that."},
                  status=403)


# ---------------------------------------------------------------- helpers

def user_of(request: Request):
    uid = request.session.get("uid")
    if not uid:
        return None
    with db.ro() as con:
        row = con.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    return dict(row) if row else None


def need_user(request: Request) -> dict:
    u = user_of(request)
    if not u:
        raise LoginRequired()
    return u


def flash(request: Request, text: str, kind: str = "ok"):
    request.session.setdefault("flash", []).append([kind, text])


def render(request: Request, name: str, ctx: dict | None = None, status: int = 200):
    ctx = dict(ctx or {})
    ctx.setdefault("user", user_of(request))
    ctx["request"] = request
    ctx["flashes"] = request.session.pop("flash", [])
    return templates.TemplateResponse(request, name, ctx, status_code=status)


def back(url: str):
    return RedirectResponse(url, status_code=303)


def users_count() -> int:
    with db.ro() as con:
        return con.execute("SELECT COUNT(*) FROM users").fetchone()[0]


def plex_enabled() -> bool:
    env = os.environ.get("PLEX_SIGNIN")
    if env is not None and env != "":
        return env.lower() == "true"
    return bool(db.get_setting("plex_signin", True))


def open_signup() -> bool:
    return bool(db.get_setting("open_signup", False))


def league_ctx(con, request: Request, league_id: int, user: dict):
    lg = league.load(con, league_id)
    if not lg:
        raise Forbidden("That league doesn't exist.")
    ts = league.teams(con, league_id)
    mine = next((t for t in ts if t["user_id"] == user["id"]), None)
    is_comm = lg["commissioner_id"] == user["id"] or bool(user["is_admin"])
    if not mine and not is_comm:
        raise Forbidden("You're not in that league.")
    return lg, ts, mine, is_comm


def login(request: Request, uid: int):
    request.session.clear()
    request.session["uid"] = uid


# ---------------------------------------------------------------- auth pages

@app.get("/healthz")
def healthz():
    return {"ok": True, "version": __version__}


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "/"):
    if users_count() == 0:
        return back("/signup")
    return render(request, "login.html", {"next": next, "plex": plex_enabled()})


@app.post("/login")
def login_post(request: Request, username: str = Form(...), password: str = Form(...), next: str = Form("/")):
    username = username.strip()
    ip = request.client.host if request.client else "?"
    if auth.login_blocked(username, ip):
        flash(request, "Too many failed sign-ins. Wait 15 minutes and try again.", "err")
        return back("/login?next=" + quote(auth.safe_next(next)))
    with db.ro() as con:
        u = con.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    if not auth.check_password(password, u["password_hash"] if u else None):
        auth.record_failure(username, ip)
        flash(request, "That username and password don't match.", "err")
        return back("/login?next=" + quote(auth.safe_next(next)))
    auth.clear_failures(username)
    login(request, u["id"])
    return back(auth.safe_next(next))


@app.post("/logout")
def logout(request: Request):
    request.session.clear()
    return back("/login")


def invite_league(code: str | None):
    if not code:
        return None
    with db.ro() as con:
        row = con.execute("SELECT id, name FROM leagues WHERE invite_code=?", (code,)).fetchone()
    return dict(row) if row else None


@app.get("/signup", response_class=HTMLResponse)
def signup_page(request: Request, invite: str = ""):
    first = users_count() == 0
    inv = invite_league(invite)
    if not first and not inv and not open_signup():
        return render(request, "message.html", {"title": "Invite only",
                      "text": "Ask a league commissioner for an invite link to create an account."})
    return render(request, "signup.html", {"first": first, "invite": invite, "league": inv, "plex": plex_enabled()})


@app.post("/signup")
def signup_post(request: Request, username: str = Form(...), display_name: str = Form(""),
                password: str = Form(...), invite: str = Form("")):
    first = users_count() == 0
    inv = invite_league(invite)
    if not first and not inv and not open_signup():
        raise Forbidden("Sign-up needs an invite link.")
    username = username.strip()
    if not username or len(username) > 40 or len(password) < 8:
        flash(request, "Pick a username and a password of at least 8 characters.", "err")
        return back("/signup?invite=" + quote(invite))
    try:
        with db.tx() as con:
            cur = con.execute("INSERT INTO users(username, display_name, password_hash, is_admin) VALUES(?,?,?,?)",
                              (username, display_name.strip() or username, auth.hash_password(password), int(first)))
            uid = cur.lastrowid
    except Exception:
        flash(request, "That username is taken.", "err")
        return back("/signup?invite=" + quote(invite))
    login(request, uid)
    if inv:
        return back(f"/join/{invite}")
    return back("/")


@app.get("/auth/plex/start")
def plex_start(request: Request, invite: str = ""):
    if not plex_enabled():
        raise Forbidden("Plex sign-in is turned off.")
    client_id = db.get_setting("plex_client_id")
    if not client_id:
        client_id = str(uuid.uuid4())
        db.set_setting("plex_client_id", client_id)
    pin = plexauth.create_pin(client_id)
    request.session["plex_pin"] = pin
    request.session["plex_invite"] = invite
    base = PUBLIC_URL or str(request.base_url).rstrip("/")
    return RedirectResponse(plexauth.auth_url(client_id, pin["code"], f"{base}/auth/plex/done"), status_code=303)


@app.get("/auth/plex/done")
def plex_done(request: Request):
    pin = request.session.pop("plex_pin", None)
    invite = request.session.pop("plex_invite", "")
    client_id = db.get_setting("plex_client_id")
    if not pin or not client_id:
        return back("/login")
    token = plexauth.check_pin(client_id, pin["id"], pin["code"])
    if not token:
        flash(request, "Plex didn't confirm the sign-in. Try again.", "err")
        return back("/login")
    info = plexauth.user_info(client_id, token)
    plex_id = str(info.get("id") or info.get("uuid"))
    with db.tx() as con:
        u = con.execute("SELECT * FROM users WHERE plex_id=?", (plex_id,)).fetchone()
        if u:
            uid = u["id"]
        else:
            first = con.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
            if not first and not invite_league(invite) and not open_signup():
                uid = None
            else:
                base = info.get("username") or info.get("title") or "plex-user"
                name = base
                n = 2
                while con.execute("SELECT 1 FROM users WHERE username=?", (name,)).fetchone():
                    name = f"{base}{n}"
                    n += 1
                uid = con.execute(
                    "INSERT INTO users(username, display_name, plex_id, plex_username, is_admin) VALUES(?,?,?,?,?)",
                    (name, info.get("friendlyName") or info.get("title") or name, plex_id,
                     info.get("username"), int(first))).lastrowid
    if not uid:
        return render(request, "message.html", {"title": "Invite only",
                      "text": "There's no Huddle account for that Plex user yet. Open your league invite link first."})
    login(request, uid)
    return back(f"/join/{invite}" if invite else "/")


# ---------------------------------------------------------------- account & home

@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    u = need_user(request)
    with db.ro() as con:
        rows = con.execute(
            "SELECT l.*, t.id AS team_id, t.name AS team_name FROM leagues l "
            "LEFT JOIN teams t ON t.league_id=l.id AND t.user_id=? "
            "WHERE t.id IS NOT NULL OR l.commissioner_id=? ORDER BY l.season DESC, l.id DESC",
            (u["id"], u["id"])).fetchall()
        leagues = []
        for r in rows:
            lg = league.load(con, r["id"])
            info = dict(r)
            info["teams"] = con.execute("SELECT COUNT(*) FROM teams WHERE league_id=?", (r["id"],)).fetchone()[0]
            info["week"] = league.current_week(lg)
            leagues.append(info)
    return render(request, "home.html", {"leagues": leagues, "state": nfl.state()})


@app.get("/account", response_class=HTMLResponse)
def account(request: Request):
    return render(request, "account.html", {"u": need_user(request)})


@app.post("/account")
def account_post(request: Request, display_name: str = Form(""), current: str = Form(""), new: str = Form("")):
    u = need_user(request)
    with db.tx() as con:
        if display_name.strip():
            con.execute("UPDATE users SET display_name=? WHERE id=?", (display_name.strip()[:60], u["id"]))
        if new:
            if u["password_hash"] and not auth.check_password(current, u["password_hash"]):
                flash(request, "Your current password is wrong.", "err")
                return back("/account")
            if len(new) < 8:
                flash(request, "Use at least 8 characters.", "err")
                return back("/account")
            con.execute("UPDATE users SET password_hash=? WHERE id=?", (auth.hash_password(new), u["id"]))
    flash(request, "Saved.")
    return back("/account")


# ---------------------------------------------------------------- leagues

@app.get("/leagues/new", response_class=HTMLResponse)
def new_league(request: Request):
    need_user(request)
    st = nfl.state()
    return render(request, "league_new.html", {"state": st, "slot_types": league.SLOT_TYPES})


@app.post("/leagues/new")
def new_league_post(request: Request, name: str = Form(...), team_name: str = Form(""), plays: str = Form(""),
                    size: int = Form(10),
                    scoring_preset: str = Form("half"), start_week: int = Form(1), regular_weeks: int = Form(14),
                    playoff_teams: int = Form(4), pick_seconds: int = Form(90), bench_size: int = Form(6),
                    slots: str = Form(",".join(league.DEFAULT_SLOTS)), season: int = Form(0)):
    u = need_user(request)
    st = nfl.state()
    season = season or st["season"]
    slot_list = [s.strip().upper() for s in slots.split(",") if s.strip()]
    if not slot_list or any(s not in league.ELIGIBLE for s in slot_list):
        flash(request, "Starting slots can only use " + ", ".join(league.SLOT_TYPES) + ".", "err")
        return back("/leagues/new")
    rounds = {0: 0, 2: 1, 4: 2, 6: 3, 8: 3}.get(playoff_teams, 2)
    if not (1 <= start_week <= nfl.LAST_WEEK) or regular_weeks < 1 or start_week + regular_weeks - 1 + rounds > nfl.LAST_WEEK:
        flash(request, "The season plus playoffs has to end by the Super Bowl (NFL weeks 1–18, then Wild Card, "
                       "Divisional, Conference and Super Bowl).", "err")
        return back("/leagues/new")
    size = max(2, min(20, size))
    with db.tx() as con:
        lid = con.execute(
            "INSERT INTO leagues(name, season, size, commissioner_id, invite_code, roster_slots, bench_size, "
            "scoring, scoring_preset, start_week, regular_weeks, playoff_teams, pick_seconds) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (name.strip()[:60] or "My league", season, size, u["id"], league.new_invite_code(), json.dumps(slot_list),
             max(0, min(12, bench_size)), json.dumps(scoring.PRESETS.get(scoring_preset, scoring.PRESETS["half"])),
             scoring_preset, start_week, regular_weeks, playoff_teams, max(0, min(600, pick_seconds)))).lastrowid
        if plays:
            con.execute("INSERT INTO teams(league_id, user_id, name) VALUES(?,?,?)",
                        (lid, u["id"], team_name.strip()[:40] or f"{u['display_name']}'s team"))
        league.log_tx(con, lid, None, "note", f"{u['display_name']} created the league"
                      + ("." if plays else " and is running it as commissioner only."))
    if start_week < st["week"] and season == st["season"]:
        threading.Thread(target=worker.backfill, args=(season, st["week"]), daemon=True).start()
    return back(f"/league/{lid}")


@app.get("/join/{code}", response_class=HTMLResponse)
def join_page(request: Request, code: str):
    inv = invite_league(code)
    if not inv:
        return render(request, "message.html", {"title": "Link expired", "text": "That invite link isn't valid any more."})
    u = user_of(request)
    if not u:
        return back(f"/signup?invite={quote(code)}") if users_count() else back("/signup")
    with db.ro() as con:
        lg = league.load(con, inv["id"])
        mine = con.execute("SELECT id FROM teams WHERE league_id=? AND user_id=?", (lg["id"], u["id"])).fetchone()
        count = con.execute("SELECT COUNT(*) FROM teams WHERE league_id=?", (lg["id"],)).fetchone()[0]
        bots = con.execute("SELECT id, name FROM teams WHERE league_id=? AND user_id IS NULL", (lg["id"],)).fetchall()
    if mine:
        return back(f"/league/{lg['id']}")
    return render(request, "join.html", {"lg": lg, "code": code, "full": count >= lg["size"] and not bots,
                                         "bots": [dict(b) for b in bots]})


@app.post("/join/{code}")
def join_post(request: Request, code: str, team_name: str = Form(""), take: int = Form(0)):
    u = need_user(request)
    inv = invite_league(code)
    if not inv:
        raise Forbidden("That invite link isn't valid any more.")
    with db.tx() as con:
        lg = league.load(con, inv["id"])
        if con.execute("SELECT 1 FROM teams WHERE league_id=? AND user_id=?", (lg["id"], u["id"])).fetchone():
            return back(f"/league/{lg['id']}")
        if take:
            bot = con.execute("SELECT * FROM teams WHERE id=? AND league_id=? AND user_id IS NULL",
                              (take, lg["id"])).fetchone()
            if not bot:
                raise Forbidden("That team is already taken.")
            con.execute("UPDATE teams SET user_id=?, name=?, autodraft=0 WHERE id=?",
                        (u["id"], team_name.strip()[:40] or bot["name"], bot["id"]))
        else:
            count = con.execute("SELECT COUNT(*) FROM teams WHERE league_id=?", (lg["id"],)).fetchone()[0]
            if count >= lg["size"] or lg["draft_status"] != "predraft":
                flash(request, "The league is full. Ask the commissioner to free a spot.", "err")
                return back(f"/join/{code}")
            con.execute("INSERT INTO teams(league_id, user_id, name) VALUES(?,?,?)",
                        (lg["id"], u["id"], team_name.strip()[:40] or f"{u['display_name']}'s team"))
        league.log_tx(con, lg["id"], None, "note", f"{u['display_name']} joined.")
    return back(f"/league/{lg['id']}")


@app.get("/league/{lid}", response_class=HTMLResponse)
def league_home(request: Request, lid: int, week: int = 0):
    u = need_user(request)
    with db.tx() as con:
        lg, ts, mine, is_comm = league_ctx(con, request, lid, u)
        cur = league.current_week(lg)
        week = week or max(lg["start_week"], min(cur, lg["last_week"]))
        tmap = {t["id"]: t for t in ts}
        games = []
        live = False
        if lg["draft_status"] == "done":
            league.advance_playoffs(con, lg)
            for m in league.matchups(con, lid, week):
                h_pts, h_proj, _ = league.team_score(con, lg, m["home_team"], week, True)
                a = (league.team_score(con, lg, m["away_team"], week, True) if m["away_team"] else (None, None, None))
                games.append({"m": m, "home": tmap.get(m["home_team"]), "away": tmap.get(m["away_team"]),
                              "hp": h_pts, "hproj": h_proj, "ap": a[0], "aproj": a[1]})
            live = nfl.any_live(con, lg["season"], week)
        table = league.standings(con, lg)
        champ = league.champion(con, lg)
        activity = [dict(r) for r in con.execute(
            "SELECT x.*, t.name AS team FROM transactions x LEFT JOIN teams t ON t.id=x.team_id "
            "WHERE x.league_id=? ORDER BY x.id DESC LIMIT 15", (lid,))]
        complete = nfl.week_complete(con, lg["season"], week)
    phase = ("Regular season" if week <= lg["last_regular_week"] else
             ("Championship" if week == lg["last_week"] else "Playoffs"))
    base = PUBLIC_URL or str(request.base_url).rstrip("/")
    return render(request, "league.html", {
        "lg": lg, "teams": ts, "mine": mine, "is_comm": is_comm, "week": week, "cur": cur, "games": games,
        "table": table, "activity": activity, "live": live, "phase": phase, "complete": complete,
        "champ": tmap.get(champ), "invite_url": f"{base}/join/{lg['invite_code']}",
        "weeks": list(range(lg["start_week"], lg["last_week"] + 1))})


@app.get("/league/{lid}/team/{tid}", response_class=HTMLResponse)
def team_page(request: Request, lid: int, tid: int, week: int = 0):
    u = need_user(request)
    with db.tx() as con:
        lg, ts, mine, is_comm = league_ctx(con, request, lid, u)
        team = next((t for t in ts if t["id"] == tid), None)
        if not team:
            raise Forbidden("No such team.")
        cur = league.current_week(lg)
        if not week:
            week = max(lg["start_week"], min(cur, lg["last_week"])) if lg["draft_status"] == "done" else cur
        can_edit = (mine and mine["id"] == tid) or is_comm
        rost = league.roster(con, tid)
        total = proj = 0
        rows = []
        if lg["draft_status"] == "done":
            total, proj, rows = league.team_score(con, lg, tid, week, True)
        starters = {r["player"]["id"] for r in rows if r["player"]}
        lk = league.locks(con, lg, week, rost)
        games = nfl.games_for_week(con, lg["season"], week)
        ids = [p["id"] for p in rost]
        actual = nfl.stats_for(con, lg["season"], week, ids)
        projs = nfl.stats_for(con, lg["season"], week, ids, "proj")
        bench = []
        for p in rost:
            if p["id"] in starters:
                continue
            bench.append({"player": p, "game": games.get(p["team"]), "bye": games.get(p["team"]) is None,
                          "points": scoring.points(actual.get(p["id"]), lg["scoring"], p["position"]),
                          "proj": scoring.points(projs.get(p["id"]), lg["scoring"], p["position"])})
        for r in rows:
            r["locked"] = bool(r["player"] and lk.get(r["player"]["id"]))
        options = {i: [p for p in rost if p["position"] in league.ELIGIBLE[s]] for i, s in enumerate(lg["roster_slots"])}
    return render(request, "team.html", {
        "lg": lg, "team": team, "mine": mine, "is_comm": is_comm, "week": week, "cur": cur, "rows": rows,
        "bench": bench, "total": total, "proj": proj, "can_edit": can_edit and week >= cur, "options": options,
        "locks": lk, "teams": ts, "weeks": list(range(lg["start_week"], lg["last_week"] + 1)),
        "roster_count": len(rost)})


@app.post("/league/{lid}/team/{tid}/lineup")
async def lineup_post(request: Request, lid: int, tid: int):
    u = need_user(request)
    form = await request.form()
    week = int(form.get("week", 0))
    with db.tx() as con:
        lg, ts, mine, is_comm = league_ctx(con, request, lid, u)
        if not ((mine and mine["id"] == tid) or is_comm):
            raise Forbidden("That's not your team.")
        try:
            if form.get("auto"):
                league.auto_set_lineup(con, lg, tid, week)
                flash(request, "Lineup set to the best projected players.")
            else:
                new = [form.get(f"slot{i}") or None for i in range(len(lg["roster_slots"]))]
                league.set_lineup(con, lg, tid, week, new)
                flash(request, "Lineup saved.")
        except RuleError as e:
            flash(request, str(e), "err")
    return back(f"/league/{lid}/team/{tid}?week={week}")


@app.post("/league/{lid}/team/{tid}/settings")
def team_settings(request: Request, lid: int, tid: int, name: str = Form("")):
    u = need_user(request)
    with db.tx() as con:
        lg, ts, mine, is_comm = league_ctx(con, request, lid, u)
        if not ((mine and mine["id"] == tid) or is_comm):
            raise Forbidden("That's not your team.")
        if name.strip():
            con.execute("UPDATE teams SET name=? WHERE id=?", (name.strip()[:40], tid))
    flash(request, "Team saved.")
    return back(f"/league/{lid}/team/{tid}")


@app.get("/league/{lid}/matchup/{mid}", response_class=HTMLResponse)
def matchup_page(request: Request, lid: int, mid: int):
    u = need_user(request)
    with db.tx() as con:
        lg, ts, mine, is_comm = league_ctx(con, request, lid, u)
        m = con.execute("SELECT * FROM matchups WHERE id=? AND league_id=?", (mid, lid)).fetchone()
        if not m:
            raise Forbidden("No such matchup.")
        tmap = {t["id"]: t for t in ts}
        sides = []
        for tid in (m["home_team"], m["away_team"]):
            if tid:
                total, proj, rows = league.team_score(con, lg, tid, m["week"], True)
                sides.append({"team": tmap[tid], "total": total, "proj": proj, "rows": rows})
        live = nfl.any_live(con, lg["season"], m["week"])
        complete = nfl.week_complete(con, lg["season"], m["week"])
    return render(request, "matchup.html", {"lg": lg, "m": dict(m), "sides": sides, "live": live,
                                            "complete": complete, "mine": mine, "is_comm": is_comm})


@app.get("/league/{lid}/schedule", response_class=HTMLResponse)
def schedule_page(request: Request, lid: int):
    u = need_user(request)
    with db.tx() as con:
        lg, ts, mine, is_comm = league_ctx(con, request, lid, u)
        tmap = {t["id"]: t for t in ts}
        results = league.weekly_results(con, lg)
        weeks = []
        for w in range(lg["start_week"], lg["last_week"] + 1):
            ms = league.matchups(con, lid, w)
            scores = {(h, a): (hp, ap) for h, a, hp, ap in results.get(w, [])}
            weeks.append({"week": w, "playoff": w > lg["last_regular_week"], "final": w in results,
                          "games": [{"m": m, "home": tmap.get(m["home_team"]), "away": tmap.get(m["away_team"]),
                                     "score": scores.get((m["home_team"], m["away_team"]))} for m in ms]})
    return render(request, "schedule.html", {"lg": lg, "weeks": weeks, "mine": mine, "is_comm": is_comm})


def season_points(con, lg, ids) -> dict:
    ids = list(ids)
    if not ids:
        return {}
    out = {i: 0.0 for i in ids}
    pos = {r["id"]: r["position"] for r in con.execute(
        f"SELECT id, position FROM players WHERE id IN ({','.join('?' * len(ids))})", ids)}
    for r in con.execute(f"SELECT player_id, data FROM stats WHERE season=? AND kind='actual' AND "
                         f"player_id IN ({','.join('?' * len(ids))})", (lg["season"], *ids)):
        out[r["player_id"]] += scoring.points(json.loads(r["data"]), lg["scoring"], pos.get(r["player_id"]))
    return {k: round(v, 1) for k, v in out.items()}


@app.get("/league/{lid}/players", response_class=HTMLResponse)
def players_page(request: Request, lid: int, pos: str = "", q: str = "", sort: str = "rank"):
    u = need_user(request)
    with db.ro() as con:
        lg, ts, mine, is_comm = league_ctx(con, request, lid, u)
        week = league.current_week(lg)
        players = league.available_players(con, lg, pos or None, q.strip() or None, limit=300 if sort != "rank" else 75)
        ids = [p["id"] for p in players]
        sp = season_points(con, lg, ids)
        proj = league.projections(con, lg, week, ids)
        games = nfl.games_for_week(con, lg["season"], week)
        for p in players:
            p["season_pts"] = sp.get(p["id"], 0)
            p["proj"] = proj.get(p["id"], 0)
            p["game"] = games.get(p["team"])
        if sort == "points":
            players.sort(key=lambda p: -p["season_pts"])
        elif sort == "proj":
            players.sort(key=lambda p: -p["proj"])
        players = players[:75]
        my_roster = league.roster(con, mine["id"]) if mine else []
    return render(request, "players.html", {"lg": lg, "players": players, "pos": pos, "q": q, "sort": sort,
                                            "mine": mine, "my_roster": my_roster, "week": week,
                                            "is_comm": is_comm})


@app.post("/league/{lid}/add")
def add_post(request: Request, lid: int, add: str = Form(""), drop: str = Form("")):
    u = need_user(request)
    with db.tx() as con:
        lg, ts, mine, is_comm = league_ctx(con, request, lid, u)
        if not mine:
            raise Forbidden("You don't have a team in this league.")
        try:
            league.add_drop(con, lg, mine["id"], add or None, drop or None)
            flash(request, "Done.")
        except RuleError as e:
            flash(request, str(e), "err")
            return back(f"/league/{lid}/players")
    return back(f"/league/{lid}/team/{mine['id']}")


# ---------------------------------------------------------------- draft

@app.get("/league/{lid}/draft", response_class=HTMLResponse)
def draft_page(request: Request, lid: int):
    u = need_user(request)
    with db.ro() as con:
        lg, ts, mine, is_comm = league_ctx(con, request, lid, u)
    return render(request, "draft.html", {"lg": lg, "teams": ts, "mine": mine, "is_comm": is_comm})


@app.get("/api/league/{lid}/draft")
def draft_api(request: Request, lid: int, pos: str = "", q: str = ""):
    u = need_user(request)
    with db.ro() as con:
        lg, ts, mine, is_comm = league_ctx(con, request, lid, u)
        st = league.draft_state(con, lg)
        picks = [dict(r) for r in con.execute(
            "SELECT d.pick_no, d.round, d.team_id, d.auto, p.id AS player_id, p.name, p.position, p.team "
            "FROM draft_picks d JOIN players p ON p.id=d.player_id WHERE d.league_id=? ORDER BY d.pick_no", (lid,))]
        avail = league.available_players(con, lg, pos or None, q.strip() or None, limit=80)
        mine_roster = league.roster(con, mine["id"]) if mine else []
    import time as _t
    return {
        "status": lg["draft_status"], "paused": bool(lg["draft_paused"]), "order": lg["draft_order"] or [t["id"] for t in ts],
        "teams": {t["id"]: {"name": t["name"], "owner": t["owner"], "computer": t["user_id"] is None,
                            "autodraft": bool(t["autodraft"])} for t in ts},
        "rounds": lg["roster_size"], "state": st, "picks": picks,
        "seconds_left": max(0, int(lg["pick_deadline"] - _t.time())) if lg["pick_deadline"] and not lg["draft_paused"] else None,
        "pick_seconds": lg["pick_seconds"], "mine": mine["id"] if mine else None, "is_comm": is_comm,
        "available": [{"id": p["id"], "name": p["name"], "position": p["position"], "team": p["team"],
                       "rank": p["rank"], "injury": p["injury"]} for p in avail],
        "my_roster": [{"name": p["name"], "position": p["position"], "team": p["team"]} for p in mine_roster],
        "slots": lg["roster_slots"], "bench": lg["bench_size"],
    }


@app.post("/api/league/{lid}/draft/pick")
async def draft_pick(request: Request, lid: int):
    u = need_user(request)
    body = await request.json()
    with db.tx() as con:
        lg, ts, mine, is_comm = league_ctx(con, request, lid, u)
        st = league.draft_state(con, lg)
        team_id = st["on_clock"] if is_comm and body.get("for_team") else (mine["id"] if mine else None)
        try:
            p = league.make_pick(con, lg, team_id, str(body.get("player_id")))
        except RuleError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
    return {"ok": True, "player": p["name"]}


@app.post("/api/league/{lid}/draft/autodraft")
async def draft_autodraft(request: Request, lid: int):
    u = need_user(request)
    body = await request.json()
    with db.tx() as con:
        lg, ts, mine, is_comm = league_ctx(con, request, lid, u)
        if not mine:
            return JSONResponse({"error": "No team"}, status_code=400)
        con.execute("UPDATE teams SET autodraft=? WHERE id=?", (int(bool(body.get("on"))), mine["id"]))
    return {"ok": True}


@app.post("/league/{lid}/draft/{action}")
def draft_action(request: Request, lid: int, action: str):
    u = need_user(request)
    with db.tx() as con:
        lg, ts, mine, is_comm = league_ctx(con, request, lid, u)
        if not is_comm:
            raise Forbidden("Only the commissioner can do that.")
        try:
            if action == "start":
                league.start_draft(con, lg)
            elif action == "undo":
                league.undo_pick(con, lg)
            elif action in ("pause", "resume"):
                import time as _t
                paused = action == "pause"
                deadline = None if paused or not lg["pick_seconds"] else _t.time() + lg["pick_seconds"]
                con.execute("UPDATE leagues SET draft_paused=?, pick_deadline=? WHERE id=?", (int(paused), deadline, lid))
        except RuleError as e:
            flash(request, str(e), "err")
    return back(f"/league/{lid}/draft")


# ---------------------------------------------------------------- commissioner

@app.get("/league/{lid}/settings", response_class=HTMLResponse)
def settings_page(request: Request, lid: int):
    u = need_user(request)
    with db.ro() as con:
        lg, ts, mine, is_comm = league_ctx(con, request, lid, u)
    if not is_comm:
        raise Forbidden("Only the commissioner can change settings.")
    base = PUBLIC_URL or str(request.base_url).rstrip("/")
    return render(request, "settings.html", {"lg": lg, "teams": ts, "labels": scoring.LABELS, "mine": mine,
                                             "invite_url": f"{base}/join/{lg['invite_code']}",
                                             "slot_types": league.SLOT_TYPES})


@app.post("/league/{lid}/settings")
async def settings_post(request: Request, lid: int):
    u = need_user(request)
    form = await request.form()
    action = form.get("action", "save")
    with db.tx() as con:
        lg, ts, mine, is_comm = league_ctx(con, request, lid, u)
        if not is_comm:
            raise Forbidden("Only the commissioner can change settings.")
        pre = lg["draft_status"] == "predraft"
        if action == "save":
            name = (form.get("name") or lg["name"]).strip()[:60]
            pick_seconds = max(0, min(600, int(form.get("pick_seconds") or 0)))
            rules = {}
            for key in scoring.LABELS:
                try:
                    rules[key] = float(form.get(f"s_{key}", lg["scoring"].get(key, 0)))
                except ValueError:
                    rules[key] = lg["scoring"].get(key, 0)
            con.execute("UPDATE leagues SET name=?, pick_seconds=?, scoring=? WHERE id=?",
                        (name, pick_seconds, json.dumps(rules), lid))
            if pre:
                slots = [s.strip().upper() for s in str(form.get("slots", "")).split(",") if s.strip()]
                if slots and all(s in league.ELIGIBLE for s in slots):
                    con.execute("UPDATE leagues SET roster_slots=? WHERE id=?", (json.dumps(slots), lid))
                size = max(len(ts), 2, min(20, int(form.get("size") or lg["size"])))
                bench = max(0, min(12, int(form.get("bench_size") or 0)))
                sw = int(form.get("start_week") or lg["start_week"])
                rw = int(form.get("regular_weeks") or lg["regular_weeks"])
                pt = int(form.get("playoff_teams") or 0)
                rounds = {0: 0, 2: 1, 4: 2, 6: 3, 8: 3}.get(pt, 2)
                if 1 <= sw <= nfl.LAST_WEEK and rw >= 1 and sw + rw - 1 + rounds <= nfl.LAST_WEEK:
                    con.execute("UPDATE leagues SET size=?, bench_size=?, start_week=?, regular_weeks=?, "
                                "playoff_teams=? WHERE id=?", (size, bench, sw, rw, pt, lid))
                    st = nfl.state()
                    if sw < st["week"] and lg["season"] == st["season"]:
                        threading.Thread(target=worker.backfill, args=(lg["season"], st["week"]), daemon=True).start()
                else:
                    flash(request, "Season weeks didn't fit before the Super Bowl, so they weren't changed.", "err")
            flash(request, "Settings saved.")
        elif action == "add_bot":
            n = con.execute("SELECT COUNT(*) FROM teams WHERE league_id=?", (lid,)).fetchone()[0]
            if not pre or n >= lg["size"]:
                flash(request, "The league is full (or the draft has started).", "err")
            else:
                names = ["Blitz Bots", "Hail Marys", "Red Zone Robots", "Pocket Passers", "Two-Minute Drill",
                         "Gridiron Ghosts", "Fourth & Long", "Audible Androids", "Pick Sixers", "End Zone Elite",
                         "Sack Masters", "Wildcat Wizards", "Onside Kicks", "Play Action Pros", "Screen Pass Society"]
                used = {t["name"] for t in ts}
                nm = next((x for x in names if x not in used), f"Computer {n + 1}")
                con.execute("INSERT INTO teams(league_id, user_id, name, autodraft) VALUES(?,?,?,1)", (lid, None, nm))
        elif action == "fill_bots":
            n = con.execute("SELECT COUNT(*) FROM teams WHERE league_id=?", (lid,)).fetchone()[0]
            names = ["Blitz Bots", "Hail Marys", "Red Zone Robots", "Pocket Passers", "Two-Minute Drill",
                     "Gridiron Ghosts", "Fourth & Long", "Audible Androids", "Pick Sixers", "End Zone Elite",
                     "Sack Masters", "Wildcat Wizards", "Onside Kicks", "Play Action Pros", "Screen Pass Society",
                     "Hurry-Up Heroes", "Goal Line Stand", "Nickel Package", "Prevent Defense"]
            used = {t["name"] for t in ts}
            free = [x for x in names if x not in used]
            while pre and n < lg["size"] and free:
                con.execute("INSERT INTO teams(league_id, user_id, name, autodraft) VALUES(?,?,?,1)",
                            (lid, None, free.pop(0)))
                n += 1
        elif action == "remove_team":
            tid = int(form.get("team_id") or 0)
            if pre and tid and tid != (mine or {}).get("id"):
                con.execute("DELETE FROM teams WHERE id=? AND league_id=?", (tid, lid))
        elif action == "leave_team" and mine:
            if pre:
                con.execute("DELETE FROM teams WHERE id=?", (mine["id"],))
                league.log_tx(con, lid, None, "note", f"{u['display_name']} left their team and is commissioner only.")
            else:
                con.execute("UPDATE teams SET user_id=NULL, autodraft=1 WHERE id=?", (mine["id"],))
                league.log_tx(con, lid, mine["id"], "note", "is now computer-managed. The commissioner stepped away from it.")
            flash(request, "You're now commissioner only. You can still run everything here.")
        elif action == "join_team" and not mine:
            n = con.execute("SELECT COUNT(*) FROM teams WHERE league_id=?", (lid,)).fetchone()[0]
            if pre and n < lg["size"]:
                con.execute("INSERT INTO teams(league_id, user_id, name) VALUES(?,?,?)",
                            (lid, u["id"], (form.get("team_name") or "").strip()[:40] or f"{u['display_name']}'s team"))
                flash(request, "You have a team in this league now.")
            else:
                return back(f"/join/{lg['invite_code']}")
        elif action == "new_invite":
            con.execute("UPDATE leagues SET invite_code=? WHERE id=?", (league.new_invite_code(), lid))
            flash(request, "New invite link made. The old one no longer works.")
        elif action == "reschedule":
            if lg["draft_status"] == "done":
                league.generate_schedule(con, lg)
                flash(request, "Schedule regenerated.")
        elif action == "delete":
            if form.get("confirm") == lg["name"]:
                con.execute("DELETE FROM leagues WHERE id=?", (lid,))
                flash(request, "League deleted.")
                return back("/")
            flash(request, "Type the league name exactly to delete it.", "err")
    return back(f"/league/{lid}/settings")


# ---------------------------------------------------------------- admin

def need_admin(request: Request) -> dict:
    u = need_user(request)
    if not u["is_admin"]:
        raise Forbidden("Admins only.")
    return u


@app.get("/admin", response_class=HTMLResponse)
def admin_page(request: Request):
    need_admin(request)
    with db.ro() as con:
        users = [dict(r) for r in con.execute("SELECT * FROM users ORDER BY id")]
        counts = {"players": con.execute("SELECT COUNT(*) FROM players").fetchone()[0],
                  "games": con.execute("SELECT COUNT(*) FROM games").fetchone()[0],
                  "stats": con.execute("SELECT COUNT(*) FROM stats").fetchone()[0],
                  "leagues": con.execute("SELECT COUNT(*) FROM leagues").fetchone()[0]}
    return render(request, "admin.html", {
        "users": users, "counts": counts, "state": nfl.state(), "plex": plex_enabled(),
        "plex_env": os.environ.get("PLEX_SIGNIN", ""), "open_signup": open_signup(),
        "synced": {k: db.get_setting(k) for k in ("players_synced_at", "schedule_synced_at", "actual_synced", "proj_synced")},
        "temp": request.session.pop("temp_pw", None)})


@app.post("/admin")
def admin_post(request: Request, action: str = Form(...), user_id: int = Form(0),
               plex: str = Form(""), signup: str = Form("")):
    me = need_admin(request)
    if action == "settings":
        db.set_setting("plex_signin", plex == "on")
        db.set_setting("open_signup", signup == "on")
        flash(request, "Saved.")
    elif action == "sync":
        threading.Thread(target=worker.sync_now, daemon=True).start()
        flash(request, "Refreshing NFL data in the background. It takes a minute or two.")
    elif action == "reset" and user_id:
        pw = secrets.token_urlsafe(9)
        with db.tx() as con:
            con.execute("UPDATE users SET password_hash=? WHERE id=?", (auth.hash_password(pw), user_id))
        request.session["temp_pw"] = [user_id, pw]
    elif action in ("make_admin", "remove_admin") and user_id and user_id != me["id"]:
        with db.tx() as con:
            con.execute("UPDATE users SET is_admin=? WHERE id=?", (int(action == "make_admin"), user_id))
    elif action == "delete" and user_id and user_id != me["id"]:
        with db.tx() as con:
            if con.execute("SELECT 1 FROM leagues WHERE commissioner_id=?", (user_id,)).fetchone():
                flash(request, "That person runs a league. Delete the league first.", "err")
            else:
                con.execute("UPDATE teams SET user_id=NULL, autodraft=1 WHERE user_id=?", (user_id,))
                con.execute("DELETE FROM users WHERE id=?", (user_id,))
                flash(request, "User deleted. Their teams are now computer-managed.")
    return back("/admin")
