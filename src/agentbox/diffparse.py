"""Minimal unified-diff parser: per file, per hunk, added lines with their new-file line numbers."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


@dataclass
class Hunk:
    old_start: int
    new_start: int
    added: list[tuple[int, str]] = field(default_factory=list)  # (new line no, text)
    removed: list[str] = field(default_factory=list)
    header: str = ""
    lines: list[tuple[str, int | None, str]] = field(default_factory=list)  # (' '|'+'|'-', new line no, text), in order


@dataclass
class FileDiff:
    path: str
    is_new: bool = False
    is_deleted: bool = False
    hunks: list[Hunk] = field(default_factory=list)


def _clean(p: str) -> str:
    p = p.split("\t")[0].strip()
    if p.startswith(("a/", "b/")):
        p = p[2:]
    return p


def parse(diff: str) -> list[FileDiff]:
    files: list[FileDiff] = []
    cur: FileDiff | None = None
    hunk: Hunk | None = None
    new_ln = 0
    old_path = None
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            cur, hunk, old_path = None, None, None
            continue
        if hunk is None:
            if line.startswith("--- "):
                old_path = line[4:]
            elif line.startswith("+++ "):
                newp = line[4:]
                path = _clean((old_path or newp) if newp.strip() == "/dev/null" else newp)
                cur = FileDiff(
                    path=path, is_new=(old_path or "").strip() == "/dev/null", is_deleted=newp.strip() == "/dev/null"
                )
                files.append(cur)
                continue
        m = _HUNK.match(line)
        if m and cur is not None:
            hunk = Hunk(old_start=int(m.group(1)), new_start=int(m.group(3)), header=line)
            cur.hunks.append(hunk)
            new_ln = hunk.new_start
            continue
        if hunk is None or cur is None:
            continue
        if line.startswith("+"):
            hunk.added.append((new_ln, line[1:]))
            hunk.lines.append(("+", new_ln, line[1:]))
            new_ln += 1
        elif line.startswith("-"):
            hunk.removed.append(line[1:])
            hunk.lines.append(("-", None, line[1:]))
        elif line.startswith("\\"):
            continue
        else:
            hunk.lines.append((" ", new_ln, line[1:]))
            new_ln += 1
    return files
