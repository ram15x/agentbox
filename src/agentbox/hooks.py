"""Installing and removing AgentBox's hooks in each agent's settings file without touching anyone else's.

Formats (from each tool's hook documentation):
  claude  .claude/settings.json   {"hooks": {Event: [{"matcher"?, "hooks": [{"type","command","timeout"}]}]}}
  codex   .codex/hooks.json       same shape as Claude Code (timeout in seconds); project hooks need /hooks trust
  gemini  .gemini/settings.json   {"hooks": {Event: [{"matcher"?, "hooks": [{"name","type","command","timeout"(ms)}]}]}}
  cursor  .cursor/hooks.json      {"version": 1, "hooks": {event: [{"command", "type", "timeout"}]}}
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

SPEC = {
    "claude": {
        "file": (".claude", "settings.json"),
        "user": (".claude", "settings.json"),
        "events": [
            "SessionStart",
            "SessionEnd",
            "UserPromptSubmit",
            "PostToolUse",
            "PostToolUseFailure",
            "Stop",
            "SubagentStop",
        ],
        "tool_events": {"PostToolUse", "PostToolUseFailure"},
    },
    "codex": {
        "file": (".codex", "hooks.json"),
        "user": (".codex", "hooks.json"),
        "events": ["SessionStart", "SessionEnd", "UserPromptSubmit", "PostToolUse", "Stop", "SubagentStop"],
        "tool_events": {"PostToolUse"},
    },
    "gemini": {
        "file": (".gemini", "settings.json"),
        "user": (".gemini", "settings.json"),
        "events": ["SessionStart", "SessionEnd", "BeforeAgent", "AfterTool", "AfterAgent"],
        "tool_events": {"AfterTool"},
    },
    "cursor": {
        "file": (".cursor", "hooks.json"),
        "user": (".cursor", "hooks.json"),
        "events": [
            "sessionStart",
            "sessionEnd",
            "beforeSubmitPrompt",
            "postToolUse",
            "postToolUseFailure",
            "afterFileEdit",
            "afterShellExecution",
            "stop",
            "subagentStop",
        ],
        "tool_events": set(),
    },
}
EVENTS = SPEC["claude"]["events"]  # kept for callers that mean Claude Code
TOOL_EVENTS = SPEC["claude"]["tool_events"]


def is_ours(entry) -> bool:
    """An AgentBox hook entry: a command running the collector, or an HTTP hook to `agentbox serve`."""
    if isinstance(entry, dict):
        if entry.get("type") == "http":
            return "X-AgentBox" in (entry.get("headers") or {}) and "/hook" in str(entry.get("url", ""))
        entry = entry.get("command", "")
    c = (entry or "").replace("\\", "/")
    return "-m agentbox hook" in c or ("agentbox" in c and "tools/hook.py" in c)


def http_entry(port: int = 8765, agent: str = "claude") -> dict:
    return {
        "type": "http",
        "url": f"http://127.0.0.1:{port}/hook/{agent}",
        "headers": {"X-AgentBox": "1"},
        "timeout": 10,
    }


def default_command(python: str | None = None, agent: str = "claude") -> str:
    py = python or sys.executable
    try:
        importable = (
            subprocess.run(
                [py, "-c", "import agentbox"],
                capture_output=True,
                timeout=20,
                cwd=str(Path.home()),
                env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"},
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        importable = False
    suffix = "" if agent == "claude" else f" --agent {agent}"
    if importable:
        return f'"{py}" -m agentbox hook{suffix}'
    shim = Path(__file__).resolve().parents[2] / "tools" / "hook.py"  # running from a source checkout
    return f'"{py}" "{shim.as_posix()}"{suffix}'


def _entry(agent: str, command: str | dict) -> dict:
    if isinstance(command, dict):  # a prepared HTTP hook entry
        return dict(command)
    if agent == "gemini":
        return {"name": "agentbox", "type": "command", "command": command, "timeout": 10000}
    if agent == "cursor":
        return {"command": command, "type": "command", "timeout": 10}
    return {"type": "command", "command": command, "timeout": 10}


def merged(settings: dict, command: str | dict, agent: str = "claude") -> dict:
    spec = SPEC[agent]
    out = json.loads(json.dumps(settings))
    if agent == "cursor":
        out.setdefault("version", 1)
    hooks = out.setdefault("hooks", {})
    for ev in spec["events"]:
        groups = hooks.setdefault(ev, [])
        if agent == "cursor":  # flat list of entries
            groups[:] = [h for h in groups if not is_ours(h)]
            groups.append(_entry(agent, command))
            continue
        for g in groups:  # drop any older AgentBox entry so re-installing never duplicates
            g["hooks"] = [h for h in g.get("hooks", []) if not is_ours(h)]
        groups[:] = [g for g in groups if g.get("hooks")]
        e = _entry(agent, command)
        groups.append({"matcher": "*", "hooks": [e]} if ev in spec["tool_events"] else {"hooks": [e]})
    return out


def removed(settings: dict, agent: str = "claude") -> tuple[dict, int]:
    out = json.loads(json.dumps(settings))
    n = 0
    hooks = out.get("hooks") or {}
    for ev in list(hooks):
        if agent == "cursor":
            before = len(hooks[ev])
            hooks[ev] = [h for h in hooks[ev] if not is_ours(h)]
            n += before - len(hooks[ev])
        else:
            for g in hooks[ev]:
                before = len(g.get("hooks", []))
                g["hooks"] = [h for h in g.get("hooks", []) if not is_ours(h)]
                n += before - len(g["hooks"])
            hooks[ev] = [g for g in hooks[ev] if g.get("hooks")]
        if not hooks[ev]:
            del hooks[ev]
    if "hooks" in out and not out["hooks"]:
        del out["hooks"]
        if agent == "cursor" and set(out) == {"version"}:
            out = {}
    return out, n


def settings_path(project: str | None, user: bool, agent: str = "claude") -> Path:
    spec = SPEC[agent]
    if user:
        return Path.home().joinpath(*spec["user"])
    return Path(project or ".").resolve().joinpath(*spec["file"])


def write_with_backup(path: Path, data: dict) -> Path | None:
    backup = None
    if path.exists():
        backup = path.with_name(f"{path.name}.agentbox-backup-{time.strftime('%Y%m%d-%H%M%S')}")
        shutil.copy2(path, backup)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return backup


def installed_events(settings: dict, agent: str = "claude") -> list[str]:
    out = []
    for ev, groups in (settings.get("hooks") or {}).items():
        if agent == "cursor":
            if any(is_ours(h) for h in groups):
                out.append(ev)
        elif any(is_ours(h) for g in groups for h in g.get("hooks", [])):
            out.append(ev)
    return out


def first_command(settings: dict, agent: str = "claude") -> str | None:
    for _ev, groups in (settings.get("hooks") or {}).items():
        for g in groups:
            hs = [g] if agent == "cursor" else g.get("hooks", [])
            for h in hs:
                if is_ours(h):
                    return h.get("command") or h

    return None
