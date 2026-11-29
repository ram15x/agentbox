"""The capture hook must never change agent behaviour: exit 0, no output, whatever goes wrong."""

import json
import os
import subprocess
import sys
from pathlib import Path

SCRIPT = str(Path(__file__).resolve().parents[1] / "tools" / "capture_payload.py")


def run(stdin, env_extra=None):
    env = {**os.environ, **(env_extra or {})}
    return subprocess.run([sys.executable, SCRIPT], input=stdin, capture_output=True, text=True, env=env, timeout=20)


def test_records_valid_payload_untouched(tmp_path):
    p = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "ls"}}
    r = run(json.dumps(p), {"AGENTBOX_CAPTURE_DIR": str(tmp_path)})
    assert r.returncode == 0 and r.stdout == "" and r.stderr == ""
    rec = json.loads((tmp_path / "raw.jsonl").read_text().splitlines()[0])
    assert rec["payload"] == p and rec["json_ok"] is True


def test_garbage_and_empty_stdin_still_exit_zero_silently(tmp_path):
    for s in ("not json {", "", "\x00\xff"):
        r = run(s, {"AGENTBOX_CAPTURE_DIR": str(tmp_path)})
        assert r.returncode == 0 and r.stdout == "" and r.stderr == ""


def test_unwritable_capture_dir_is_swallowed(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")  # a FILE where a directory is expected
    r = run("{}", {"AGENTBOX_CAPTURE_DIR": str(blocker / "sub")})
    assert r.returncode == 0 and r.stdout == "" and r.stderr == ""
