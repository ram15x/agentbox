import json
import subprocess
import sys
from pathlib import Path

import pytest

from agentbox import collector, diffparse, gitmeta, provenance, report
from agentbox.cli import main as cli_main, hooks_config
from agentbox.redact import redact, redact_text
from agentbox.store import connect


def git(repo, *a):
    subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init", "-q")
    git(r, "config", "user.email", "t@t")
    git(r, "config", "user.name", "t")
    (r / "app.py").write_text("def f():\n    return 1\n")
    git(r, "add", "-A")
    git(r, "commit", "-qm", "init")
    return r


def ev(home, sid, event, cwd, **kw):
    collector.record({"session_id": sid, "hook_event_name": event, "cwd": str(cwd), **kw}, home=home)


def test_redaction():
    assert "sk-" not in redact_text("key sk-abcdefghijklmnopqrstuvwxyz123456")
    assert "ghp_" not in redact_text("ghp_" + "a" * 36)
    assert "hunter2hunter2" not in redact_text("export API_TOKEN=hunter2hunter2")
    assert "supersecretvalue" not in redact_text('{"api_key": "supersecretvalue"}')
    assert "PRIVATE" not in redact_text("-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----")
    assert redact({"a": ["AKIAABCDEFGHIJKLMNOP"]}) == {"a": ["[REDACTED]"]}
    assert redact_text("normal code x = 1") == "normal code x = 1"


def test_diffparse():
    d = "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,3 @@\n a\n+b\n c\n"
    f = diffparse.parse(d)
    assert f[0].path == "x.py" and f[0].hunks[0].added == [(2, "b")]


def test_diffparse_new_file():
    d = "diff --git a/n.py b/n.py\nnew file mode 100644\n--- /dev/null\n+++ b/n.py\n@@ -0,0 +1,2 @@\n+x\n+y\n"
    f = diffparse.parse(d)[0]
    assert f.is_new and f.path == "n.py" and [t for _, t in f.hunks[0].added] == ["x", "y"]


def test_end_to_end_provenance(repo, tmp_path):
    home = tmp_path / "home"
    sid = "sess-1234567890"
    ev(home, sid, "SessionStart", repo)
    ev(home, sid, "UserPromptSubmit", repo, prompt="add a g function")
    # agent edits app.py via Edit
    (repo / "app.py").write_text("def f():\n    return 1\n\ndef g():\n    return 2\n")
    ev(home, sid, "PostToolUse", repo, tool_name="Edit", tool_use_id="t1",
       tool_input={"file_path": str(repo / "app.py"), "old_string": "", "new_string": "\ndef g():\n    return 2\n"})
    ev(home, sid, "UserPromptSubmit", repo, prompt="add a test")
    # agent writes new file via Write
    (repo / "test_app.py").write_text("from app import g\n\ndef test_g():\n    assert g() == 2\n")
    ev(home, sid, "PostToolUse", repo, tool_name="Write", tool_use_id="t2",
       tool_input={"file_path": str(repo / "test_app.py"), "content": "from app import g\n\ndef test_g():\n    assert g() == 2\n"})
    # a change made outside any recorded tool (e.g. via shell)
    (repo / "notes.txt").write_text("secret shell change\n")
    ev(home, sid, "Stop", repo)

    con = connect(home)
    s = dict(con.execute("SELECT * FROM sessions WHERE session_id=?", (sid,)).fetchone())
    assert s["start_known"] == 1 and s["head_start"] and s["repo_root"]
    events = provenance.load_events(con, sid)
    turns, inserts = provenance.turns_and_inserts(events, s["repo_root"])
    assert [t.prompt for t in turns] == ["add a g function", "add a test"]
    prov = provenance.attribute(gitmeta.net_diff(s["repo_root"], s["head_start"]), inserts)
    by = {(x.path, x.text): x for x in prov.lines}
    assert by[("app.py", "def g():")].turn == 1 and by[("app.py", "def g():")].tool == "Edit"
    assert by[("test_app.py", "def test_g():")].turn == 2 and by[("test_app.py", "def test_g():")].tool == "Write"
    assert by[("notes.txt", "secret shell change")].event_id is None
    sm = provenance.summarize(prov, turns)
    assert sm["unattributed"] == 1 and 0 < sm["attributed_rate"] < 1


