import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from helpers import _session_with_stop, ev, git  # noqa: F401

from agentbox import collector, gitmeta
from agentbox.redact import redact, redact_text
from agentbox.store import connect


def test_redaction():
    assert "sk-" not in redact_text("key sk-abcdefghijklmnopqrstuvwxyz123456")
    assert "ghp_" not in redact_text("ghp_" + "a" * 36)
    assert "hunter2hunter2" not in redact_text("export API_TOKEN=hunter2hunter2")
    assert "supersecretvalue" not in redact_text('{"api_key": "supersecretvalue"}')
    assert "PRIVATE" not in redact_text("-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----")
    assert redact({"a": ["AKIAABCDEFGHIJKLMNOP"]}) == {"a": ["[REDACTED]"]}
    assert redact_text("normal code x = 1") == "normal code x = 1"


def test_late_join_is_flagged(repo, tmp_path):
    home = tmp_path / "h"
    ev(home, "late", "UserPromptSubmit", repo, prompt="x")
    con = connect(home)
    assert con.execute("SELECT start_known FROM sessions").fetchone()[0] == 0


def test_secrets_never_stored(repo, tmp_path):
    home = tmp_path / "h"
    ev(home, "s3", "UserPromptSubmit", repo, prompt="use key sk-abcdefghijklmnopqrstuvwxyz123456 now")
    raw = connect(home).execute("SELECT raw FROM events").fetchone()[0]
    assert "sk-abcdefghijkl" not in raw


def test_hook_fail_open_and_silent(tmp_path):
    env = {**os.environ, "AGENTBOX_HOME": str(tmp_path / "x")}
    src = str(Path(__file__).resolve().parents[1] / "src")
    for stdin in ("not json", "", "[1,2]", '{"session_id": "a"}'):
        r = subprocess.run(
            [sys.executable, "-m", "agentbox", "hook"],
            input=stdin,
            text=True,
            capture_output=True,
            env={**env, "PYTHONPATH": src},
        )
        assert r.returncode == 0 and r.stdout == "" and r.stderr == ""


