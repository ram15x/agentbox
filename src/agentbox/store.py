"""SQLite store. Raw (redacted) hook payloads are the source of truth; everything else is derived."""
from __future__ import annotations
import os
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts REAL NOT NULL,
  session_id TEXT NOT NULL,
  event TEXT NOT NULL,
  tool_name TEXT,
  tool_use_id TEXT,
  agent_id TEXT,
  dur_ms REAL,
  raw TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_events_session ON events(session_id, id);
CREATE TABLE IF NOT EXISTS sessions(
  session_id TEXT PRIMARY KEY,
  cwd TEXT,
  repo_root TEXT,
  start_ts REAL,
  end_ts REAL,
  head_start TEXT,
  head_end TEXT,
  branch_start TEXT,
  dirty_start INTEGER,
  start_known INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS audits(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT NOT NULL,
  ts REAL NOT NULL,
  auditor TEXT NOT NULL,
  base TEXT,
  ask TEXT,
  ok INTEGER NOT NULL,
  result TEXT NOT NULL
);
"""


def home_dir() -> Path:
    env = os.environ.get("AGENTBOX_HOME")
    return Path(env) if env else Path.home() / ".agentbox"


def db_path(home: Path | None = None) -> Path:
    return (home or home_dir()) / "agentbox.db"


def connect(home: Path | None = None) -> sqlite3.Connection:
    h = home or home_dir()
    h.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db_path(h)), timeout=0.5)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA journal_mode=WAL")
    except sqlite3.DatabaseError:
        pass
    con.execute("PRAGMA busy_timeout=300")
    con.executescript(SCHEMA)
    return con


def resolve_session(con: sqlite3.Connection, prefix: str) -> str:
    if prefix == "last":
        row = con.execute("SELECT session_id FROM sessions ORDER BY start_ts DESC LIMIT 1").fetchone()
        if row is None:
            raise KeyError("no sessions recorded yet")
        return row["session_id"]
    rows = con.execute("SELECT session_id FROM sessions WHERE session_id LIKE ? ORDER BY start_ts DESC",
                       (prefix + "%",)).fetchall()
    if not rows:
        raise KeyError(f"no session matches {prefix!r}")
    if len(rows) > 1:
        raise KeyError(f"{prefix!r} is ambiguous ({len(rows)} sessions); use more characters")
    return rows[0]["session_id"]