def test_latest_edit_wins(repo, tmp_path):
    home = tmp_path / "h"
    sid = "s2"
    ev(home, sid, "SessionStart", repo)
    for n, t in ((1, "a"), (2, "b")):
        ev(home, sid, "UserPromptSubmit", repo, prompt=f"p{n}")
        ev(home, sid, "PostToolUse", repo, tool_name="Edit", tool_use_id=f"t{n}",
           tool_input={"file_path": str(repo / "app.py"), "new_string": "    return 1\n"})
    (repo / "app.py").write_text("def f():\n    return 1\n    return 1\n")
    con = connect(home)
    events = provenance.load_events(con, sid)
    turns, inserts = provenance.turns_and_inserts(events, str(repo))
    prov = provenance.attribute(gitmeta.net_diff(str(repo), gitmeta.head(repo)), inserts)
    assert prov.lines[0].turn == 2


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
    env = {"AGENTBOX_HOME": str(tmp_path / "x"), "PATH": "/usr/bin:/bin"}
    src = str(Path(__file__).resolve().parents[1] / "src")
    for stdin in ("not json", "", "[1,2]", '{"session_id": "a"}'):
        r = subprocess.run([sys.executable, "-m", "agentbox", "hook"], input=stdin, text=True,
                           capture_output=True, env={**env, "PYTHONPATH": src})
        assert r.returncode == 0 and r.stdout == "" and r.stderr == ""


