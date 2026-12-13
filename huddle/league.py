"""League rules: rosters, lineups, schedule, scores, standings, playoffs and the draft."""
from __future__ import annotations

import json
import random
import secrets
import time

from . import nfl, scoring

DEFAULT_SLOTS = ["QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "K", "DEF"]
SLOT_TYPES = ["QB", "RB", "WR", "TE", "FLEX", "SUPERFLEX", "K", "DEF"]
ELIGIBLE = {
    "QB": {"QB"}, "RB": {"RB"}, "WR": {"WR"}, "TE": {"TE"}, "K": {"K"}, "DEF": {"DEF"},
    "FLEX": {"RB", "WR", "TE"}, "SUPERFLEX": {"QB", "RB", "WR", "TE"},
}
# Most of one position a computer drafter will take.
AUTO_CAP = {"QB": 2, "RB": 6, "WR": 6, "TE": 2, "K": 1, "DEF": 1}


class RuleError(Exception):
    """A move the rules don't allow; the message is shown to the person."""


# ---------------------------------------------------------------- loading

def load(con, league_id: int) -> dict | None:
    row = con.execute("SELECT * FROM leagues WHERE id=?", (league_id,)).fetchone()
    if not row:
        return None
    lg = dict(row)
    lg["roster_slots"] = json.loads(lg["roster_slots"])
    lg["scoring"] = scoring.merged(json.loads(lg["scoring"]), lg["scoring_preset"])
    lg["draft_order"] = json.loads(lg["draft_order"]) if lg["draft_order"] else []
    lg["roster_size"] = len(lg["roster_slots"]) + lg["bench_size"]
    lg["last_regular_week"] = lg["start_week"] + lg["regular_weeks"] - 1
    rounds = {0: 0, 2: 1, 4: 2, 6: 3, 8: 3}.get(lg["playoff_teams"], 0)
    lg["playoff_rounds"] = rounds
    lg["last_week"] = lg["last_regular_week"] + rounds
    return lg


def teams(con, league_id: int) -> list[dict]:
    return [dict(r) for r in con.execute(
        "SELECT t.*, u.display_name AS owner FROM teams t LEFT JOIN users u ON u.id=t.user_id "
        "WHERE t.league_id=? ORDER BY t.id", (league_id,))]


def current_week(lg: dict) -> int:
    st = nfl.state()
    if st["season"] == lg["season"]:
        return st["week"]
    return 1 if lg["season"] > st["season"] else nfl.LAST_WEEK


def new_invite_code() -> str:
    return secrets.token_urlsafe(6).replace("-", "x").replace("_", "y")


def roster(con, team_id: int) -> list[dict]:
    return [dict(r) for r in con.execute(
        "SELECT p.*, r.acquired_at FROM rosters r JOIN players p ON p.id=r.player_id "
        "WHERE r.team_id=? ORDER BY CASE p.position WHEN 'QB' THEN 1 WHEN 'RB' THEN 2 WHEN 'WR' THEN 3 "
        "WHEN 'TE' THEN 4 WHEN 'K' THEN 5 ELSE 6 END, p.rank IS NULL, p.rank", (team_id,))]


def log_tx(con, league_id, team_id, kind, detail):
    con.execute("INSERT INTO transactions(league_id, team_id, kind, detail) VALUES(?,?,?,?)",
                (league_id, team_id, kind, detail))


# ---------------------------------------------------------------- schedule

def round_robin(team_ids: list[int], weeks: int) -> list[list[tuple]]:
    """Circle-method pairings, repeated until `weeks` weeks are filled. None = bye."""
    ids = list(team_ids)
    if len(ids) % 2:
        ids.append(None)
    n = len(ids)
    rounds = []
    arr = ids[:]
    for _ in range(n - 1):
        pairs = []
        for i in range(n // 2):
            a, b = arr[i], arr[n - 1 - i]
            pairs.append((a, b) if len(rounds) % 2 == 0 else (b, a))
        rounds.append(pairs)
        arr = [arr[0]] + [arr[-1]] + arr[1:-1]
    out = []
    while len(out) < weeks:
        out.extend(rounds)
    return out[:weeks]


def generate_schedule(con, lg: dict) -> None:
    ids = [t["id"] for t in teams(con, lg["id"])]
    random.shuffle(ids)
    con.execute("DELETE FROM matchups WHERE league_id=?", (lg["id"],))
    for offset, pairs in enumerate(round_robin(ids, lg["regular_weeks"])):
        week = lg["start_week"] + offset
        for a, b in pairs:
            if a is None:
                a, b = b, None
            con.execute("INSERT INTO matchups(league_id, week, home_team, away_team) VALUES(?,?,?,?)",
                        (lg["id"], week, a, b))


def matchups(con, league_id: int, week: int) -> list[dict]:
    return [dict(r) for r in con.execute(
        "SELECT * FROM matchups WHERE league_id=? AND week=? ORDER BY id", (league_id, week))]


# ---------------------------------------------------------------- lineups

def player_map(con, ids) -> dict:
    ids = [i for i in ids if i]
    if not ids:
        return {}
    q = f"SELECT * FROM players WHERE id IN ({','.join('?' * len(ids))})"
    return {r["id"]: dict(r) for r in con.execute(q, ids)}


def best_lineup(lg: dict, players: list[dict], value: dict, locked: dict | None = None,
                fixed: list | None = None) -> list:
    """Highest-value legal lineup. `fixed` keeps already-locked slot choices as they are."""
    slots = lg["roster_slots"]
    out = list(fixed) if fixed else [None] * len(slots)
    used = {p for p in out if p}
    pool = sorted(players, key=lambda p: (-value.get(p["id"], 0), p["rank"] or 9999))
    order = sorted(range(len(slots)), key=lambda i: len(ELIGIBLE[slots[i]]))
    for i in order:
        if out[i]:
            continue
        for p in pool:
            if p["id"] in used or p["position"] not in ELIGIBLE[slots[i]]:
                continue
            if locked and locked.get(p["id"]):
                continue
            out[i] = p["id"]
            used.add(p["id"])
            break
    return out


def projections(con, lg: dict, week: int, ids) -> dict:
    proj = nfl.stats_for(con, lg["season"], week, ids, "proj")
    pmap = player_map(con, ids)
    return {pid: scoring.points(s, lg["scoring"], pmap.get(pid, {}).get("position")) for pid, s in proj.items()}


def locks(con, lg: dict, week: int, players: list[dict]) -> dict:
    games = nfl.games_for_week(con, lg["season"], week)
    return {p["id"]: nfl.is_locked(games.get(p["team"])) for p in players}


def get_lineup(con, lg: dict, team_id: int, week: int) -> list:
    """Starters for a week (player ids or None, in roster_slots order), creating it if new."""
    row = con.execute("SELECT slots FROM lineups WHERE team_id=? AND week=?", (team_id, week)).fetchone()
    if row:
        slots = json.loads(row["slots"])
        n = len(lg["roster_slots"])
        return (slots + [None] * n)[:n]
    rost = roster(con, team_id)
    on_roster = {p["id"] for p in rost}
    prev = con.execute("SELECT slots FROM lineups WHERE team_id=? AND week<? ORDER BY week DESC LIMIT 1",
                       (team_id, week)).fetchone()
    team = con.execute("SELECT user_id FROM teams WHERE id=?", (team_id,)).fetchone()
    if prev and team and team["user_id"] is not None:
        slots = [p if p in on_roster else None for p in json.loads(prev["slots"])]
        slots = (slots + [None] * len(lg["roster_slots"]))[:len(lg["roster_slots"])]
    else:
        value = projections(con, lg, week, on_roster)
        slots = best_lineup(lg, rost, value)
    con.execute("INSERT OR IGNORE INTO lineups(team_id, week, slots) VALUES(?,?,?)",
                (team_id, week, json.dumps(slots)))
    return slots


def set_lineup(con, lg: dict, team_id: int, week: int, new: list, force: bool = False) -> None:
    if week < current_week(lg) and not force:
        raise RuleError("That week is over.")
    slots = lg["roster_slots"]
    if len(new) != len(slots):
        raise RuleError("Lineup doesn't match the league's slots.")
    rost = {p["id"]: p for p in roster(con, team_id)}
    seen = set()
    for i, pid in enumerate(new):
        if not pid:
            continue
        if pid not in rost:
            raise RuleError("A player in that lineup isn't on your roster.")
        if pid in seen:
            raise RuleError(f"{rost[pid]['name']} is in two slots.")
        if rost[pid]["position"] not in ELIGIBLE[slots[i]]:
            raise RuleError(f"{rost[pid]['name']} can't play {slots[i]}.")
        seen.add(pid)
    old = get_lineup(con, lg, team_id, week)
    involved = [p for p in set(old) | set(new) if p]
    pm = player_map(con, involved)
    lk = locks(con, lg, week, list(pm.values()))
    for i in range(len(slots)):
        if old[i] != new[i]:
            for pid in (old[i], new[i]):
                if pid and lk.get(pid) and not force:
                    raise RuleError(f"{pm[pid]['name']}'s game has started, so that slot is locked.")
    con.execute("INSERT INTO lineups(team_id, week, slots) VALUES(?,?,?) "
                "ON CONFLICT(team_id, week) DO UPDATE SET slots=excluded.slots",
                (team_id, week, json.dumps(new)))


def auto_set_lineup(con, lg: dict, team_id: int, week: int) -> None:
    """Best lineup by projection, leaving locked starters where they are."""
    rost = roster(con, team_id)
    old = get_lineup(con, lg, team_id, week)
    lk = locks(con, lg, week, rost)
    fixed = [p if p and lk.get(p) else None for p in old]
    value = projections(con, lg, week, [p["id"] for p in rost])
    new = best_lineup(lg, rost, value, locked=lk, fixed=fixed)
    con.execute("UPDATE lineups SET slots=? WHERE team_id=? AND week=?", (json.dumps(new), team_id, week))


# ---------------------------------------------------------------- scores

def team_score(con, lg: dict, team_id: int, week: int, with_players: bool = False):
    slots = get_lineup(con, lg, team_id, week)
    ids = [p for p in slots if p]
    pm = player_map(con, ids)
    actual = nfl.stats_for(con, lg["season"], week, ids)
    proj = nfl.stats_for(con, lg["season"], week, ids, "proj")
    games = nfl.games_for_week(con, lg["season"], week)
    total = projected = 0.0
    rows = []
    for slot, pid in zip(lg["roster_slots"], slots):
        p = pm.get(pid)
        pts = scoring.points(actual.get(pid), lg["scoring"], p["position"]) if p else 0.0
        pj = scoring.points(proj.get(pid), lg["scoring"], p["position"]) if p else 0.0
        g = games.get(p["team"]) if p else None
        done = g is not None and g["state"] == "post"
        live = g is not None and g["state"] == "in"
        total += pts
        # Live projection: actual points once the game is over, projection before it starts.
        projected += pts if (done or live) and pts > pj else (pts if done else pj)
        rows.append({"slot": slot, "player": p, "points": pts, "proj": pj, "game": g,
                     "bye": p is not None and g is None})
    total = round(total, 2)
    if with_players:
        return total, round(projected, 1), rows
    return total


def weekly_results(con, lg: dict) -> dict:
    """{week: [(home, away, home_pts, away_pts)]} for every finished league week."""
    out = {}
    for week in range(lg["start_week"], lg["last_week"] + 1):
        if not nfl.week_complete(con, lg["season"], week):
            continue
        res = []
        for m in matchups(con, lg["id"], week):
            hp = team_score(con, lg, m["home_team"], week)
            ap = team_score(con, lg, m["away_team"], week) if m["away_team"] else None
            res.append((m["home_team"], m["away_team"], hp, ap))
        out[week] = res
    return out


def standings(con, lg: dict, results: dict | None = None) -> list[dict]:
    results = results if results is not None else weekly_results(con, lg)
    table = {t["id"]: {"team": t, "w": 0, "l": 0, "t": 0, "pf": 0.0, "pa": 0.0, "streak": ""}
             for t in teams(con, lg["id"])}
    for week in sorted(results):
        if week > lg["last_regular_week"]:
            continue
        for h, a, hp, ap in results[week]:
            if a is None:
                table[h]["pf"] += hp
                continue
            for me, them, mp, tp in ((h, a, hp, ap), (a, h, ap, hp)):
                row = table[me]
                row["pf"] += mp
                row["pa"] += tp
                r = "W" if mp > tp else "L" if mp < tp else "T"
                row[r.lower()] += 1
                row["streak"] = (row["streak"] + r)[-5:]
    rows = list(table.values())
    for r in rows:
        r["pf"], r["pa"] = round(r["pf"], 2), round(r["pa"], 2)
        g = r["w"] + r["l"] + r["t"]
        r["pct"] = (r["w"] + 0.5 * r["t"]) / g if g else 0
    rows.sort(key=lambda r: (-r["pct"], -r["w"], -r["pf"]))
    for i, r in enumerate(rows, 1):
        r["seed"] = i
    return rows


def advance_playoffs(con, lg: dict) -> None:
    """Create the next playoff round once the week before it is final."""
    if not lg["playoff_rounds"] or lg["draft_status"] != "done":
        return
    first = lg["last_regular_week"] + 1
    for rnd in range(lg["playoff_rounds"]):
        week = first + rnd
        if matchups(con, lg["id"], week):
            continue
        if not nfl.week_complete(con, lg["season"], week - 1):
            return
        if rnd == 0:
            seeds = [r["team"]["id"] for r in standings(con, lg)][:lg["playoff_teams"]]
            if len(seeds) < 2:
                return
            byes = max(0, 2 ** lg["playoff_rounds"] - len(seeds))   # top seeds skip round one
            pairs = [(seeds[i], None) for i in range(byes)]
            rest = seeds[byes:]
            while len(rest) >= 2:
                pairs.append((rest.pop(0), rest.pop(-1)))
        else:
            winners = []
            for m in matchups(con, lg["id"], week - 1):
                if m["away_team"] is None:
                    winners.append(m["home_team"])
                    continue
                hp = team_score(con, lg, m["home_team"], week - 1)
                ap = team_score(con, lg, m["away_team"], week - 1)
                winners.append(m["home_team"] if hp >= ap else m["away_team"])
            pairs = [(winners[i], winners[-1 - i]) for i in range(len(winners) // 2)]
        for a, b in pairs:
            con.execute("INSERT INTO matchups(league_id, week, home_team, away_team) VALUES(?,?,?,?)",
                        (lg["id"], week, a, b))
        log_tx(con, lg["id"], None, "note", f"Playoff round {rnd + 1} is set for week {week}.")


def champion(con, lg: dict):
    if not lg["playoff_rounds"]:
        return None
    week = lg["last_week"]
    ms = matchups(con, lg["id"], week)
    if len(ms) != 1 or not nfl.week_complete(con, lg["season"], week):
        return None
    m = ms[0]
    hp = team_score(con, lg, m["home_team"], week)
    ap = team_score(con, lg, m["away_team"], week) if m["away_team"] else -1
    return m["home_team"] if hp >= ap else m["away_team"]


# ---------------------------------------------------------------- free agents

def add_drop(con, lg: dict, team_id: int, add_id: str | None, drop_id: str | None) -> None:
    if lg["draft_status"] != "done":
        raise RuleError("Free agency opens after the draft.")
    week = current_week(lg)
    rost = {p["id"]: p for p in roster(con, team_id)}
    if drop_id:
        if drop_id not in rost:
            raise RuleError("That player isn't on your roster.")
        lineup = get_lineup(con, lg, team_id, week)
        if drop_id in lineup and locks(con, lg, week, [rost[drop_id]]).get(drop_id):
            raise RuleError(f"{rost[drop_id]['name']} is starting in a game that has begun.")
    if add_id:
        p = con.execute("SELECT * FROM players WHERE id=?", (add_id,)).fetchone()
        if not p:
            raise RuleError("Unknown player.")
        if con.execute("SELECT 1 FROM rosters WHERE league_id=? AND player_id=?", (lg["id"], add_id)).fetchone():
            raise RuleError(f"{p['name']} is already on a team.")
        if len(rost) - (1 if drop_id else 0) >= lg["roster_size"]:
            raise RuleError("Your roster is full. Pick someone to drop.")
    if drop_id:
        con.execute("DELETE FROM rosters WHERE league_id=? AND player_id=?", (lg["id"], drop_id))
        for row in con.execute("SELECT week, slots FROM lineups WHERE team_id=? AND week>=?",
                               (team_id, week)).fetchall():
            slots = [None if s == drop_id else s for s in json.loads(row["slots"])]
            con.execute("UPDATE lineups SET slots=? WHERE team_id=? AND week=?",
                        (json.dumps(slots), team_id, row["week"]))
        log_tx(con, lg["id"], team_id, "drop", f"dropped {rost[drop_id]['name']} ({rost[drop_id]['position']})")
    if add_id:
        con.execute("INSERT INTO rosters(league_id, team_id, player_id) VALUES(?,?,?)", (lg["id"], team_id, add_id))
        log_tx(con, lg["id"], team_id, "add", f"added {p['name']} ({p['position']})")


# ---------------------------------------------------------------- draft

def pick_team(lg: dict, pick_no: int) -> int:
    order = lg["draft_order"]
    n = len(order)
    rnd = (pick_no - 1) // n
    idx = (pick_no - 1) % n
    return order[idx] if rnd % 2 == 0 else order[n - 1 - idx]


def draft_state(con, lg: dict) -> dict:
    made = con.execute("SELECT COUNT(*) FROM draft_picks WHERE league_id=?", (lg["id"],)).fetchone()[0]
    total = len(lg["draft_order"]) * lg["roster_size"]
    nxt = made + 1
    on_clock = pick_team(lg, nxt) if lg["draft_status"] == "drafting" and nxt <= total else None
    return {"made": made, "total": total, "pick_no": nxt, "on_clock": on_clock,
            "round": (nxt - 1) // max(1, len(lg["draft_order"])) + 1}


def start_draft(con, lg: dict, randomize: bool = True) -> None:
    if lg["draft_status"] != "predraft":
        raise RuleError("The draft has already started.")
    ts = teams(con, lg["id"])
    if len(ts) < 2:
        raise RuleError("You need at least two teams.")
    ids = [t["id"] for t in ts]
    fit = max([n for n in (0, 2, 4, 6) if n <= len(ids)])
    if lg["playoff_teams"] > fit:
        # More playoff spots than teams: shrink the bracket and give the spare weeks to the regular season.
        old_rounds = lg["playoff_rounds"]
        new_rounds = {0: 0, 2: 1, 4: 2, 6: 3}[fit]
        con.execute("UPDATE leagues SET playoff_teams=?, regular_weeks=? WHERE id=?",
                    (fit, lg["regular_weeks"] + old_rounds - new_rounds, lg["id"]))
    if lg["draft_order"] and set(lg["draft_order"]) == set(ids) and not randomize:
        order = lg["draft_order"]
    else:
        order = ids[:]
        random.shuffle(order)
    deadline = time.time() + lg["pick_seconds"] if lg["pick_seconds"] else None
    con.execute("UPDATE leagues SET draft_status='drafting', draft_order=?, pick_deadline=?, size=? WHERE id=?",
                (json.dumps(order), deadline, len(ids), lg["id"]))
    log_tx(con, lg["id"], None, "note", "The draft started.")


def available_players(con, lg: dict, position: str | None = None, q: str | None = None, limit: int = 60):
    sql = ("SELECT * FROM players p WHERE p.id NOT IN (SELECT player_id FROM rosters WHERE league_id=?) "
           "AND (p.team IS NOT NULL OR p.position='DEF')")
    args: list = [lg["id"]]
    if position:
        if position == "FLEX":
            sql += " AND p.position IN ('RB','WR','TE')"
        else:
            sql += " AND p.position=?"
            args.append(position)
    if q:
        sql += " AND p.name LIKE ?"
        args.append(f"%{q}%")
    sql += " ORDER BY p.rank IS NULL, p.rank, p.name LIMIT ?"
    args.append(limit)
    return [dict(r) for r in con.execute(sql, args)]


def choose_auto_pick(con, lg: dict, team_id: int) -> str | None:
    """Best ranked player the team can use; kicker and defense wait for the last picks."""
    have: dict = {}
    for p in roster(con, team_id):
        have[p["position"]] = have.get(p["position"], 0) + 1
    need: dict = {}
    for s in lg["roster_slots"]:
        if s in ELIGIBLE and len(ELIGIBLE[s]) == 1:
            need[s] = need.get(s, 0) + 1
    left = lg["roster_size"] - sum(have.values())
    late = [pos for pos in ("K", "DEF") if need.get(pos, 0) > have.get(pos, 0)]
    cands = available_players(con, lg, limit=500)
    if not cands:
        return None
    if left <= len(late):
        for pos in late:
            best = available_players(con, lg, pos, limit=1)
            if best:
                return best[0]["id"]
    core_missing = {pos: n - have.get(pos, 0) for pos, n in need.items()
                    if pos not in ("K", "DEF") and n > have.get(pos, 0)}
    must_fill = left - len(late) <= sum(core_missing.values())
    for p in cands:
        pos = p["position"]
        if pos in ("K", "DEF") or have.get(pos, 0) >= AUTO_CAP.get(pos, 9):
            continue
        if must_fill and pos not in core_missing:
            continue
        return p["id"]
    return cands[0]["id"]


def make_pick(con, lg: dict, team_id: int, player_id: str, auto: bool = False) -> dict:
    if lg["draft_status"] != "drafting":
        raise RuleError("The draft isn't running.")
    st = draft_state(con, lg)
    if st["on_clock"] != team_id:
        raise RuleError("It isn't your pick.")
    p = con.execute("SELECT * FROM players WHERE id=?", (player_id,)).fetchone()
    if not p:
        raise RuleError("Unknown player.")
    if con.execute("SELECT 1 FROM rosters WHERE league_id=? AND player_id=?", (lg["id"], player_id)).fetchone():
        raise RuleError(f"{p['name']} is already taken.")
    con.execute("INSERT INTO draft_picks(league_id, pick_no, round, team_id, player_id, auto) VALUES(?,?,?,?,?,?)",
                (lg["id"], st["pick_no"], st["round"], team_id, player_id, int(auto)))
    con.execute("INSERT INTO rosters(league_id, team_id, player_id) VALUES(?,?,?)", (lg["id"], team_id, player_id))
    if st["pick_no"] >= st["total"]:
        con.execute("UPDATE leagues SET draft_status='done', pick_deadline=NULL WHERE id=?", (lg["id"],))
        lg["draft_status"] = "done"
        generate_schedule(con, lg)
        log_tx(con, lg["id"], None, "note", "The draft is complete and the schedule is set. Good luck!")
    else:
        deadline = time.time() + lg["pick_seconds"] if lg["pick_seconds"] else None
        con.execute("UPDATE leagues SET pick_deadline=? WHERE id=?", (deadline, lg["id"]))
    return dict(p)


def undo_pick(con, lg: dict) -> None:
    last = con.execute("SELECT * FROM draft_picks WHERE league_id=? ORDER BY pick_no DESC LIMIT 1",
                       (lg["id"],)).fetchone()
    if not last or lg["draft_status"] != "drafting":
        raise RuleError("Nothing to undo.")
    con.execute("DELETE FROM draft_picks WHERE league_id=? AND pick_no=?", (lg["id"], last["pick_no"]))
    con.execute("DELETE FROM rosters WHERE league_id=? AND player_id=?", (lg["id"], last["player_id"]))
    deadline = time.time() + lg["pick_seconds"] if lg["pick_seconds"] else None
    con.execute("UPDATE leagues SET pick_deadline=? WHERE id=?", (deadline, lg["id"]))
