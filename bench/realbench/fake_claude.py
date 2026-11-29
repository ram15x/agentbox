#!/usr/bin/env python3
"""Stand-in for `claude -p` used to test the benchmark harness itself (no model involved).

Reads .claude/settings.json in the current folder and fires those hooks with payloads shaped like
Claude Code 2.1.332's, while really editing files: an Edit with structuredPatch, a Write, a Bash
heredoc and a Bash `sed` (which AgentBox cannot see inside, so its lines must score as `missed`).
"""

import difflib
import json
import re
import subprocess
import sys
import uuid
from pathlib import Path

args = sys.argv[1:]
cont = "--continue" in args
prompt = args[args.index("-p") + 1]
cwd = Path.cwd()
state = cwd / ".git" / "fake_session"
sid = state.read_text() if (cont and state.exists()) else str(uuid.uuid4())
state.write_text(sid)
hooks = json.loads((cwd / ".claude" / "settings.json").read_text())["hooks"]
n = [0]


def fire(ev, **kw):
    p = {"session_id": sid, "hook_event_name": ev, "cwd": str(cwd), **kw}
    for g in hooks.get(ev, []):
        for h in g["hooks"]:
            if h.get("type") == "http":  # like Claude Code's HTTP hooks: POST the payload, ignore failures
                import urllib.request

                try:
                    urllib.request.urlopen(
                        urllib.request.Request(
                            h["url"],
                            data=json.dumps(p).encode(),
                            method="POST",
                            headers={"Content-Type": "application/json", **h.get("headers", {})},
                        ),
                        timeout=10,
                    ).read()
                except OSError:
                    pass
            else:
                subprocess.run(h["command"], shell=True, input=json.dumps(p), text=True, capture_output=True)


def patch(old, new):
    out, cur = [], None
    for l in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=3):
        if l.startswith(("---", "+++")):
            continue
        m = re.match(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", l)
        if m:
            cur = {
                "oldStart": int(m[1]),
                "oldLines": int(m[2] or 1),
                "newStart": int(m[3]),
                "newLines": int(m[4] or 1),
                "lines": [],
            }
            out.append(cur)
        elif cur is not None:
            cur["lines"].append(l)
    return out


def tool(name, ti, resp=None, fail=None):
    n[0] += 1
    tid = f"toolu_fake_{sid[:6]}_{n[0]}"
    if fail:
        fire("PostToolUseFailure", tool_name=name, tool_input=ti, tool_use_id=tid, error=fail)
    else:
        fire("PostToolUse", tool_name=name, tool_input=ti, tool_use_id=tid, tool_response=resp or {})


def edit(path, new):
    f = cwd / path
    old = f.read_text() if f.exists() else ""
    f.write_text(new)
    tool(
        "Edit",
        {"file_path": str(f), "old_string": "x", "new_string": "y"},
        {"filePath": str(f), "structuredPatch": patch(old, new), "userModified": False},
    )


if not cont:
    fire("SessionStart", source="startup")
fire("UserPromptSubmit", prompt=prompt)
inv = (cwd / "inventory.py").read_text()
if "sed" in prompt:
    new = inv.replace(
        "def restock(self, sku, n):\n        self.items[sku].qty += n",
        "def restock(self, sku, amount):\n        self.items[sku].qty += amount",
    )
    (cwd / "inventory.py").write_text(new)
    tool("Bash", {"command": "sed -i 's/n)/amount)/' inventory.py"}, {"stdout": ""})
elif "docstring" in prompt:
    # like real sessions: edit through a Python script run by Bash (no heredoc of the file itself)
    new = inv.replace("    def remove(self, sku):\n", '    def remove(self, sku):\n        """Remove an item."""\n')
    (cwd / "inventory.py").write_text(new)
    tool(
        "Bash",
        {
            "command": "python - <<'EOF'\ns=open('inventory.py').read()\n# insert docstrings\nopen('inventory.py','w').write(s)\nEOF"
        },
        {"stdout": ""},
    )
elif "heredoc" in prompt:
    body = "import csv\n\n\ndef load_csv(path):\n    with open(path) as f:\n        return list(csv.reader(f))\n"
    (cwd / "csv_io.py").write_text(body)
    tool("Bash", {"command": "cat > csv_io.py <<'EOF'\n" + body.rstrip("\n") + "\nEOF\nls nope"}, fail="Exit code 2")
elif "pricing" in prompt:
    body = "def apply_discount(price, pct):\n    return price * (1 - pct / 100)\n"
    (cwd / "pricing.py").write_text(body)
    tool(
        "Write",
        {"file_path": str(cwd / "pricing.py"), "content": body},
        {"type": "create", "filePath": str(cwd / "pricing.py"), "content": body, "structuredPatch": []},
    )
else:
    edit(
        "inventory.py",
        inv.replace(
            "    def total_value(self):",
            "    def count(self):\n        return sum(i.qty for i in self.items.values())\n\n    def total_value(self):",
        ),
    )
    t = (cwd / "test_inventory.py").read_text()
    edit("test_inventory.py", t + "\n\ndef test_count():\n    assert make().count() == 13\n")
fire("Stop", stop_hook_active=False)
print("fake: done")