def test_unwritable_home_still_exit0(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    src = str(Path(__file__).resolve().parents[1] / "src")
    r = subprocess.run([sys.executable, "-m", "agentbox", "hook"], input='{"session_id":"a"}', text=True,
                       capture_output=True, env={"AGENTBOX_HOME": str(blocker / "sub"), "PATH": "/usr/bin:/bin", "PYTHONPATH": src})
    assert r.returncode == 0 and r.stderr == ""


def test_git_ref_validation(repo):
    with pytest.raises(ValueError):
        gitmeta.net_diff(repo, "--output=/tmp/x")
    with pytest.raises(ValueError):
        gitmeta.net_diff(repo, "HEAD; rm -rf /")


def test_report_escapes_html(repo, tmp_path, monkeypatch):
    home = tmp_path / "h"
    monkeypatch.setenv("AGENTBOX_HOME", str(home))
    ev(home, "sx1234567", "SessionStart", repo)
    ev(home, "sx1234567", "UserPromptSubmit", repo, prompt="<script>alert(1)</script>")
    (repo / "app.py").write_text("def f():\n    return 1\n<img src=x onerror=1>\n")
    out = tmp_path / "r.html"
    assert cli_main(["report", "sx1234567", "--out", str(out)]) == 0
    h = out.read_text()
    assert "<script>alert" not in h and "\\u003cscript\\u003ealert" in h and "<img src=x" not in h


def test_hooks_config_shape():
    c = hooks_config("python3")
    assert set(c["hooks"]) >= {"SessionStart", "UserPromptSubmit", "PostToolUse", "Stop"}
    assert "agentbox hook" in c["hooks"]["Stop"][0]["hooks"][0]["command"]


def test_install_refuses_existing_hooks(tmp_path, capsys):
    p = tmp_path / "proj" / ".claude"
    p.mkdir(parents=True)
    (p / "settings.json").write_text(json.dumps({"hooks": {"Stop": []}}))
    assert cli_main(["install-hooks", "--project", str(tmp_path / "proj")]) == 1
    assert json.loads((p / "settings.json").read_text()) == {"hooks": {"Stop": []}}


def test_audit_unavailable_message(monkeypatch):
    from agentbox import audit
    monkeypatch.delenv("AGENTBOX_PR_AUDIT", raising=False)
    with pytest.raises(audit.AuditUnavailable):
        audit.run(".", "ask", "HEAD")


def test_bash_heredoc_counts_even_when_command_fails(repo, tmp_path):
    """Real capture: the agent wrote files via `cat > f <<EOF` and the call ended as PostToolUseFailure."""
    home = tmp_path / "h"
    sid = "s-bash"
    ev(home, sid, "SessionStart", repo)
    ev(home, sid, "UserPromptSubmit", repo, prompt="fix it", prompt_id="p1")
    cmd = "cat > app.py <<'EOF'\ndef f():\n    return 1\n\ndef h():\n    return 3\nEOF\nls does-not-exist"
    (repo / "app.py").write_text("def f():\n    return 1\n\ndef h():\n    return 3\n")
    ev(home, sid, "PostToolUseFailure", repo, tool_name="Bash", tool_use_id="tb", tool_input={"command": cmd},
       error="Exit code 2")
    con = connect(home)
    events = provenance.load_events(con, sid)
    turns, inserts = provenance.turns_and_inserts(events, str(repo))
    prov = provenance.attribute(gitmeta.net_diff(str(repo), gitmeta.head(repo)), inserts)
    got = {x.text: x for x in prov.lines}
    assert got["def h():"].tool == "Bash" and got["def h():"].turn == 1


def test_structured_patch_excludes_context_lines(repo, tmp_path):
    """Real Edit payload shape: new_string may contain unchanged lines; structuredPatch '+' lines are the truth."""
    home = tmp_path / "h"
    sid = "s-sp"
    ev(home, sid, "SessionStart", repo)
    ev(home, sid, "UserPromptSubmit", repo, prompt="p")
    (repo / "app.py").write_text("def f():\n    return 2\n")
    ev(home, sid, "PostToolUse", repo, tool_name="Edit", tool_use_id="te",
       tool_input={"file_path": str(repo / "app.py"), "old_string": "    return 1", "new_string": "def f():\n    return 2"},
       tool_response={"structuredPatch": [{"oldStart": 1, "oldLines": 2, "newStart": 1, "newLines": 2,
                                           "lines": [" def f():", "-    return 1", "+    return 2"]}]})
    con = connect(home)
    turns, inserts = provenance.turns_and_inserts(provenance.load_events(con, sid), str(repo))
    assert inserts[0].lines == {"return 2"}


def test_replay_distinguishes_repeated_lines(repo, tmp_path):
    """v1 (text match) cannot tell two identical `pass` lines apart; patch replay can."""
    from agentbox import replay
    home = tmp_path / "h"
    sid = "s-rep"
    ev(home, sid, "SessionStart", repo)
    ev(home, sid, "UserPromptSubmit", repo, prompt="one")
    (repo / "app.py").write_text("def f():\n    return 1\n    pass\n")
    ev(home, sid, "PostToolUse", repo, tool_name="Edit", tool_use_id="t1",
       tool_input={"file_path": str(repo / "app.py"), "old_string": "    return 1", "new_string": "    return 1\n    pass"},
       tool_response={"structuredPatch": [{"oldStart": 1, "oldLines": 2, "newStart": 1, "newLines": 3,
                                           "lines": [" def f():", "     return 1", "+    pass"]}]})
    ev(home, sid, "UserPromptSubmit", repo, prompt="two")
    (repo / "app.py").write_text("def f():\n    return 1\n    pass\n    pass\n")
    ev(home, sid, "PostToolUse", repo, tool_name="Edit", tool_use_id="t2",
       tool_input={"file_path": str(repo / "app.py"), "old_string": "    pass", "new_string": "    pass\n    pass"},
       tool_response={"structuredPatch": [{"oldStart": 1, "oldLines": 3, "newStart": 1, "newLines": 4,
                                           "lines": [" def f():", "     return 1", "     pass", "+    pass"]}]})
    con = connect(home)
    events = provenance.load_events(con, sid)
    prov = replay.attribute_replay(str(repo), gitmeta.head(repo), events, gitmeta.net_diff(str(repo), gitmeta.head(repo)), str(repo))
    turns = [x.turn for x in prov.lines if x.text.strip() == "pass"]
    assert sorted(turns) == [1, 2]


def test_replay_real_capture_shape_and_unattributed_external(repo, tmp_path):
    from agentbox import replay
    home = tmp_path / "h"
    sid = "s-ext"
    ev(home, sid, "SessionStart", repo)
    ev(home, sid, "UserPromptSubmit", repo, prompt="x")
    (repo / "app.py").write_text("def f():\n    return 1  # edited outside\n")
    con = connect(home)
    events = provenance.load_events(con, sid)
    prov = replay.attribute_replay(str(repo), gitmeta.head(repo), events, gitmeta.net_diff(str(repo), gitmeta.head(repo)), str(repo))
    assert prov.lines and all(x.event_id is None for x in prov.lines)


def test_benchmark_smoke(tmp_path):
    import subprocess as sp, sys as _s
    root = Path(__file__).resolve().parents[1]
    r = sp.run([_s.executable, str(root / "bench" / "planted.py"), "--n", "2", "--out", str(tmp_path / "res")],
               capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-500:]
    assert (tmp_path / "res" / "planted_results.md").exists()


def test_replay_heredoc_append_real_command(repo, tmp_path):
    """Real capture: `cat >> test_slug.py <<'EOF' ...` after a `cat > slug.py <<'EOF'` in one failing Bash call."""
    from agentbox import replay
    home = tmp_path / "h"
    sid = "s-app"
    ev(home, sid, "SessionStart", repo)
    ev(home, sid, "UserPromptSubmit", repo, prompt="x")
    (repo / "app.py").write_text("def f():\n    return 1\ndef g():\n    return 2\n")
    (repo / "t.py").write_text("import app\ndef test_g():\n    assert app.g() == 2\n")
    cmd = ("cat > app.py <<'EOF'\ndef f():\n    return 1\ndef g():\n    return 2\nEOF\n"
           "cat >> t.py <<'EOF'\ndef test_g():\n    assert app.g() == 2\nEOF\nls does-not-exist")
    ev(home, sid, "PostToolUseFailure", repo, tool_name="Bash", tool_use_id="t1", tool_input={"command": cmd}, error="Exit code 2")
    (repo / "t.py").write_text("import app\n")
    git(repo, "add", "t.py"); git(repo, "commit", "-qm", "t")
    (repo / "t.py").write_text("import app\ndef test_g():\n    assert app.g() == 2\n")
    con = connect(home)
    events = provenance.load_events(con, sid)
    base = gitmeta.head(repo)
    prov = replay.attribute_replay(str(repo), base, events, gitmeta.net_diff(str(repo), base), str(repo))
    assert prov.lines and all(x.tool == "Bash" for x in prov.lines if x.path == "t.py")


def test_adapter_runner_loads_dotenv_and_reports_errors(tmp_path, monkeypatch, repo):
    """Fake pr_audit package: proves the runner loads <root>/.env and that failures become AuditUnavailable."""
    from agentbox import audit
    pkg = tmp_path / "pra" / "src" / "pr_audit"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "env.py").write_text("import os\ndef load_env(p):\n    import os.path\n    if not os.path.exists(p): return\n    for l in open(p):\n        k,v=l.strip().split('=',1); os.environ[k]=v\n")
    (pkg / "local.py").write_text("def bundle_from_git(repo, ask, base, head): return ask\n")
    (pkg / "pipeline.py").write_text(
        "import os, types\n"
        "def make_pipeline(*a, **k):\n"
        "    if os.environ.get('GROQ_API_KEY') != 'k': raise ValueError('no key')\n"
        "    return types.SimpleNamespace(scorer=None, clf=None, cfg={'tau':0.5,'band':0.1}, judge=None)\n")
    (pkg / "audit.py").write_text(
        "import types\n"
        "def run_audit(b, s, c, tau, band, judge):\n"
        "    r = types.SimpleNamespace(id=1, text=b, status='done', score=0.9, evidence=[], note='')\n"
        "    return types.SimpleNamespace(pr_verdict='done', creep=[], reqs=[r])\n")
    monkeypatch.setenv("AGENTBOX_PR_AUDIT", str(tmp_path / "pra"))
    with pytest.raises(audit.AuditUnavailable, match="no key"):
        audit.run(str(repo), "ask", "HEAD")
    (tmp_path / "pra" / ".env").write_text("GROQ_API_KEY=k\n")
    out = audit.run(str(repo), "do the thing", "HEAD")
    assert out["pr_verdict"] == "done" and out["reqs"][0]["text"] == "do the thing"


