"""Hook entrypoint: `python -m agentbox hook`. Reads one JSON payload on stdin and stores it.

Rules: fast, silent, fail-open (always exit 0), local only, redact before storing.
Field names are read defensively because the exact payload per event is verified from real
sessions (see `agentbox payloads`), not assumed.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time


def _wants_state(event: str, tool) -> bool:
    if os.environ.get("AGENTBOX_STATE_SNAPSHOTS", "1") == "0":
        return False
    from .agents import wants_state

    return wants_state(event, tool)


def _first(d: dict, *keys):
    for k in keys:
        v = d.get(k)
        if v not in (None, ""):
            return v
    return None


def record(payload: dict, home=None, now: float | None = None, attempts: int = 6, agent: str | None = None) -> None:
    import sqlite3

    from . import gitmeta
    from .agents import normalize

    payload = normalize(payload, agent)
    from .redact import redact
    from .store import connect

    ts = now if now is not None else time.time()
    sid = str(_first(payload, "session_id", "sessionId") or "unknown")
    event = str(_first(payload, "hook_event_name", "event") or "unknown")
    cwd = _first(payload, "cwd") or ""
    raw = json.dumps(redact(payload), ensure_ascii=False)
    tool, tuid, agent = _first(payload, "tool_name"), _first(payload, "tool_use_id"), _first(payload, "agent_id")
    con = connect(home)
    try:
        known = con.execute("SELECT repo_root, cwd FROM sessions WHERE session_id=?", (sid,)).fetchone()
        # git runs OUTSIDE the write lock: other hooks must not wait for it
        meta = None
        if known is None:
            root, head, branch = gitmeta.describe(cwd) if cwd else (None, None, None)
            dirty = gitmeta.is_dirty(root) if root else None
            meta = (
                sid,
                cwd,
                root,
                ts,
                head,
                branch,
                None if dirty is None else int(dirty),
                1 if event == "SessionStart" else 0,
            )
        head_end, snap, snap_base, snap_kind = None, None, None, None
        if known is not None and _wants_state(event, tool):
            row = con.execute("SELECT repo_root, head_start FROM sessions WHERE session_id=?", (sid,)).fetchone()
            if row and row["repo_root"] and row["head_start"]:
                from .snapshot import take

                snap_base, snap_kind = row["head_start"], ("prompt" if event == "UserPromptSubmit" else "tool")
                snap = take(row["repo_root"], snap_base)
        if event in ("Stop", "SessionEnd"):
            where = (known["repo_root"] or known["cwd"]) if known else (meta[2] or meta[1] if meta else cwd)
            head_end = gitmeta.head(where) if where else None
            row = con.execute("SELECT repo_root, head_start FROM sessions WHERE session_id=?", (sid,)).fetchone()
            if row and row["repo_root"] and row["head_start"]:
                from .snapshot import take

                snap_base, snap_kind = row["head_start"], "stop"
                snap = take(row["repo_root"], snap_base)
        for i in range(attempts):
            try:
                con.execute("BEGIN IMMEDIATE")
                cur = con.execute(
                    "INSERT INTO events(ts,session_id,event,tool_name,tool_use_id,agent_id,raw) VALUES(?,?,?,?,?,?,?)",
                    (ts, sid, event, tool, tuid, agent, raw),
                )
                event_id = cur.lastrowid
                if meta is not None:
                    # OR IGNORE: two first events of one session can race; the loser must keep its event
                    con.execute(
                        "INSERT OR IGNORE INTO sessions(session_id,cwd,repo_root,start_ts,head_start,branch_start,"
                        "dirty_start,start_known,agent) VALUES(?,?,?,?,?,?,?,?,?)",
                        meta + (payload["agent"],),
                    )
                if event == "SessionStart":
                    con.execute("UPDATE sessions SET start_known=1 WHERE session_id=?", (sid,))
                if event in ("Stop", "SessionEnd"):
                    con.execute("UPDATE sessions SET end_ts=?, head_end=? WHERE session_id=?", (ts, head_end, sid))
                if snap is not None:
                    digest = hashlib.sha1(snap).hexdigest()
                    last = con.execute(
                        "SELECT digest FROM snapshots WHERE session_id=? ORDER BY id DESC LIMIT 1", (sid,)
                    ).fetchone()
                    # an unchanged state carries no information for tool/prompt snapshots; Stop always records
                    if snap_kind == "stop" or not last or last["digest"] != digest:
                        con.execute(
                            "INSERT INTO snapshots(session_id,ts,base,data,event_id,kind,digest) VALUES(?,?,?,?,?,?,?)",
                            (sid, ts, snap_base, snap, event_id, snap_kind, digest),
                        )
                con.execute("COMMIT")
                return
            except sqlite3.OperationalError:
                try:
                    con.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                if i == attempts - 1:
                    raise
                time.sleep(0.05 * (i + 1))
    finally:
        con.close()


def _log_failure(exc: BaseException, payload=None) -> None:
    """Append one line to <home>/hook_errors.log so a silent drop can be found later (`agentbox doctor`).
    Best effort and bounded: if even this fails, say nothing."""
    try:
        from .store import home_dir

        path = home_dir() / "hook_errors.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > 200_000:
            path.write_text("", encoding="utf-8")
        ev = payload.get("hook_event_name") if isinstance(payload, dict) else None
        tool = payload.get("tool_name") if isinstance(payload, dict) else None
        line = f"{time.time():.0f}\t{ev}\t{tool}\t{type(exc).__name__}: {str(exc)[:200]}".replace("\n", " ")
        with path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except BaseException:
        pass


def _read_stdin() -> str:
    """Hook payloads are UTF-8 JSON. `sys.stdin.read()` would decode with the locale encoding instead
    (cp1252 on Windows), which raised on characters such as CJK text and silently dropped the whole event."""
    raw = sys.stdin.buffer.read()
    return raw.decode("utf-8", errors="replace").lstrip("\ufeff")


def main(argv=None) -> int:
    try:
        argv = sys.argv[1:] if argv is None else argv
        agent = argv[argv.index("--agent") + 1] if "--agent" in argv[:-1] else None
        data = _read_stdin()
        payload = json.loads(data) if data.strip() else {}
        if isinstance(payload, dict):
            record(payload, agent=agent)
    except BaseException as e:  # fail-open: never break the agent, but leave a trace
        _log_failure(e, locals().get("payload"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
