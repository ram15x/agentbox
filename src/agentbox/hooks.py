"""Installing and removing AgentBox's hooks in a Claude Code settings file without touching anyone else's."""
from __future__ import annotations
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

EVENTS = ["SessionStart", "SessionEnd", "UserPromptSubmit", "PostToolUse", "PostToolUseFailure", "Stop", "SubagentStop"]
TOOL_EVENTS = {"PostToolUse", "PostToolUseFailure"}


def is_ours(cmd: str) -> bool:
    c = (cmd or "").replace("\\", "/")
    return "-m agentbox hook" in c or ("agentbox" in c and c.rstrip('" ').endswith("tools/hook.py"))


def default_command(python: str | None = None) -> str:
    py = python or sys.executable
    try:
        importable = subprocess.run([py, "-c", "import agentbox"], capture_output=True, timeout=20,
                                    cwd=str(Path.home()), env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
                                    ).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        importable = False
    if importable:
        return f'"{py}" -m agentbox hook'
    shim = Path(__file__).resolve().parents[2] / "tools" / "hook.py"   # running from a source checkout
    return f'"{py}" "{shim.as_posix()}"'


def merged(settings: dict, command: str) -> dict:
    out = json.loads(json.dumps(settings))
    hooks = out.setdefault("hooks", {})
    for ev in EVENTS:
        groups = hooks.setdefault(ev, [])
        for g in groups:  # drop any older AgentBox entry so re-installing never duplicates
            g["hooks"] = [h for h in g.get("hooks", []) if not is_ours(h.get("command", ""))]
        groups[:] = [g for g in groups if g.get("hooks")]
        entry = {"type": "command", "command": command, "timeout": 10}
        if ev in TOOL_EVENTS:
            groups.append({"matcher": "*", "hooks": [entry]})
        else:
            groups.append({"hooks": [entry]})
    return out


def removed(settings: dict) -> tuple[dict, int]:
    out = json.loads(json.dumps(settings))
    n = 0
    hooks = out.get("hooks") or {}
    for ev in list(hooks):
        for g in hooks[ev]:
            before = len(g.get("hooks", []))
            g["hooks"] = [h for h in g.get("hooks", []) if not is_ours(h.get("command", ""))]
            n += before - len(g["hooks"])
        hooks[ev] = [g for g in hooks[ev] if g.get("hooks")]
        if not hooks[ev]:
            del hooks[ev]
    if "hooks" in out and not out["hooks"]:
        del out["hooks"]
    return out, n


def settings_path(project: str | None, user: bool) -> Path:
    if user:
        return Path.home() / ".claude" / "settings.json"
    return Path(project or ".").resolve() / ".claude" / "settings.json"


def write_with_backup(path: Path, data: dict) -> Path | None:
    backup = None
    if path.exists():
        backup = path.with_name(f"settings.json.agentbox-backup-{time.strftime('%Y%m%d-%H%M%S')}")
        shutil.copy2(path, backup)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return backup


def installed_events(settings: dict) -> list[str]:
    return [ev for ev, groups in (settings.get("hooks") or {}).items()
            if any(is_ours(h.get("command", "")) for g in groups for h in g.get("hooks", []))]
