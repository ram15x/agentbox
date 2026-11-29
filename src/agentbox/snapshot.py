"""Repo-state snapshots taken when the agent stops, so a report shows the session as it ended,
not the working tree as it is today (later edits would otherwise leak into old reports)."""

from __future__ import annotations

import json
import zlib
from pathlib import Path

from . import diffparse, gitmeta

MAX_FILE = 512_000
MAX_TOTAL = 5_000_000


def take(repo: str, base: str) -> bytes | None:
    try:
        diff = gitmeta.net_diff(repo, base)
    except (ValueError, OSError):
        return None
    files, skipped, total = {}, [], len(diff)
    for fd in diffparse.parse(diff):
        f = Path(repo) / fd.path
        try:
            if fd.is_deleted or not f.is_file():
                continue
            if f.stat().st_size > MAX_FILE:
                skipped.append(fd.path)
                continue
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if total + len(text) > MAX_TOTAL:
            skipped.append(fd.path)
            continue
        files[fd.path] = text
        total += len(text)
    if len(diff) > MAX_TOTAL:
        return None
    return zlib.compress(json.dumps({"diff": diff, "files": files, "skipped": skipped}).encode("utf-8"), 6)


def load(blob: bytes) -> dict:
    return json.loads(zlib.decompress(blob).decode("utf-8"))