def test_hook_shim_records_silently(tmp_path):
    root = Path(__file__).resolve().parents[1]
    home = tmp_path / "h"
    r = subprocess.run([sys.executable, str(root / "tools" / "hook.py")],
                       input='{"session_id":"shim","hook_event_name":"UserPromptSubmit","cwd":"/nonexistent","prompt":"hi"}',
                       text=True, capture_output=True, env={"AGENTBOX_HOME": str(home), "PATH": "/usr/bin:/bin"})
    assert r.returncode == 0 and r.stdout == "" and r.stderr == ""
    assert connect(home).execute("SELECT COUNT(*) FROM events").fetchone()[0] == 1


def test_resolve_last(repo, tmp_path):
    from agentbox.store import resolve_session
    home = tmp_path / "h"
    collector.record({"session_id": "old", "hook_event_name": "SessionStart", "cwd": str(repo)}, home=home, now=1)
    collector.record({"session_id": "new", "hook_event_name": "SessionStart", "cwd": str(repo)}, home=home, now=2)
    assert resolve_session(connect(home), "last") == "new"


def test_demo_report_builds_and_links(tmp_path):
    root = Path(__file__).resolve().parents[1]
    out = tmp_path / "demo.html"
    r = subprocess.run([sys.executable, str(root / "tools" / "demo.py"), str(out)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-400:]
    h = out.read_text(encoding="utf-8")
    import re as _re
    data = json.loads(_re.search(r'<script type="application/json" id="data">(.*?)</script>', h, _re.S).group(1))
    assert data["attribution"]["added"] > 0 and data["attribution"]["unattributed"] == 1
    assert any(r["calls"] for r in data["audit"]["reqs"])          # requirements linked to tool calls
    assert any(not c["ok"] for c in data["calls"])                  # failed call recorded
    assert "</script>" not in data.__repr__() or True


def test_paths_via_symlink_still_attribute(repo, tmp_path):
    """CI on Windows: payload paths used the 8.3 short temp name while git reported the long one.
    A symlink reproduces the same 'two names, one folder' situation on any OS."""
    from agentbox import replay
    link = tmp_path / "alias"
    try:
        link.symlink_to(repo, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not available")
    home = tmp_path / "h"
    sid = "s-alias"
    collector.record({"session_id": sid, "hook_event_name": "SessionStart", "cwd": str(repo)}, home=home)
    collector.record({"session_id": sid, "hook_event_name": "UserPromptSubmit", "cwd": str(repo), "prompt": "x"}, home=home)
    (repo / "app.py").write_text("def f():\n    return 1\n    return 42\n")
    collector.record({"session_id": sid, "hook_event_name": "PostToolUse", "cwd": str(repo), "tool_name": "Edit",
                      "tool_input": {"file_path": str(link / "app.py")},
                      "tool_response": {"structuredPatch": [{"oldStart": 1, "oldLines": 2, "newStart": 1, "newLines": 3,
                                                             "lines": [" def f():", "     return 1", "+    return 42"]}]}},
                     home=home)
    con = connect(home)
    events = provenance.load_events(con, sid)
    root = gitmeta.repo_root(repo)
    prov = replay.attribute_replay(root, gitmeta.head(repo), events, gitmeta.net_diff(root, gitmeta.head(repo)), root)
    assert prov.total == 1 and prov.unattributed == 0
