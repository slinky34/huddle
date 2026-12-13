"""SQLite storage. One file in the data folder; a new connection per unit of work."""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

DATA_DIR = Path(os.environ.get("HUDDLE_DATA", "./data"))
DB_PATH = DATA_DIR / "huddle.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY,
  username TEXT UNIQUE COLLATE NOCASE,
  display_name TEXT NOT NULL,
  password_hash TEXT,
  plex_id TEXT UNIQUE,
  plex_username TEXT,
  is_admin INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS leagues (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  season INTEGER NOT NULL,
  size INTEGER NOT NULL,
  commissioner_id INTEGER NOT NULL REFERENCES users(id),
  invite_code TEXT UNIQUE NOT NULL,
  roster_slots TEXT NOT NULL,          -- JSON list of starting slots, e.g. ["QB","RB",...]
  bench_size INTEGER NOT NULL DEFAULT 6,
  scoring TEXT NOT NULL,               -- JSON {stat_key: points}
  scoring_preset TEXT NOT NULL DEFAULT 'half',
  start_week INTEGER NOT NULL DEFAULT 1,
  regular_weeks INTEGER NOT NULL DEFAULT 14,
  playoff_teams INTEGER NOT NULL DEFAULT 4,
  draft_status TEXT NOT NULL DEFAULT 'predraft',   -- predraft | drafting | done
  draft_order TEXT,                    -- JSON list of team ids
  pick_seconds INTEGER NOT NULL DEFAULT 90,
  draft_paused INTEGER NOT NULL DEFAULT 0,
  pick_deadline REAL,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS teams (
  id INTEGER PRIMARY KEY,
  league_id INTEGER NOT NULL REFERENCES leagues(id) ON DELETE CASCADE,
  user_id INTEGER REFERENCES users(id),   -- NULL = computer-managed team
  name TEXT NOT NULL,
  autodraft INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS teams_league_user ON teams(league_id, user_id) WHERE user_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS rosters (
  league_id INTEGER NOT NULL REFERENCES leagues(id) ON DELETE CASCADE,
  team_id INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
  player_id TEXT NOT NULL,
  acquired_at TEXT NOT NULL DEFAULT (datetime('now')),
  PRIMARY KEY (league_id, player_id)
);
CREATE INDEX IF NOT EXISTS rosters_team ON rosters(team_id);

CREATE TABLE IF NOT EXISTS lineups (
  team_id INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
  week INTEGER NOT NULL,
  slots TEXT NOT NULL,                 -- JSON list of player ids (or null), same order as roster_slots
  PRIMARY KEY (team_id, week)
);

CREATE TABLE IF NOT EXISTS draft_picks (
  league_id INTEGER NOT NULL REFERENCES leagues(id) ON DELETE CASCADE,
  pick_no INTEGER NOT NULL,
  round INTEGER NOT NULL,
  team_id INTEGER NOT NULL,
  player_id TEXT NOT NULL,
  auto INTEGER NOT NULL DEFAULT 0,
  made_at TEXT NOT NULL DEFAULT (datetime('now')),
  PRIMARY KEY (league_id, pick_no)
);

CREATE TABLE IF NOT EXISTS matchups (
  id INTEGER PRIMARY KEY,
  league_id INTEGER NOT NULL REFERENCES leagues(id) ON DELETE CASCADE,
  week INTEGER NOT NULL,
  home_team INTEGER NOT NULL,
  away_team INTEGER                    -- NULL = bye
);
CREATE INDEX IF NOT EXISTS matchups_league_week ON matchups(league_id, week);

CREATE TABLE IF NOT EXISTS transactions (
  id INTEGER PRIMARY KEY,
  league_id INTEGER NOT NULL REFERENCES leagues(id) ON DELETE CASCADE,
  team_id INTEGER,
  kind TEXT NOT NULL,                  -- add | drop | draft | note
  detail TEXT NOT NULL,
  made_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- NFL data (shared by every league)
CREATE TABLE IF NOT EXISTS players (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  position TEXT NOT NULL,
  team TEXT,
  status TEXT,
  injury TEXT,
  rank INTEGER,
  number INTEGER,
  updated_at TEXT
);
CREATE INDEX IF NOT EXISTS players_pos ON players(position);

CREATE TABLE IF NOT EXISTS games (
  id TEXT PRIMARY KEY,
  season INTEGER NOT NULL,
  week INTEGER NOT NULL,
  home TEXT NOT NULL,
  away TEXT NOT NULL,
  kickoff TEXT NOT NULL,               -- ISO UTC
  state TEXT NOT NULL,                 -- pre | in | post
  detail TEXT,
  home_score INTEGER,
  away_score INTEGER
);
CREATE INDEX IF NOT EXISTS games_week ON games(season, week);

CREATE TABLE IF NOT EXISTS stats (
  season INTEGER NOT NULL,
  week INTEGER NOT NULL,
  player_id TEXT NOT NULL,
  kind TEXT NOT NULL,                  -- actual | proj
  data TEXT NOT NULL,
  PRIMARY KEY (season, week, kind, player_id)
);
"""


def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA busy_timeout = 30000")
    return con


@contextmanager
def tx():
    """A connection inside one transaction (commit on success, rollback on error)."""
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        yield con
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    finally:
        con.close()


@contextmanager
def ro():
    con = connect()
    try:
        yield con
    finally:
        con.close()


def init() -> None:
    con = connect()
    try:
        con.execute("PRAGMA journal_mode = WAL")
        con.executescript(SCHEMA)
    finally:
        con.close()


def get_setting(key: str, default=None):
    with ro() as con:
        row = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def set_setting(key: str, value) -> None:
    with tx() as con:
        con.execute("INSERT INTO settings(key, value) VALUES(?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value)))
