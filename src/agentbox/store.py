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
  start_known INTEGER DEFAULT 1,
  agent TEXT
);
CREATE TABLE IF NOT EXISTS snapshots(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT NOT NULL,
  ts REAL NOT NULL,
  base TEXT,
  data BLOB NOT NULL,
  event_id INTEGER,
  kind TEXT,
  digest TEXT
);
CREATE INDEX IF NOT EXISTS ix_snap_session ON snapshots(session_id, id);
CREATE TABLE IF NOT EXISTS notes(
  session_id TEXT NOT NULL,
  tool_use_id TEXT NOT NULL,
  why TEXT NOT NULL,
  PRIMARY KEY(session_id, tool_use_id)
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


SCHEMA_VERSION = 5


def connect(home: Path | None = None, busy_ms: int = 5000) -> sqlite3.Connection:
    """busy_ms: how long a writer waits for the lock. Hooks run concurrently when the agent makes
    parallel tool calls, so writers must queue, not fail (Claude Code's hook timeout here is 10 s)."""
    h = Path(home) if home else home_dir()
    h.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db_path(h)), timeout=busy_ms / 1000, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute(f"PRAGMA busy_timeout={int(busy_ms)}")
    if con.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION:
        # first use only: schema creation needs the write lock, so do it once, not on every hook
        con.execute("BEGIN IMMEDIATE")
        try:
            if con.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION:
                for stmt in SCHEMA.split(";"):
                    if stmt.strip():
                        con.execute(stmt)
                if "agent" not in {r[1] for r in con.execute("PRAGMA table_info(sessions)")}:
                    con.execute("ALTER TABLE sessions ADD COLUMN agent TEXT")
                cols = {r[1] for r in con.execute("PRAGMA table_info(snapshots)")}
                for col, typ in (("event_id", "INTEGER"), ("kind", "TEXT"), ("digest", "TEXT")):
                    if col not in cols:   # upgrading a v2 store
                        con.execute(f"ALTER TABLE snapshots ADD COLUMN {col} {typ}")
                con.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
        try:
            con.execute("PRAGMA journal_mode=WAL")
        except sqlite3.DatabaseError:
            pass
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
