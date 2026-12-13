"""Background jobs: draft clock and computer picks, NFL data refresh, playoff brackets."""
from __future__ import annotations

import logging
import threading
import time

from . import db, league, nfl

log = logging.getLogger("huddle.worker")

_last: dict[str, float] = {}
_lock = threading.Lock()
BOT_PICK_DELAY = 1.0   # seconds a computer team "thinks" before picking


def due(name: str, every: float) -> bool:
    now = time.time()
    if now - _last.get(name, 0) >= every:
        _last[name] = now
        return True
    return False


def draft_tick() -> None:
    with db.ro() as con:
        ids = [r["id"] for r in con.execute(
            "SELECT id FROM leagues WHERE draft_status='drafting' AND draft_paused=0")]
    for lid in ids:
        try:
            with db.tx() as con:
                lg = league.load(con, lid)
                st = league.draft_state(con, lg)
                tid = st["on_clock"]
                if tid is None:
                    continue
                team = con.execute("SELECT * FROM teams WHERE id=?", (tid,)).fetchone()
                computer = team["user_id"] is None or team["autodraft"]
                expired = lg["pick_deadline"] and time.time() >= lg["pick_deadline"]
                waited = (lg["pick_deadline"] is None or
                          time.time() >= lg["pick_deadline"] - lg["pick_seconds"] + BOT_PICK_DELAY)
                if (computer and waited) or expired:
                    pid = league.choose_auto_pick(con, lg, tid)
                    if pid:
                        league.make_pick(con, lg, tid, pid, auto=True)
        except Exception:
            log.exception("draft tick for league %s", lid)


def nfl_tick() -> None:
    st = nfl.state()
    season, week = st["season"], st["week"]
    with db.ro() as con:
        has_players = con.execute("SELECT COUNT(*) FROM players").fetchone()[0] > 0
        has_games = con.execute("SELECT COUNT(*) FROM games WHERE season=?", (season,)).fetchone()[0] > 0
        live = nfl.any_live(con, season, week)
    jobs = [
        ("players", 24 * 3600, not has_players, nfl.sync_players, ()),
        ("schedule", 24 * 3600, not has_games, nfl.sync_season_games, (season,)),
        ("games", 120 if live else 1800, False, nfl.sync_games, (season, week)),
        ("stats", 120 if live else 1800, False, nfl.sync_stats, (season, week, "actual")),
        ("stats_prev", 6 * 3600, False, nfl.sync_stats, (season, week - 1, "actual")) if week > 1 else None,
        ("proj", 3 * 3600, False, nfl.sync_stats, (season, week, "proj")),
        ("proj_next", 6 * 3600, False, nfl.sync_stats, (season, week + 1, "proj")) if week < nfl.LAST_WEEK else None,
    ]
    for job in jobs:
        if not job:
            continue
        name, every, force, fn, args = job
        if force:
            _last.pop(name, None)
        if due(name, every):
            try:
                fn(*args)
            except Exception as e:
                log.warning("%s sync failed: %s", name, e)
                _last[name] = time.time() - every + 300   # retry in 5 minutes
    if due("leagues", 300):
        league_upkeep()


def backfill(season: int, through_week: int) -> None:
    """Load past weeks' stats and projections (for leagues that start earlier in the season)."""
    for w in range(1, through_week + 1):
        with db.ro() as con:
            have = {r["kind"] for r in con.execute(
                "SELECT DISTINCT kind FROM stats WHERE season=? AND week=?", (season, w))}
        for kind in ("actual", "proj"):
            if kind not in have:
                try:
                    nfl.sync_stats(season, w, kind)
                except Exception as e:
                    log.warning("backfill %s week %s: %s", kind, w, e)


def league_upkeep() -> None:
    with db.ro() as con:
        ids = [r["id"] for r in con.execute("SELECT id FROM leagues WHERE draft_status='done'")]
    for lid in ids:
        try:
            with db.tx() as con:
                lg = league.load(con, lid)
                league.advance_playoffs(con, lg)
                week = league.current_week(lg)
                if lg["start_week"] <= week <= lg["last_week"]:
                    for t in con.execute("SELECT id FROM teams WHERE league_id=? AND user_id IS NULL",
                                         (lid,)).fetchall():
                        league.auto_set_lineup(con, lg, t["id"], week)
        except Exception:
            log.exception("upkeep for league %s", lid)


def sync_now() -> None:
    """Admin button: refresh everything right away."""
    with _lock:
        _last.clear()
    nfl.sync_players()
    st = nfl.state()
    nfl.sync_season_games(st["season"])
    backfill(st["season"], st["week"])
    for kind in ("actual", "proj"):
        nfl.sync_stats(st["season"], st["week"], kind)
    league_upkeep()


def draft_loop(stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            draft_tick()
        except Exception:
            log.exception("draft loop")
        stop.wait(1.0)


def nfl_loop(stop: threading.Event) -> None:
    stop.wait(2.0)
    while not stop.is_set():
        try:
            nfl_tick()
        except Exception:
            log.exception("nfl loop")
        stop.wait(30.0)
