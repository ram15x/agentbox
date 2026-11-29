"""Provenance v2: replay recorded edits as patches onto a per-line ownership map.

Idea: start from the file as it was at the session's base commit, apply every recorded Edit/Write
patch (and Bash `cat > f <<EOF` heredocs) in order, tagging each inserted line with the call that
inserted it. At the end, align that replayed state with the real file on disk; lines that match keep
their owner, anything that does not match (sed, formatters, humans, lost events) is "unattributed".
Unlike v1's "identical text => latest call", position and history decide, so repeated lines such as
`pass` are no longer confused.
"""

from __future__ import annotations

import difflib
import re
import subprocess
from pathlib import Path

from . import diffparse
from .gitmeta import _check_ref
from .provenance import EDIT_TOOLS, LineProv, Provenance, _rel

HEREDOC = re.compile(
    r"cat\s*(>>?)\s*(\"[^\"\n]+\"|'[^'\n]+'|[^\s<>|;&]+)\s*<<-?\s*['\"]?(\w+)['\"]?[ \t]*\n(.*?)\n\3[ \t]*(?:\n|$)",
    re.S,
)


def _unquote(s: str) -> str:
    return s[1:-1] if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'" else s


def _base_lines(repo: str, base: str, rel: str) -> list[str]:
    r = subprocess.run(
        ["git", "-C", repo, "show", f"{_check_ref(base)}:{rel}"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return r.stdout.splitlines() if r.returncode == 0 else []


def _find(st, block, start):
    n = len(block)
    texts = [t for t, _ in st]
    for k in range(start, len(texts) - n + 1):
        if texts[k : k + n] == block:
            return k
    return None


def apply_patch(st: list, hunks: list, owner) -> list:
    out, i = [], 0
    for h in hunks:
        if not isinstance(h, dict):
            continue
        a, n = int(h.get("oldStart", 0)), int(h.get("oldLines", 0))
        lines = [x for x in (h.get("lines") or []) if isinstance(x, str)]
        pos = a if n == 0 else a - 1
        old_side = [x[1:] for x in lines if x[:1] in (" ", "-")]
        if old_side and [t for t, _ in st[pos : pos + len(old_side)]] != old_side:
            found = _find(st, old_side, i)
            if found is None:
                # State drifted (an invisible change such as sed, a formatter or a human edit happened
                # in between). Merge loosely: keep '+' lines, drop '-' lines wherever they still are.
                pos = min(max(pos, i), len(st))
                out += st[i:pos]
                j = pos
                for x in lines:
                    tag, txt = x[:1], x[1:]
                    if tag == "+":
                        out.append([txt, owner])
                        continue
                    k = next((q for q in range(j, len(st)) if st[q][0] == txt), None)
                    if k is None:
                        continue
                    out += st[j:k] if tag == "-" else st[j : k + 1]
                    j = k + 1
                i = j
                continue
            pos = found
        if pos < i or pos > len(st):
            continue
        out += st[i:pos]
        j = pos
        for x in lines:
            tag, txt = x[:1], x[1:]
            if tag == " ":
                out.append(st[j])
                j += 1
            elif tag == "-":
                j += 1
            elif tag == "+":
                out.append([txt, owner])
        i = j
    return out + st[i:]


def apply_text(st: list, new_texts: list[str], owner) -> list:
    """Replace the whole file with new_texts; only lines that differ get the new owner."""
    sm = difflib.SequenceMatcher(None, [t for t, _ in st], new_texts, autojunk=False)
    out = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            out += st[i1:i2]
        elif tag in ("replace", "insert"):
            out += [[t, owner] for t in new_texts[j1:j2]]
    return out


def apply_state(files: dict, state: dict, owner, base_of) -> None:
    """Bring the replayed files to a recorded repo state. Lines that differ get `owner`
    (a tool call, or None for changes made outside the agent before a prompt)."""
    changed = state.get("files") or {}
    skipped = set(state.get("skipped") or [])
    for path in set(files) | set(changed):
        if path in skipped:
            continue
        target = changed[path].split("\n") if path in changed else [t for t, _ in base_of(path)]
        if path in changed and target and target[-1] == "":
            target = target[:-1]
        cur = files.get(path)
        if cur is None:
            cur = base_of(path)
        files[path] = apply_text(cur, target, owner)


def replay(events, repo: str, base: str, root: str | None = None, states: dict | None = None):
    """Returns {rel_path: [[text, owner], ...]} where owner = (event_id, turn, tool) or None."""
    root = root or repo
    files: dict[str, list] = {}
    turn = 0

    def get(rel):
        if rel not in files:
            files[rel] = [[t, None] for t in _base_lines(repo, base, rel)]
        return files[rel]

    states = states or {}

    def base_of(rel):
        return [[t, None] for t in _base_lines(repo, base, rel)]

    for e in events:
        p = e["p"]
        ev = e["event"]
        if ev == "UserPromptSubmit":
            if e["id"] in states:  # edits made outside the agent since the last recorded state
                apply_state(files, states[e["id"]], None, base_of)
            turn += 1
            continue
        owner = (e["id"], turn, e.get("tool_name"))
        if e["id"] in states and ev in ("PostToolUse", "PostToolUseFailure"):
            apply_state(files, states[e["id"]], owner, base_of)
            continue
        ti = p.get("tool_input") or {}
        tr = p.get("tool_response") if isinstance(p.get("tool_response"), dict) else {}
        if ev == "PostToolUse" and e.get("tool_name") in EDIT_TOOLS and e["tool_name"] in ("Edit", "Write"):
            rel = _rel(ti.get("file_path") or "", root)
            if not rel:
                continue
            st = get(rel)
            sp = tr.get("structuredPatch")
            if tr.get("type") == "create" and isinstance(tr.get("content"), str):
                files[rel] = [[t, owner] for t in tr["content"].splitlines()]
            elif isinstance(sp, list) and (sp or tr.get("type") == "update"):
                files[rel] = apply_patch(st, sp, owner)
            elif e["tool_name"] == "Write":
                files[rel] = apply_text(st, str(ti.get("content") or "").splitlines(), owner)
            else:  # Edit without a patch: replace the text and diff
                old, new = str(ti.get("old_string") or ""), str(ti.get("new_string") or "")
                cur = "\n".join(t for t, _ in st)
                if old and old in cur:
                    cur = cur.replace(old, new) if ti.get("replace_all") else cur.replace(old, new, 1)
                    files[rel] = apply_text(st, cur.split("\n"), owner)
        elif ev in ("PostToolUse", "PostToolUseFailure") and e.get("tool_name") == "Bash":
            for m in HEREDOC.finditer(str(ti.get("command") or "")):
                target, body = _unquote(m.group(2)), m.group(4)
                rel = _rel(target, root) if (target.startswith("/") or ":" in target) else target.lstrip("./")
                cur = get(rel)
                lines = body.split("\n")
                if m.group(1) == ">>":
                    files[rel] = cur + [[t, owner] for t in lines]
                else:
                    files[rel] = apply_text(cur, lines, owner)
    return files


def attribute_replay(
    repo: str,
    base: str,
    events,
    diff_text: str,
    root: str | None = None,
    finals: dict | None = None,
    states: dict | None = None,
) -> Provenance:
    """finals: path -> file text at the moment to explain (a snapshot); default: read the working tree."""
    files = replay(events, repo, base, root, states)
    prov = Provenance()
    for fd in diffparse.parse(diff_text):
        if finals is not None and fd.path in finals:
            final = finals[fd.path].splitlines()
        else:
            try:
                final = (Path(repo) / fd.path).read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                final = []
        st = files.get(fd.path)
        if st is None:
            st = [[t, None] for t in _base_lines(repo, base, fd.path)]
        sm = difflib.SequenceMatcher(None, [t for t, _ in st], final, autojunk=False)
        owners: list = [None] * len(final)
        for tag, i1, i2, j1, _j2 in sm.get_opcodes():
            if tag == "equal":
                for k in range(i2 - i1):
                    owners[j1 + k] = st[i1 + k][1]
        for h in fd.hunks:
            for no, text in h.added:
                if not text.strip():
                    continue
                o = owners[no - 1] if 0 < no <= len(owners) else None
                prov.lines.append(
                    LineProv(fd.path, no, text, o[0] if o else None, o[1] if o else None, o[2] if o else None)
                )
    return prov
