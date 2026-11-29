"""`agentbox doctor`: check that recording works end to end, and how long a hook takes here."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from . import hooks
from .store import connect, db_path, home_dir

AGENT_NAMES = {"claude": "Claude Code", "codex": "Codex CLI", "gemini": "Gemini CLI", "cursor": "Cursor"}


class Report:
    def __init__(self) -> None:
        self.ok = True

    def line(self, good: bool | None, title: str, detail: str = "") -> None:
        """good: True = ok, None = warning, False = failure."""
        self.ok = self.ok and good is not False
        mark = "ok  " if good else ("warn" if good is None else "FAIL")
        print(f"[{mark}] {title}" + (f"\n       {detail}" if detail else ""))


def _fmt(ts: float | None) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else "-"


def time_command_hook(cmd: str, repo: str, store: str) -> tuple[subprocess.CompletedProcess, float, float]:
    """Run the hook command like an agent would: (first run, ms for a session's first event, ms per tool call)."""
    env = {**os.environ, "AGENTBOX_HOME": store}

    def fire(event: str) -> tuple[subprocess.CompletedProcess, float]:
        payload = json.dumps(
            {
                "session_id": "doctor",
                "hook_event_name": event,
                "cwd": repo,
                "tool_name": "Read",
                "tool_input": {"file_path": "x"},
            }
        )
        t = time.perf_counter()
        r = subprocess.run(cmd, shell=True, input=payload, text=True, capture_output=True, timeout=20, env=env)
        return r, (time.perf_counter() - t) * 1000

    first_run, first_ms = fire("SessionStart")
    later = sorted(fire("PostToolUse")[1] for _ in range(3))[1]
    return first_run, first_ms, later


def time_http_hook(url: str, repo: str) -> tuple[str, float]:
    """Ping `agentbox serve` and time dry-run hook POSTs (nothing is stored). Raises OSError if it is down."""
    base = url.split("/hook")[0]
    with urllib.request.urlopen(base + "/api/ping", timeout=3) as r:
        version = json.loads(r.read())["agentbox"]
    body = json.dumps({"session_id": "doctor", "hook_event_name": "PostToolUse", "cwd": repo}).encode()
    times = []
    for _ in range(5):
        req = urllib.request.Request(
            url,
            data=body,
            method="POST",
            headers={"Content-Type": "application/json", "X-AgentBox": "1", "X-AgentBox-Dry": "1"},
        )
        t = time.perf_counter()
        urllib.request.urlopen(req, timeout=5).read()
        times.append((time.perf_counter() - t) * 1000)
    return version, sorted(times)[2]


def check_agent(rep: Report, agent: str, project: str | None, user: bool) -> bool:
    path = hooks.settings_path(project, user, agent)
    if not path.exists():
        return False
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        rep.line(False, f"Could not read {path}", str(e))
        return False
    want = hooks.SPEC[agent]["events"]
    have = [e for e in hooks.installed_events(settings, agent) if e in want]
    if not have:
        return False
    missing = [e for e in want if e not in have]
    rep.line(
        not missing or None,
        f"{AGENT_NAMES[agent]} hooks in {path} for {len(have)} of {len(want)} events",
        f"missing: {', '.join(missing)} (re-run install-hooks --agent {agent})" if missing else "",
    )
    cmd = hooks.first_command(settings, agent)
    repo = str(Path(project or ".").resolve())
    if isinstance(cmd, dict):
        try:
            version, ms = time_http_hook(cmd["url"], repo)
            rep.line(
                True, f"  HTTP hook reaches AgentBox {version} at {cmd['url'].split('/hook')[0]}: {ms:.1f} ms per event"
            )
        except OSError as e:
            rep.line(
                False,
                f"  HTTP hook target {cmd['url']} is not answering",
                f"start it with: agentbox serve   (while it is down, events are lost; Claude Code shows a non-blocking error) [{e}]",
            )
        return True
    try:
        with tempfile.TemporaryDirectory() as td:
            first_run, first_ms, later_ms = time_command_hook(str(cmd), repo, td)
            stored = (Path(td) / "agentbox.db").exists()
        rep.line(
            first_run.returncode == 0 and stored and not first_run.stdout,
            f"  hook runs and records: {later_ms:.0f} ms per tool call, {first_ms:.0f} ms for a session's first event (reads git)",
            "" if stored else f"the command did not write a record: {cmd}\n       {first_run.stderr.strip()[:200]}",
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        rep.line(False, "  hook command could not run", str(e))
    return True


def run(project: str | None, user: bool) -> int:
    rep = Report()
    v = sys.version_info
    rep.line(v >= (3, 10), f"Python {sys.version.split()[0]}", "" if v >= (3, 10) else "AgentBox needs 3.10+")
    try:
        g = subprocess.run(["git", "--version"], capture_output=True, text=True, timeout=5)
        rep.line(g.returncode == 0, g.stdout.strip() or "git")
    except OSError:
        rep.line(False, "git not found on PATH", "AgentBox reads diffs with git")
    h = home_dir()
    try:
        con = connect()
        n = con.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        s = con.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
        last = con.execute("SELECT MAX(ts) FROM events").fetchone()[0]
        rep.line(
            True,
            f"Store {db_path(h)}",
            f"{s} session{'' if s == 1 else 's'}, {n} event{'' if n == 1 else 's'}, last event {_fmt(last)}",
        )
    except (OSError, sqlite3.Error) as e:
        rep.line(False, f"Store {db_path(h)} is not usable", str(e))
    log = h / "hook_errors.log"
    if log.exists() and log.stat().st_size:
        rows = [x for x in log.read_text(encoding="utf-8", errors="replace").splitlines() if x]
        ts, ev, tool, err = (rows[-1].split("\t") + ["", "", "", ""])[:4]
        rep.line(
            None,
            f"{len(rows)} hook run{'' if len(rows) == 1 else 's'} failed and may have lost an event",
            f"last: {_fmt(float(ts) if ts.isdigit() else None)} {ev} {tool or ''}: {err} (see {log})",
        )
    else:
        rep.line(True, "No failed hook runs recorded")
    found = [check_agent(rep, agent, project, user) for agent in hooks.SPEC]
    if not any(found):
        rep.line(
            None,
            "No AgentBox hooks found for any agent here",
            "Run: agentbox install-hooks [--agent claude|codex|gemini|cursor]"
            + (" --user" if user else f" --project {project or '.'}"),
        )
    root = os.environ.get("AGENTBOX_PR_AUDIT")
    if not root:
        rep.line(None, "Intent audit not configured", "Optional: set AGENTBOX_PR_AUDIT to a pr-intent-audit checkout")
    else:
        good = (Path(root) / "src" / "pr_audit").is_dir()
        py = os.environ.get("AGENTBOX_PR_AUDIT_PYTHON") or sys.executable
        rep.line(
            good and Path(py).exists(),
            f"Intent audit at {root}",
            (
                ""
                if (Path(root) / ".env").exists()
                else "no .env found there: the LLM judge needs GROQ_API_KEY or GEMINI_API_KEY"
            )
            + ("" if Path(py).exists() else f"; interpreter not found: {py}"),
        )
    return 0 if rep.ok else 1
