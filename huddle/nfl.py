"""Real NFL data, all free and keyless.

* Players, weekly stats and projections: the Sleeper API (api.sleeper.app).
* Schedule, kickoff times and live game state: ESPN's public scoreboard.
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timedelta, timezone

import requests

from . import db

log = logging.getLogger("huddle.nfl")

SLEEPER = "https://api.sleeper.app/v1"
ESPN = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"
FANTASY_POSITIONS = ("QB", "RB", "WR", "TE", "K", "DEF")
ESPN_TEAM_FIX = {"WSH": "WAS"}   # ESPN abbreviation -> Sleeper abbreviation
UA = {"User-Agent": "Huddle fantasy football (self-hosted)"}

# League weeks 1-18 are the regular season; 19-22 are the NFL postseason.
LAST_REGULAR = 18
LAST_WEEK = 22
POST_NAMES = {19: "Wild Card", 20: "Divisional", 21: "Conference", 22: "Super Bowl"}
POST_SHORT = {19: "WC", 20: "DIV", 21: "CONF", 22: "SB"}
ESPN_POST_WEEK = {19: 1, 20: 2, 21: 3, 22: 5}   # ESPN week 4 is the Pro Bowl


def week_name(week: int) -> str:
    return POST_NAMES.get(week, f"Week {week}")


def week_short(week: int) -> str:
    return POST_SHORT.get(week, str(week))

_session = requests.Session()
_session.headers.update(UA)


def _get(url, **params):
    r = _session.get(url, params=params or None, timeout=60)
    r.raise_for_status()
    return r.json()


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------- state

def state() -> dict:
    """Current season and week, cached in settings. Sleeper decides the NFL week."""
    st = db.get_setting("nfl_state")
    if st and time.time() - st.get("_at", 0) < 1800:
        return st
    try:
        s = _get(f"{SLEEPER}/state/nfl")
        st = {"season": int(s["season"]), "week": int(s.get("display_week") or s.get("week") or 1),
              "season_type": s.get("season_type", "regular"), "_at": time.time()}
        if st["season_type"] == "pre":
            st["week"] = 1
        if st["season_type"] == "post":
            w = st["week"]
            st["week"] = LAST_REGULAR + w if w <= 4 else w
        if st["season_type"] == "off":
            st["week"] = LAST_WEEK
        st["week"] = max(1, min(LAST_WEEK, st["week"]))
        db.set_setting("nfl_state", st)
    except Exception as e:   # offline: fall back to the last known state or a guess
        log.warning("NFL state unavailable: %s", e)
        if not st:
            today = now_utc()
            st = {"season": today.year if today.month >= 8 else today.year - 1, "week": 1,
                  "season_type": "regular", "_at": 0}
    return st


# ---------------------------------------------------------------- players

def sync_players() -> int:
    data = _get(f"{SLEEPER}/players/nfl")
    rows = []
    stamp = now_utc().isoformat()
    for pid, p in data.items():
        pos = p.get("position")
        if pos not in FANTASY_POSITIONS:
            continue
        if pos != "DEF" and not (p.get("active") or p.get("team")):
            continue
        name = p.get("full_name") or f"{p.get('first_name', '')} {p.get('last_name', '')}".strip()
        if pos == "DEF":
            name = f"{p.get('first_name', pid)} {p.get('last_name', '')}".strip()
        rows.append((pid, name, pos, p.get("team"), p.get("status"), p.get("injury_status"),
                     p.get("search_rank") if p.get("search_rank") not in (None, 9999999) else None,
                     p.get("number"), stamp))
    with db.tx() as con:
        con.executemany(
            "INSERT INTO players(id,name,position,team,status,injury,rank,number,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name, "
            "position=excluded.position, team=excluded.team, status=excluded.status, "
            "injury=excluded.injury, rank=COALESCE(excluded.rank, players.rank), number=excluded.number, "
            "updated_at=excluded.updated_at", rows)
    db.set_setting("players_synced_at", stamp)
    log.info("players: %d", len(rows))
    return len(rows)


# ---------------------------------------------------------------- schedule

def sync_games(season: int, week: int) -> int:
    if week > LAST_REGULAR:
        d = _get(ESPN, week=ESPN_POST_WEEK[week], seasontype=3, dates=season)
    else:
        d = _get(ESPN, week=week, seasontype=2, dates=season)
    rows = []
    for e in d.get("events", []):
        comp = e["competitions"][0]
        teams = {c["homeAway"]: c for c in comp["competitors"]}
        if "home" not in teams or "away" not in teams:
            continue
        if any(c["team"].get("abbreviation") in (None, "TBD", "AFC", "NFC") for c in teams.values()):
            continue   # postseason games whose teams aren't known yet
        def ab(c):
            a = c["team"]["abbreviation"]
            return ESPN_TEAM_FIX.get(a, a)
        st = e["status"]["type"]
        def sc(c):
            try:
                return int(c.get("score"))
            except (TypeError, ValueError):
                return None
        rows.append((e["id"], season, week, ab(teams["home"]), ab(teams["away"]),
                     e["date"], st.get("state", "pre"), st.get("shortDetail"),
                     sc(teams["home"]), sc(teams["away"])))
    with db.tx() as con:
        con.executemany(
            "INSERT INTO games(id,season,week,home,away,kickoff,state,detail,home_score,away_score) "
            "VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET week=excluded.week, "
            "home=excluded.home, away=excluded.away, kickoff=excluded.kickoff, state=excluded.state, "
            "detail=excluded.detail, home_score=excluded.home_score, away_score=excluded.away_score",
            rows)
    return len(rows)


def sync_season_games(season: int) -> None:
    for w in range(1, LAST_WEEK + 1):
        try:
            sync_games(season, w)
        except Exception as e:
            log.warning("schedule week %s: %s", w, e)
    db.set_setting("schedule_synced_at", now_utc().isoformat())


# ---------------------------------------------------------------- stats

def sync_stats(season: int, week: int, kind: str = "actual") -> int:
    path = "stats" if kind == "actual" else "projections"
    if week > LAST_REGULAR:
        data = _get(f"{SLEEPER}/{path}/nfl/post/{season}/{week - LAST_REGULAR}")
    else:
        data = _get(f"{SLEEPER}/{path}/nfl/regular/{season}/{week}")
    with db.ro() as con:
        known = {r["id"] for r in con.execute("SELECT id FROM players")}
    keep_prefix = ("pos_rank", "tm_", "adp_", "pos_adp")
    rows = []
    for pid, s in data.items():
        if pid not in known or not s:
            continue
        s = {k: v for k, v in s.items() if not k.startswith(keep_prefix)}
        rows.append((season, week, pid, kind, json.dumps(s, separators=(",", ":"))))
    with db.tx() as con:
        con.executemany(
            "INSERT INTO stats(season,week,player_id,kind,data) VALUES(?,?,?,?,?) "
            "ON CONFLICT(season,week,kind,player_id) DO UPDATE SET data=excluded.data", rows)
    db.set_setting(f"{kind}_synced", {"season": season, "week": week, "at": now_utc().isoformat()})
    if kind == "actual":
        rank_defenses(season)
    return len(rows)


def rank_defenses(season: int) -> None:
    """Sleeper gives team defenses no draft rank; rank them by this season's points so far."""
    with db.tx() as con:
        totals = {r["id"]: 0.0 for r in con.execute("SELECT id FROM players WHERE position='DEF'")}
        for r in con.execute("SELECT s.player_id, s.data FROM stats s JOIN players p ON p.id=s.player_id "
                             "WHERE p.position='DEF' AND s.season=? AND s.kind='actual'", (season,)):
            totals[r["player_id"]] += float(json.loads(r["data"]).get("pts_std") or 0)
        for i, pid in enumerate(sorted(totals, key=lambda k: -totals[k])):
            con.execute("UPDATE players SET rank=? WHERE id=?", (160 + i * 4, pid))


