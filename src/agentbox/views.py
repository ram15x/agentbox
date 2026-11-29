"""One place that turns a recorded session into what the CLI, reports and dashboard show."""

from __future__ import annotations

import json
import time

from . import gitmeta, provenance, replay
from .snapshot import load as load_snapshot

LIVE_WINDOW = 180  # seconds since the last event during which a session without an end counts as live


def session_rows(con) -> list[dict]:
    """Cheap per-session summary from events only (no git), for the dashboard index."""
    out = []
    for s in con.execute("SELECT * FROM sessions ORDER BY start_ts DESC"):
        s = dict(s)
        agg = con.execute(
            "SELECT COUNT(*) n, MAX(ts) last,"
            " SUM(event='UserPromptSubmit') prompts,"
            " SUM(event IN ('PostToolUse','PostToolUseFailure')) calls,"
            " SUM(event='PostToolUseFailure') failed,"
            " SUM(agent_id IS NOT NULL AND event IN ('PostToolUse','PostToolUseFailure')) sub"
            " FROM events WHERE session_id=?",
            (s["session_id"],),
        ).fetchone()
        first = con.execute(
            "SELECT raw FROM events WHERE session_id=? AND event='UserPromptSubmit' ORDER BY id LIMIT 1",
            (s["session_id"],),
        ).fetchone()
        prompt = ""
        if first:
            try:
                prompt = str(json.loads(first["raw"]).get("prompt") or "")
            except ValueError:
                pass
        snap = con.execute(
            "SELECT ts FROM snapshots WHERE session_id=? AND (kind='stop' OR kind IS NULL) ORDER BY id DESC LIMIT 1",
            (s["session_id"],),
        ).fetchone()
        audit = con.execute(
            "SELECT result FROM audits WHERE session_id=? AND ok=1 ORDER BY id DESC LIMIT 1", (s["session_id"],)
        ).fetchone()
        req = None
        if audit:
            try:
                rs = json.loads(audit["result"]).get("reqs", [])
                req = [sum(1 for r in rs if str(r.get("status")) == "done"), len(rs)]
            except ValueError:
                pass
        last = agg["last"] or s["start_ts"]
        out.append(
            {
                "id": s["session_id"],
                "agent": s.get("agent") or "claude",
                "repo": s["repo_root"] or s["cwd"],
                "start": s["start_ts"],
                "end": s["end_ts"],
                "last": last,
                "events": agg["n"],
                "prompts": agg["prompts"] or 0,
                "calls": agg["calls"] or 0,
                "failed": agg["failed"] or 0,
                "subagent_calls": agg["sub"] or 0,
                "prompt": prompt[:300],
                "snapshot": snap["ts"] if snap else None,
                "requirements": req,
                "live": (time.time() - last) < LIVE_WINDOW and not (s["end_ts"] and s["end_ts"] >= last),
            }
        )
    return out


def load_session(con, sid: str, base: str | None = None, live: bool = False) -> dict:
    s = dict(con.execute("SELECT * FROM sessions WHERE session_id=?", (sid,)).fetchone())
    events = provenance.load_events(con, sid)
    turns, _ = provenance.turns_and_inserts(events, s.get("repo_root"))
    repo = s.get("repo_root")
    b = base or s.get("head_start")
    diff, finals, source = "", None, None
    snap = (
        None
        if (live or base)
        else con.execute(
            "SELECT ts, base, data FROM snapshots WHERE session_id=? AND (kind='stop' OR kind IS NULL) ORDER BY id DESC LIMIT 1",
            (sid,),
        ).fetchone()
    )
    last_event = events[-1]["ts"] if events else None
    if snap and snap["base"] == b:
        data = load_snapshot(snap["data"])
        diff, finals = data["diff"], data["files"]
        later = [
            e for e in events if e["ts"] > snap["ts"] + 0.001 and e["event"] in ("PostToolUse", "PostToolUseFailure")
        ]
        source = {"kind": "snapshot", "ts": snap["ts"], "stale": bool(later)}
    elif repo and b:
        diff = gitmeta.net_diff(repo, b)
        source = {"kind": "working_tree", "ts": time.time()}
    states = {}
    if repo and b:
        for r in con.execute(
            "SELECT event_id, base, data FROM snapshots WHERE session_id=? AND event_id IS NOT NULL"
            " AND kind IN ('tool','prompt')",
            (sid,),
        ):
            if r["base"] == b:
                states[r["event_id"]] = load_snapshot(r["data"])
    prov = (
        replay.attribute_replay(repo, b, events, diff, repo, finals, states)
        if (repo and b)
        else provenance.Provenance()
    )
    return {
        "session": s,
        "events": events,
        "turns": turns,
        "diff": diff,
        "prov": prov,
        "base": b,
        "source": source,
        "last_event": last_event,
        "why": why_notes(con, sid, events),
    }


def why_notes(con, sid: str, events) -> dict:
    """tool_use_id -> the assistant's text before that call. Read from the transcript when it still
    exists (and cached, redacted, because agents delete old transcripts), else from the cache."""
    from .redact import redact_text
    from .transcript import extract

    paths = []
    for e in events:
        tp = e["p"].get("transcript_path")
        if tp and tp not in paths:
            paths.append(tp)
    fresh = {}
    for tp in paths:
        fresh.update(extract(tp))
    wanted = {e["tool_use_id"] for e in events if e["tool_use_id"]}
    fresh = {k: redact_text(v) for k, v in fresh.items() if k in wanted}
    if fresh:
        try:
            con.executemany(
                "INSERT OR REPLACE INTO notes(session_id, tool_use_id, why) VALUES(?,?,?)",
                [(sid, k, v) for k, v in fresh.items()],
            )
        except Exception:
            pass
    cached = {
        r["tool_use_id"]: r["why"] for r in con.execute("SELECT tool_use_id, why FROM notes WHERE session_id=?", (sid,))
    }
    return {**cached, **fresh}


def latest_audit(con, sid: str):
    row = con.execute(
        "SELECT result FROM audits WHERE session_id=? AND ok=1 ORDER BY id DESC LIMIT 1", (sid,)
    ).fetchone()
    return json.loads(row["result"]) if row else None
