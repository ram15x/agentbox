"""Self-contained interactive HTML report (no network, no external assets).

All session content travels as JSON inside a <script type="application/json"> block with '<', '>'
and '&' escaped, and the page script renders it with textContent only, so prompts or code from the
session can never become markup.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from . import __version__, diffparse

TOOL_KIND = {
    "Edit": "write",
    "Write": "write",
    "MultiEdit": "write",
    "NotebookEdit": "write",
    "Bash": "shell",
    "Read": "read",
    "Glob": "read",
    "Grep": "read",
    "LS": "read",
}


def _label(tool: str, ti: dict, repo_root: str | None) -> tuple[str, str]:
    from .provenance import _rel

    ti = ti if isinstance(ti, dict) else {}
    if tool == "Bash":
        cmd = str(ti.get("command") or "")
        first = cmd.strip().splitlines()[0] if cmd.strip() else ""
        return (ti.get("description") or first)[:90], cmd[:2000]
    for k in ("file_path", "notebook_path", "path"):
        if ti.get(k):
            return _rel(str(ti[k]), repo_root), ""
    for k in ("pattern", "query", "url"):
        if ti.get(k):
            return str(ti[k])[:90], ""
    return "", json.dumps(ti)[:400]


def build_data(
    session: dict,
    events: list,
    turns,
    prov,
    diff_text: str,
    audit: dict | None,
    audit_error: str | None,
    source: dict | None = None,
    links: dict | None = None,
    why: dict | None = None,
) -> dict:
    root = session.get("repo_root")
    owner = {(x.path, x.line): x.event_id for x in prov.lines}
    calls, t_index = [], 0
    for e in events:
        if e["event"] == "UserPromptSubmit":
            t_index += 1
        if e["event"] in ("PostToolUse", "PostToolUseFailure"):
            p = e["p"]
            label, detail = _label(e["tool_name"] or "", p.get("tool_input") or {}, root)
            calls.append(
                {
                    "id": e["id"],
                    "turn": t_index,
                    "tool": e["tool_name"] or "?",
                    "kind": TOOL_KIND.get(e["tool_name"] or "", "other"),
                    "ok": e["event"] == "PostToolUse",
                    "ts": e["ts"],
                    "dur": p.get("duration_ms"),
                    "label": label,
                    "detail": detail,
                    "error": str(p.get("error") or "")[:300],
                    "agent": p.get("agent_type") or (p.get("agent_id") and "subagent") or None,
                    "why": (why or {}).get(e["tool_use_id"] or "", ""),
                }
            )
    tts: dict[int, float] = {}
    for e in events:
        if e["event"] == "UserPromptSubmit":
            tts[len(tts) + 1] = e["ts"]
    files = []
    for fd in diffparse.parse(diff_text):
        hunks, added, un = [], 0, 0
        for h in fd.hunks:
            rows = []
            for tag, no, text in h.lines:
                o = owner.get((fd.path, no)) if tag == "+" else None
                if tag == "+" and text.strip():
                    added += 1
                    un += o is None
                rows.append({"t": tag, "n": no, "x": text, "o": o, "blank": tag == "+" and not text.strip()})
            hunks.append({"h": h.header, "rows": rows})
        files.append(
            {
                "path": fd.path,
                "new": fd.is_new,
                "deleted": fd.is_deleted,
                "hunks": hunks,
                "added": added,
                "unattributed": un,
            }
        )
    reqs = []
    if audit:
        by_text: dict[str, list] = {}
        for x in prov.lines:
            by_text.setdefault(x.text.strip(), []).append(x)
        for r in audit.get("reqs", []):
            hits = []
            for ev in r.get("evidence") or []:
                quotes = ev[2] if isinstance(ev, (list, tuple)) and len(ev) > 2 else []
                for q in quotes or []:
                    q = str(q).strip()
                    if q[:1] in "+-":
                        q = q[1:].strip()
                    hits += by_text.get(q, [])
            reqs.append(
                {
                    "text": r.get("text", ""),
                    "status": str(r.get("status", "unclear")),
                    "note": r.get("note") or "",
                    "lines": sorted({(x.path, x.line) for x in hits}),
                    "calls": sorted({x.event_id for x in hits if x.event_id}),
                }
            )
    return {
        "version": __version__,
        "generated": time.time(),
        "session": {
            k: session.get(k)
            for k in (
                "session_id",
                "repo_root",
                "cwd",
                "start_ts",
                "end_ts",
                "head_start",
                "branch_start",
                "dirty_start",
                "start_known",
                "agent",
            )
        },
        "turns": [{"i": t.index, "prompt": t.prompt, "ts": tts.get(t.index)} for t in turns],
        "calls": calls,
        "files": files,
        "attribution": {"added": prov.total, "unattributed": prov.unattributed},
        "audit": {"verdict": str(audit.get("pr_verdict")), "reqs": reqs} if audit else None,
        "audit_error": audit_error,
        "source": source,
        "links": links or {},
    }


def _embed(data: dict) -> str:
    return (
        json.dumps(data, ensure_ascii=False, default=str)
        .replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def render_data(data: dict) -> str:
    tpl = (Path(__file__).parent / "report_template.html").read_text(encoding="utf-8")
    sid = str(data["session"].get("session_id") or "")[:8]
    return tpl.replace("__TITLE__", f"AgentBox {''.join(c for c in sid if c.isalnum() or c == '-')}").replace(
        "__DATA__", _embed(data)
    )
