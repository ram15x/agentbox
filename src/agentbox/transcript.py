"""The "why" behind each tool call: the assistant's visible text right before it, from the agent's transcript.

Claude Code writes a JSONL transcript (`transcript_path` in every hook payload); assistant messages carry
content blocks such as {"type": "text", "text": ...} and {"type": "tool_use", "id": "toolu_...", ...}.
The format is not a stable interface (Codex says the same of its own), so this reads defensively:
it walks every JSON line, keeps the latest text blocks, and when it meets a tool-use block with an id,
the text seen since the previous tool use becomes that call's "why". Thinking blocks are skipped.
Unknown formats simply yield nothing.
"""

from __future__ import annotations

import json
from pathlib import Path

MAX_BYTES = 30_000_000
MAX_WHY = 700


def _blocks(obj):
    """Yield content blocks (dicts with a 'type') found anywhere in a transcript line, in order."""
    if isinstance(obj, dict):
        t = obj.get("type")
        if t in ("text", "tool_use", "function_call") and ("text" in obj or "id" in obj or "call_id" in obj):
            yield obj
            return
        if t in ("thinking", "redacted_thinking", "reasoning"):
            return
        for k in ("message", "content", "payload", "item"):
            if k in obj:
                yield from _blocks(obj[k])
    elif isinstance(obj, list):
        for x in obj:
            yield from _blocks(x)


def extract(path: str | Path) -> dict[str, str]:
    p = Path(path)
    try:
        if not p.is_file() or p.stat().st_size > MAX_BYTES:
            return {}
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {}
    out: dict[str, str] = {}
    pending: list[str] = []
    for ln in lines:
        try:
            obj = json.loads(ln)
        except ValueError:
            continue
        role = None
        if isinstance(obj, dict):
            role = (
                obj.get("type")
                if obj.get("type") in ("user", "assistant")
                else (obj.get("message") or {}).get("role")
                if isinstance(obj.get("message"), dict)
                else None
            )
        if role == "user":
            pending = []  # a new user turn (or tool result) resets the explanation
        for b in _blocks(obj):
            if b.get("type") == "text":
                if role != "user" and str(b.get("text", "")).strip():
                    pending.append(str(b["text"]).strip())
            else:
                tid = b.get("id") or b.get("call_id")
                if tid and pending:
                    text = "\n".join(pending)
                    out[str(tid)] = text if len(text) <= MAX_WHY else text[:MAX_WHY].rsplit(" ", 1)[0] + " ..."
                    pending = []
                elif tid:
                    pending = []
    return out