# ---------------------------------------------------------------- queries

def games_for_week(con, season: int, week: int) -> dict:
    """team abbreviation -> game row, for every team playing that week."""
    out = {}
    for g in con.execute("SELECT * FROM games WHERE season=? AND week=?", (season, week)):
        out[g["home"]] = g
        out[g["away"]] = g
    return out


def is_locked(game, now: datetime | None = None) -> bool:
    if game is None:
        return False
    if game["state"] != "pre":
        return True
    return datetime.fromisoformat(game["kickoff"].replace("Z", "+00:00")) <= (now or now_utc())


def week_complete(con, season: int, week: int) -> bool:
    rows = con.execute("SELECT state, kickoff FROM games WHERE season=? AND week=?", (season, week)).fetchall()
    if not rows:
        return False
    last = max(datetime.fromisoformat(r["kickoff"].replace("Z", "+00:00")) for r in rows)
    # Every game final, and a few hours for late stat corrections to land.
    return all(r["state"] == "post" for r in rows) and now_utc() - last > timedelta(hours=4)


def any_live(con, season: int, week: int) -> bool:
    now = now_utc()
    for r in con.execute("SELECT state, kickoff FROM games WHERE season=? AND week=?", (season, week)):
        k = datetime.fromisoformat(r["kickoff"].replace("Z", "+00:00"))
        if r["state"] == "in" or (r["state"] == "pre" and k <= now) or \
           (r["state"] == "post" and now - k < timedelta(hours=5)):
            return True
    return False


def stats_for(con, season: int, week: int, player_ids, kind: str = "actual") -> dict:
    ids = list(player_ids)
    if not ids:
        return {}
    out = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        q = f"SELECT player_id, data FROM stats WHERE season=? AND week=? AND kind=? AND player_id IN ({','.join('?' * len(chunk))})"
        for r in con.execute(q, (season, week, kind, *chunk)):
            out[r["player_id"]] = json.loads(r["data"])
    return out