def test_unwritable_home_still_exit0(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    src = str(Path(__file__).resolve().parents[1] / "src")
    r = subprocess.run(
        [sys.executable, "-m", "agentbox", "hook"],
        input='{"session_id":"a"}',
        text=True,
        capture_output=True,
        env={**os.environ, "AGENTBOX_HOME": str(blocker / "sub"), "PYTHONPATH": src},
    )
    assert r.returncode == 0 and r.stderr == ""


def test_hook_shim_records_silently(tmp_path):
    root = Path(__file__).resolve().parents[1]
    home = tmp_path / "h"
    r = subprocess.run(
        [sys.executable, str(root / "tools" / "hook.py")],
        input='{"session_id":"shim","hook_event_name":"UserPromptSubmit","cwd":"/nonexistent","prompt":"hi"}',
        text=True,
        capture_output=True,
        env={**os.environ, "AGENTBOX_HOME": str(home)},
    )
    assert r.returncode == 0 and r.stdout == "" and r.stderr == ""
    assert connect(home).execute("SELECT COUNT(*) FROM events").fetchone()[0] == 1


def test_hook_shim_exits_0_when_package_missing(tmp_path):
    """If AgentBox cannot even be imported (moved, half-installed), the hook must still not break the agent."""
    import shutil

    lone = tmp_path / "x" / "tools"
    lone.mkdir(parents=True)
    shutil.copy(Path(__file__).resolve().parents[1] / "tools" / "hook.py", lone / "hook.py")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    r = subprocess.run(
        [sys.executable, "-I", "-S", str(lone / "hook.py")],
        input='{"session_id":"a"}',
        text=True,
        capture_output=True,
        env=env,
        cwd=str(tmp_path),
    )
    assert r.returncode == 0 and r.stdout == "" and r.stderr == ""


def test_concurrent_hooks_lose_nothing(tmp_path, repo):
    """Parallel tool calls fire hooks at once. Before the fix, 2-3 of 40-80 events were lost
    (lock timeouts and a race on creating the session row)."""
    from concurrent.futures import ThreadPoolExecutor

    src = str(Path(__file__).resolve().parents[1] / "src")
    home = tmp_path / "h"
    env = {**os.environ, "AGENTBOX_HOME": str(home), "PYTHONPATH": src}

    def fire(i):
        p = {
            "session_id": "race",
            "hook_event_name": "PostToolUse",
            "cwd": str(repo),
            "tool_name": "Read",
            "tool_use_id": f"t{i}",
            "tool_input": {"file_path": "x"},
        }
        return subprocess.run(
            [sys.executable, "-m", "agentbox", "hook"], input=json.dumps(p), text=True, capture_output=True, env=env
        ).returncode

    with ThreadPoolExecutor(30) as ex:
        codes = list(ex.map(fire, range(30)))
    assert codes == [0] * 30
    con = connect(home)
    assert con.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 30
    assert con.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1


def test_state_snapshots_can_be_disabled(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTBOX_STATE_SNAPSHOTS", "0")
    home = tmp_path / "h"
    collector.record({"session_id": "o", "hook_event_name": "SessionStart", "cwd": str(repo)}, home=home)
    (repo / "app.py").write_text("changed\n")
    collector.record(
        {
            "session_id": "o",
            "hook_event_name": "PostToolUse",
            "cwd": str(repo),
            "tool_name": "Bash",
            "tool_input": {"command": "x"},
        },
        home=home,
    )
    assert connect(home).execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 0


def test_hook_agent_flag_via_cli(tmp_path):
    src = str(Path(__file__).resolve().parents[1] / "src")
    home = tmp_path / "h"
    r = subprocess.run(
        [sys.executable, "-m", "agentbox", "hook", "--agent", "codex"],
        input='{"session_id":"z","hook_event_name":"Stop"}',
        text=True,
        capture_output=True,
        env={**os.environ, "AGENTBOX_HOME": str(home), "PYTHONPATH": src},
    )
    assert r.returncode == 0 and r.stdout == ""
    assert json.loads(connect(home).execute("SELECT raw FROM events").fetchone()[0])["agent"] == "codex"


def test_describe_one_git_call(repo, tmp_path):
    root, head, branch = gitmeta.describe(repo)
    assert root and Path(root).resolve() == Path(repo).resolve() and head == gitmeta.head(repo) and branch
    empty = tmp_path / "empty"
    empty.mkdir()
    subprocess.run(["git", "-C", str(empty), "init", "-q"], check=True)
    r2, h2, _ = gitmeta.describe(empty)  # no commits yet
    assert r2 and h2 is None
    assert gitmeta.describe(tmp_path / "not-a-repo-dir-that-does-not-exist") == (None, None, None)


def test_git_ref_validation(repo):
    with pytest.raises(ValueError):
        gitmeta.net_diff(repo, "--output=/tmp/x")
    with pytest.raises(ValueError):
        gitmeta.net_diff(repo, "HEAD; rm -rf /")


def test_resolve_last(repo, tmp_path):
    from agentbox.store import resolve_session

    home = tmp_path / "h"
    collector.record({"session_id": "old", "hook_event_name": "SessionStart", "cwd": str(repo)}, home=home, now=1)
    collector.record({"session_id": "new", "hook_event_name": "SessionStart", "cwd": str(repo)}, home=home, now=2)
    assert resolve_session(connect(home), "last") == "new"


def test_payload_with_text_the_locale_cannot_decode_is_still_recorded(tmp_path):
    """Found by the open-source benchmark: Edit payloads carry the whole original file, and a byte such
    as 0x90 (inside UTF-8 CJK text) is undefined in Windows' cp1252. Reading stdin through the locale
    codec raised, the fail-open handler swallowed it, and the event was silently lost."""
    payload = {
        "hook_event_name": "PostToolUse",
        "session_id": "s-utf8",
        "tool_name": "Edit",
        "tool_use_id": "t1",
        "cwd": str(tmp_path),
        "tool_input": {"file_path": "a.py"},
        "tool_response": {"originalFile": '("無限", False), ("mañana", False)'},
    }
    env = {**os.environ, "AGENTBOX_HOME": str(tmp_path / "h"), "PYTHONIOENCODING": "cp1252"}
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    r = subprocess.run(
        [sys.executable, "-m", "agentbox", "hook"],
        input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        env=env,
        capture_output=True,
        timeout=30,
    )
    assert r.returncode == 0 and r.stdout == b""
    db = connect(tmp_path / "h")
    assert db.execute("SELECT COUNT(*) FROM events WHERE tool_name='Edit'").fetchone()[0] == 1


def test_failed_hook_run_leaves_a_trace_and_doctor_reports_it(tmp_path, monkeypatch, capsys):
    """A fail-open hook must still say, afterwards, that it failed (the cp1252 bug was invisible)."""
    monkeypatch.setenv("AGENTBOX_HOME", str(tmp_path))
    r = subprocess.run(
        [sys.executable, "-m", "agentbox", "hook"],
        input=b"{ this is not json",
        env={
            **os.environ,
            "AGENTBOX_HOME": str(tmp_path),
            "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
        },
        capture_output=True,
        timeout=30,
    )
    assert r.returncode == 0 and r.stdout == b""
    assert "JSONDecodeError" in (tmp_path / "hook_errors.log").read_text()
    from agentbox import doctor

    doctor.run(None, False)
    assert "failed and may have lost an event" in capsys.readouterr().out
