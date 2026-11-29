"""Ground-truth recorder for the real-session benchmark. NOT part of AgentBox.

Registered as a Claude Code hook next to AgentBox's. After every tool call (and before every prompt,
to catch edits made outside the agent) it commits the whole work tree into a shadow repository
`.git-truth`, with the event in the message. `git blame` over that history then says which tool call
last changed each line, computed by git from real file states, independently of AgentBox.
Always exits 0 and prints nothing.
"""

import json
import os
import subprocess
import sys
import time

LABELS = {
    "SessionStart": "start",
    "UserPromptSubmit": "external",
    "PostToolUse": "tool",
    "PostToolUseFailure": "tool",
    "Stop": "stop",
}


def git(work, *a):
    return subprocess.run(
        [
            "git",
            f"--git-dir={os.path.join(work, '.git-truth')}",
            f"--work-tree={work}",
            "-c",
            "user.name=truth",
            "-c",
            "user.email=truth@local",
            *a,
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )


def main():
    p = json.loads(sys.stdin.buffer.read().decode("utf-8", errors="replace") or "{}")
    ev = p.get("hook_event_name")
    work = p.get("cwd") or ""
    if ev not in LABELS or not os.path.isdir(os.path.join(work, ".git-truth")):
        return
    msg = json.dumps(
        {
            "kind": LABELS[ev],
            "event": ev,
            "tool_use_id": p.get("tool_use_id"),
            "tool": p.get("tool_name"),
            "session": p.get("session_id"),
            "ts": time.time(),
        }
    )
    for attempt in range(40):  # parallel tool calls fire hooks at once: queue on git's index lock
        r = git(work, "add", "-A")
        if r.returncode == 0:
            c = git(work, "commit", "-q", "--allow-empty", "-m", msg)
            if c.returncode == 0:
                return
            if "index.lock" not in c.stderr:
                return
        time.sleep(0.1 + 0.05 * attempt)


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        pass
    raise SystemExit(0)
