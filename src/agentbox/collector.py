"""Hook entrypoint: `python -m agentbox hook`. Reads one JSON payload on stdin and stores it.

Rules: fast, silent, fail-open (always exit 0), local only, redact before storing.
Field names are read defensively because the exact payload per event is verified from real
sessions (see `agentbox payloads`), not assumed.
"""
from __future__ import annotations
import json
import sys
import time


def _first(d: dict, *keys):
    for k in keys:
        v = d.get(k)
        if v not in (None, ""):
            return v
    return None


def record(payload: dict, home=None, now: float | None = None) -> None:
    from . import gitmeta
    from .redact import redact
    from .store import connect

    ts = now if now is not None else time.time()
    sid = str(_first(payload, "session_id", "sessionId") or "unknown")
    event = str(_first(payload, "hook_event_name", "event") or "unknown")
    cwd = _first(payload, "cwd") or ""
    clean = redact(payload)
    tool = _first(payload, "tool_name")
    tuid = _first(payload, "tool_use_id")
    agent = _first(payload, "agent_id")
    con = connect(home)
    try:
        with con:
            con.execute("INSERT INTO events(ts,session_id,event,tool_name,tool_use_id,agent_id,raw) VALUES(?,?,?,?,?,?,?)",
                        (ts, sid, event, tool, tuid, agent, json.dumps(clean, ensure_ascii=False)))
            row = con.execute("SELECT 1 FROM sessions WHERE session_id=?", (sid,)).fetchone()
            if row is None:
                root = gitmeta.repo_root(cwd) if cwd else None
                where = root or cwd
                # SessionStart gives a true baseline; any other first event means we joined late.
                con.execute(
                    "INSERT INTO sessions(session_id,cwd,repo_root,start_ts,head_start,branch_start,dirty_start,start_known)"
                    " VALUES(?,?,?,?,?,?,?,?)",
                    (sid, cwd, root, ts, gitmeta.head(where) if where else None,
                     gitmeta.branch(where) if where else None,
                     (lambda d: None if d is None else int(d))(gitmeta.is_dirty(where) if where else None),
                     1 if event == "SessionStart" else 0))
            if event in ("Stop", "SessionEnd"):
                r = con.execute("SELECT repo_root,cwd FROM sessions WHERE session_id=?", (sid,)).fetchone()
                where = (r["repo_root"] or r["cwd"]) if r else cwd
                con.execute("UPDATE sessions SET end_ts=?, head_end=? WHERE session_id=?",
                            (ts, gitmeta.head(where) if where else None, sid))
    finally:
        con.close()


def main() -> int:
    try:
        data = sys.stdin.read()
        payload = json.loads(data) if data.strip() else {}
        if isinstance(payload, dict):
            record(payload)
    except BaseException:  # fail-open: never break the agent
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
