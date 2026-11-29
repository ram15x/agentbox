"""Line-level provenance: which recorded tool call produced each added line of the net diff.

Method (deliberately simple and honest): for every Edit/MultiEdit/Write call we know the text the
agent inserted. For each added line in the final diff we attribute it to the LATEST such call that
inserted an identical (non-blank) line in the same file. Lines no recorded edit explains are
"unattributed" (shell commands, formatters, the human, or a lost event). We report that rate; we do
not hide it.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from . import diffparse

EDIT_TOOLS = {"Edit", "MultiEdit", "Write", "NotebookEdit"}


@dataclass
class Turn:
    index: int
    prompt: str
    event_id: int


@dataclass
class Insert:
    event_id: int
    turn: int
    tool: str
    tool_use_id: str | None
    path: str
    lines: set


def load_events(con, session_id: str):
    return [
        dict(r) | {"p": json.loads(r["raw"])}
        for r in con.execute("SELECT * FROM events WHERE session_id=? ORDER BY id", (session_id,))
    ]


def turns_and_inserts(events, repo_root: str | None):
    turns: list[Turn] = []
    inserts: list[Insert] = []
    for e in events:
        p = e["p"]
        if e["event"] == "UserPromptSubmit":
            prompt = p.get("prompt") or p.get("user_prompt") or ""
            turns.append(Turn(len(turns) + 1, str(prompt), e["id"]))
        elif e["event"] in ("PostToolUse", "PostToolUseFailure") and e["tool_name"] == "Bash":
            # Agents often write files with heredocs. A failed command may still have written
            # files (real capture: a heredoc followed by a deliberately failing `ls`).
            cmd = (p.get("tool_input") or {}).get("command") or ""
            lines = {ln.strip() for ln in str(cmd).splitlines() if ln.strip()}
            inserts.append(Insert(e["id"], len(turns), "Bash", e["tool_use_id"], "*", lines))
        elif e["event"] == "PostToolUse" and e["tool_name"] in EDIT_TOOLS:
            ti = p.get("tool_input") or {}
            tr = p.get("tool_response") if isinstance(p.get("tool_response"), dict) else {}
            path = ti.get("file_path") or ti.get("notebook_path") or ""
            lines = _patch_added(tr)
            if lines is None:  # no structuredPatch: fall back to the text the agent supplied
                texts = []
                if e["tool_name"] == "Write":
                    texts.append(ti.get("content") or "")
                elif e["tool_name"] == "Edit":
                    texts.append(ti.get("new_string") or "")
                elif e["tool_name"] == "MultiEdit":
                    texts += [x.get("new_string") or "" for x in (ti.get("edits") or []) if isinstance(x, dict)]
                else:
                    texts.append(ti.get("new_source") or "")
                lines = {ln.strip() for t in texts for ln in str(t).splitlines() if ln.strip()}
            inserts.append(Insert(e["id"], len(turns), e["tool_name"], e["tool_use_id"], _rel(path, repo_root), lines))
    return turns, inserts


def _patch_added(tr: dict):
    """Added lines from a real tool_response (verified shape: structuredPatch = [{lines: [' x','-y','+z']}]).
    Write/create has an empty patch and the whole content is new. None = shape not recognised."""
    sp = tr.get("structuredPatch")
    if isinstance(sp, list) and sp:
        out = set()
        for h in sp:
            for ln in (h.get("lines") or []) if isinstance(h, dict) else []:
                if isinstance(ln, str) and ln.startswith("+") and ln[1:].strip():
                    out.add(ln[1:].strip())
        return out
    if tr.get("type") == "create" and isinstance(tr.get("content"), str):
        return {ln.strip() for ln in tr["content"].splitlines() if ln.strip()}
    return None


def _rel(path: str, root: str | None) -> str:
    """Repo-relative POSIX path. Payload paths and git's repo root can name the same folder
    differently (Windows 8.3 short names such as RUNNER~1, symlinks, drive-letter case), so a plain
    prefix check is tried first and the resolved real paths second."""
    if not path:
        return ""
    p = path.replace("\\", "/")
    if root:
        r = root.replace("\\", "/").rstrip("/") + "/"
        if p.lower().startswith(r.lower()):
            return p[len(r) :]
        if os.path.isabs(path):
            try:
                rp, rr = Path(path).resolve(), Path(root).resolve()
                return rp.relative_to(rr).as_posix()
            except (OSError, ValueError, RuntimeError):
                pass
            try:  # resolve() cannot expand a short name for a file that no longer exists: resolve its folder
                rp = Path(path).parent.resolve() / Path(path).name
                return rp.relative_to(Path(root).resolve()).as_posix()
            except (OSError, ValueError, RuntimeError):
                pass
    return p.lstrip("/") if not os.path.isabs(path) else p


@dataclass
class LineProv:
    path: str
    line: int
    text: str
    event_id: int | None
    turn: int | None
    tool: str | None


@dataclass
class Provenance:
    lines: list[LineProv] = field(default_factory=list)

    @property
    def total(self):
        return len(self.lines)

    @property
    def unattributed(self):
        return sum(1 for x in self.lines if x.event_id is None)

    def rate(self) -> float:
        return 0.0 if not self.lines else 1 - self.unattributed / len(self.lines)


def attribute(diff_text: str, inserts: list[Insert]) -> Provenance:
    out = Provenance()
    by_path: dict[str, list[Insert]] = {}
    for i in inserts:
        by_path.setdefault(i.path, []).append(i)
    for fd in diffparse.parse(diff_text):
        cands = sorted(by_path.get(fd.path, []) + by_path.get("*", []), key=lambda i: i.event_id)
        for h in fd.hunks:
            for no, text in h.added:
                key = text.strip()
                if not key:
                    continue  # blank lines carry no signal; excluded from the rate
                hit = None
                for ins in reversed(cands):  # latest first
                    if key in ins.lines:
                        hit = ins
                        break
                out.lines.append(
                    LineProv(
                        fd.path,
                        no,
                        text,
                        hit.event_id if hit else None,
                        hit.turn if hit else None,
                        hit.tool if hit else None,
                    )
                )
    return out


def summarize(prov: Provenance, turns: list[Turn]) -> dict:
    per_turn: dict[int, int] = {}
    per_file: dict[str, dict] = {}
    for x in prov.lines:
        f = per_file.setdefault(x.path, {"added": 0, "unattributed": 0})
        f["added"] += 1
        if x.event_id is None:
            f["unattributed"] += 1
        elif x.turn:
            per_turn[x.turn] = per_turn.get(x.turn, 0) + 1
    return {
        "added_lines": prov.total,
        "unattributed": prov.unattributed,
        "attributed_rate": round(prov.rate(), 4),
        "per_turn": per_turn,
        "per_file": per_file,
    }
