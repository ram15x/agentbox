"""Small, safe git helpers. Argument lists only (never a shell); every call has a timeout."""

from __future__ import annotations

import subprocess
from pathlib import Path

MAX_UNTRACKED_BYTES = 200_000


def _git(cwd, *args, timeout: float = 5.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def repo_root(cwd) -> str | None:
    try:
        r = _git(cwd, "rev-parse", "--show-toplevel", timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() or None if r.returncode == 0 else None


def head(cwd) -> str | None:
    try:
        r = _git(cwd, "rev-parse", "HEAD", timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def branch(cwd) -> str | None:
    try:
        r = _git(cwd, "rev-parse", "--abbrev-ref", "HEAD", timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def describe(cwd) -> tuple[str | None, str | None, str | None]:
    """(repo root, HEAD commit, branch) with ONE git process: process start-up is the slow part on Windows."""
    try:
        r = _git(cwd, "rev-parse", "--show-toplevel", "HEAD", "--abbrev-ref", "HEAD", timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        return None, None, None
    lines = r.stdout.splitlines()
    if r.returncode == 0 and len(lines) >= 3:
        return lines[0].strip() or None, lines[1].strip() or None, lines[2].strip() or None
    root = repo_root(cwd)  # e.g. a repo without commits yet: HEAD does not resolve
    return root, None, None


def is_dirty(cwd) -> bool | None:
    try:
        r = _git(cwd, "status", "--porcelain", timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    return bool(r.stdout.strip())


def _check_ref(ref: str) -> str:
    if not ref or ref.startswith("-") or any(c in ref for c in " \t\n\r\0;|&$`<>\\"):
        raise ValueError(f"not a plain git ref: {ref!r}")
    return ref


def net_diff(repo, base: str) -> str:
    """Unified diff from `base` to the current working tree, including new untracked text files."""
    r = _git(repo, "diff", "--no-color", "--no-ext-diff", "-U3", _check_ref(base), "--", timeout=30)
    if r.returncode != 0:
        raise ValueError(f"git diff failed: {r.stderr.strip()[:200]}")
    out = r.stdout
    lst = _git(repo, "ls-files", "--others", "--exclude-standard", "-z", timeout=15)
    if lst.returncode == 0:
        for rel in [x for x in lst.stdout.split("\0") if x]:
            f = Path(repo) / rel
            try:
                if not f.is_file() or f.stat().st_size > MAX_UNTRACKED_BYTES or b"\0" in f.read_bytes()[:8000]:
                    continue
            except OSError:
                continue
            d = _git(
                repo, "diff", "--no-color", "--no-ext-diff", "--no-index", "-U3", "--", "/dev/null", rel, timeout=15
            )
            if d.stdout:  # exit code 1 only means "differs"
                out += d.stdout
    return out
