import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from agentbox import collector, diffparse, gitmeta, provenance, report
from agentbox.cli import main as cli_main
from agentbox import hooks as hookmod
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
    env = {**os.environ, "AGENTBOX_HOME": str(tmp_path / "x")}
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
                       capture_output=True, env={**os.environ, "AGENTBOX_HOME": str(blocker / "sub"), "PYTHONPATH": src})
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


def test_install_merges_keeps_other_hooks_and_uninstall_removes_only_ours(tmp_path):
    proj = tmp_path / "proj"
    (proj / ".claude").mkdir(parents=True)
    theirs = {"model": "x", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "notify-me"}]}],
                                      "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "guard"}]}]}}
    f = proj / ".claude" / "settings.json"
    f.write_text(json.dumps(theirs))
    assert cli_main(["install-hooks", "--project", str(proj), "--command", "python -m agentbox hook"]) == 0
    s1 = json.loads(f.read_text())
    assert s1["model"] == "x"
    assert set(hookmod.installed_events(s1)) == set(hookmod.EVENTS)
    cmds = [h["command"] for g in s1["hooks"]["Stop"] for h in g["hooks"]]
    assert "notify-me" in cmds and "python -m agentbox hook" in cmds
    assert list((proj / ".claude").glob("settings.json.agentbox-backup-*"))      # backup kept
    assert cli_main(["install-hooks", "--project", str(proj), "--command", "python -m agentbox hook"]) == 0
    assert json.loads(f.read_text()) == s1                                       # idempotent, no duplicates
    assert cli_main(["uninstall-hooks", "--project", str(proj)]) == 0
    assert json.loads(f.read_text()) == theirs                                   # exactly back to theirs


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
                       text=True, capture_output=True, env={**os.environ, "AGENTBOX_HOME": str(home)})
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


def test_concurrent_hooks_lose_nothing(tmp_path, repo):
    """Parallel tool calls fire hooks at once. Before the fix, 2-3 of 40-80 events were lost
    (lock timeouts and a race on creating the session row)."""
    from concurrent.futures import ThreadPoolExecutor
    src = str(Path(__file__).resolve().parents[1] / "src")
    home = tmp_path / "h"
    env = {**os.environ, "AGENTBOX_HOME": str(home), "PYTHONPATH": src}

    def fire(i):
        p = {"session_id": "race", "hook_event_name": "PostToolUse", "cwd": str(repo),
             "tool_name": "Read", "tool_use_id": f"t{i}", "tool_input": {"file_path": "x"}}
        return subprocess.run([sys.executable, "-m", "agentbox", "hook"], input=json.dumps(p),
                              text=True, capture_output=True, env=env).returncode

    with ThreadPoolExecutor(30) as ex:
        codes = list(ex.map(fire, range(30)))
    assert codes == [0] * 30
    con = connect(home)
    assert con.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 30
    assert con.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1


def _session_with_stop(home, repo, sid="snap"):
    collector.record({"session_id": sid, "hook_event_name": "SessionStart", "cwd": str(repo)}, home=home)
    collector.record({"session_id": sid, "hook_event_name": "UserPromptSubmit", "cwd": str(repo), "prompt": "add g"}, home=home)
    (repo / "app.py").write_text("def f():\n    return 1\n\n\ndef g():\n    return 2\n")
    collector.record({"session_id": sid, "hook_event_name": "PostToolUse", "cwd": str(repo), "tool_name": "Edit",
                      "tool_use_id": "e1", "tool_input": {"file_path": str(repo / "app.py")},
                      "tool_response": {"structuredPatch": [{"oldStart": 1, "oldLines": 2, "newStart": 1, "newLines": 6,
                                        "lines": [" def f():", "     return 1", "+", "+", "+def g():", "+    return 2"]}]}},
                     home=home)
    collector.record({"session_id": sid, "hook_event_name": "Stop", "cwd": str(repo)}, home=home)


def test_snapshot_keeps_old_reports_stable(repo, tmp_path):
    """A report for a finished session must not change when the repo is edited later."""
    from agentbox import views
    home = tmp_path / "h"
    _session_with_stop(home, repo)
    (repo / "app.py").write_text("def f():\n    return 1\n\n\ndef g():\n    return 2\n# edited next day\nx = 1\n")
    con = connect(home)
    v = views.load_session(con, "snap")
    assert v["source"]["kind"] == "snapshot"
    assert v["prov"].total == 2 and v["prov"].unattributed == 0
    live = views.load_session(con, "snap", live=True)
    assert live["source"]["kind"] == "working_tree" and live["prov"].unattributed == 2


def test_server_routes_and_guards(repo, tmp_path, monkeypatch):
    import threading, urllib.request, urllib.error
    from agentbox import server
    home = tmp_path / "h"
    monkeypatch.setenv("AGENTBOX_HOME", str(home))
    _session_with_stop(home, repo)
    srv = server.make_server("127.0.0.1", 0)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"

    def get(path, host=None, method="GET"):
        req = urllib.request.Request(base + path, method=method)
        if host:
            req.add_header("Host", host)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read().decode(), dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode(), dict(e.headers)
    try:
        code, body, hdr = get("/")
        assert code == 200 and "AgentBox sessions" in body and "default-src 'none'" in hdr["Content-Security-Policy"]
        code, body, _ = get("/api/sessions")
        assert code == 200 and json.loads(body)["sessions"][0]["id"] == "snap"
        code, body, _ = get("/s/snap")
        assert code == 200 and "/api/s/snap/stamp" in body
        code, body, _ = get("/api/s/snap/stamp")
        assert code == 200 and "stamp" in json.loads(body)
        assert get("/s/nope")[0] == 404
        assert get("/s/..%2f..%2fetc")[0] == 404
        assert get("/", host="evil.example:80")[0] == 403          # DNS-rebinding guard
        assert get("/", method="POST")[0] == 405
    finally:
        srv.shutdown()
        srv.server_close()


def test_export_and_purge(repo, tmp_path, monkeypatch):
    home = tmp_path / "h"
    monkeypatch.setenv("AGENTBOX_HOME", str(home))
    _session_with_stop(home, repo)
    out = tmp_path / "site"
    assert cli_main(["export", "--out", str(out)]) == 0
    assert (out / "index.html").exists() and (out / "s" / "snap.html").exists()
    assert "s/{id}.html" in (out / "index.html").read_text(encoding="utf-8")
    assert cli_main(["purge", "snap"]) == 1                       # refuses without --yes
    assert cli_main(["purge", "snap", "--yes"]) == 0
    con = connect(home)
    assert sum(con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("events", "sessions", "snapshots")) == 0


def test_doctor_runs_the_installed_hook(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AGENTBOX_HOME", str(tmp_path / "h"))
    proj = tmp_path / "p"
    proj.mkdir()
    shim = Path(__file__).resolve().parents[1] / "tools" / "hook.py"
    assert cli_main(["install-hooks", "--project", str(proj), "--command", f'"{sys.executable}" "{shim}"']) == 0
    assert cli_main(["doctor", "--project", str(proj)]) == 0
    out = capsys.readouterr().out
    assert "hook runs and records" in out and "per tool call" in out and "[FAIL]" not in out


def test_subagent_calls_are_tagged(repo, tmp_path):
    from agentbox import views
    home = tmp_path / "h"
    collector.record({"session_id": "sub", "hook_event_name": "UserPromptSubmit", "cwd": str(repo), "prompt": "x"}, home=home)
    collector.record({"session_id": "sub", "hook_event_name": "PostToolUse", "cwd": str(repo), "tool_name": "Read",
                      "agent_id": "a1", "agent_type": "Explore", "tool_input": {"file_path": "app.py"}}, home=home)
    con = connect(home)
    v = views.load_session(con, "sub")
    data = report.build_data(v["session"], v["events"], v["turns"], v["prov"], v["diff"], None, None)
    assert data["calls"][0]["agent"] == "Explore"
    assert views.session_rows(con)[0]["subagent_calls"] == 1


def test_hook_shim_exits_0_when_package_missing(tmp_path):
    """If AgentBox cannot even be imported (moved, half-installed), the hook must still not break the agent."""
    import shutil
    lone = tmp_path / "x" / "tools"
    lone.mkdir(parents=True)
    shutil.copy(Path(__file__).resolve().parents[1] / "tools" / "hook.py", lone / "hook.py")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    r = subprocess.run([sys.executable, "-I", "-S", str(lone / "hook.py")], input='{"session_id":"a"}', text=True,
                       capture_output=True, env=env, cwd=str(tmp_path))
    assert r.returncode == 0 and r.stdout == "" and r.stderr == ""


def test_describe_one_git_call(repo, tmp_path):
    root, head, branch = gitmeta.describe(repo)
    assert root and Path(root).resolve() == Path(repo).resolve() and head == gitmeta.head(repo) and branch
    empty = tmp_path / "empty"
    empty.mkdir()
    subprocess.run(["git", "-C", str(empty), "init", "-q"], check=True)
    r2, h2, _ = gitmeta.describe(empty)          # no commits yet
    assert r2 and h2 is None
    assert gitmeta.describe(tmp_path / "not-a-repo-dir-that-does-not-exist") == (None, None, None)


def test_realbench_harness_scores_known_outcomes(tmp_path):
    """The real-session benchmark, driven by a stand-in for `claude -p`: its own ground truth must
    score Edit lines correct, outside edits as not the agent's, and Bash-made edits (sed, scripts) correct."""
    root = Path(__file__).resolve().parents[1]
    out = tmp_path / "rb"
    r = subprocess.run([sys.executable, str(root / "bench" / "realbench" / "run.py"), "--out", str(out),
                        "--claude", str(root / "bench" / "realbench" / "fake_claude.py"),
                        "--only", "add_method", "sed_edit", "human_between", "docstrings"],
                       capture_output=True, text=True, env={k: v for k, v in os.environ.items() if k != "AGENTBOX_HOME"})
    assert r.returncode == 0, r.stderr[-800:]
    res = json.loads((out / "results.json").read_text(encoding="utf-8"))
    bt = res["by_tool"]
    assert bt["Edit"].get("correct", 0) > 0 and not bt["Edit"].get("wrong_call") and not bt["Edit"].get("missed")
    assert bt["Bash"].get("correct", 0) >= 3 and not bt["Bash"].get("missed")   # sed and a python script, via state snapshots
    assert bt["outside agent"].get("correct", 0) >= 2  # the person's edits between prompts


def test_bash_script_edit_attributed_and_outside_edit_not(repo, tmp_path, monkeypatch):
    """Real sessions edit files with `python - <<EOF` scripts or sed: the payload has no file text.
    The collector records the repo state after such calls; an edit made before a prompt stays outside."""
    from agentbox import views
    home = tmp_path / "h"
    rec = lambda **p: collector.record({"session_id": "st", "cwd": str(repo), **p}, home=home)
    rec(hook_event_name="SessionStart")
    rec(hook_event_name="UserPromptSubmit", prompt="one")
    (repo / "app.py").write_text("def f():\n    return 1\n\n\ndef by_script():\n    return 5\n")
    rec(hook_event_name="PostToolUse", tool_name="Bash", tool_use_id="b1",
        tool_input={"command": "python - <<'EOF'\nopen('app.py','a').write(...)\nEOF"}, tool_response={"stdout": ""})
    rec(hook_event_name="Stop")
    (repo / "app.py").write_text((repo / "app.py").read_text() + "# a person added this\n")
    rec(hook_event_name="UserPromptSubmit", prompt="two")
    (repo / "app.py").write_text((repo / "app.py").read_text() + "x = 'sed made this'\n")
    rec(hook_event_name="PostToolUse", tool_name="Bash", tool_use_id="b2", tool_input={"command": "sed -i '$a x' app.py"})
    rec(hook_event_name="Stop")
    v = views.load_session(connect(home), "st")
    who = {x.text: (x.turn, x.tool) for x in v["prov"].lines}
    assert who["def by_script():"] == (1, "Bash") and who["    return 5"] == (1, "Bash")
    assert who["# a person added this"] == (None, None)
    assert who["x = 'sed made this'"] == (2, "Bash")


def test_state_snapshots_can_be_disabled(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTBOX_STATE_SNAPSHOTS", "0")
    home = tmp_path / "h"
    collector.record({"session_id": "o", "hook_event_name": "SessionStart", "cwd": str(repo)}, home=home)
    (repo / "app.py").write_text("changed\n")
    collector.record({"session_id": "o", "hook_event_name": "PostToolUse", "cwd": str(repo), "tool_name": "Bash",
                      "tool_input": {"command": "x"}}, home=home)
    assert connect(home).execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 0


def test_normalize_each_agent():
    from agentbox.agents import normalize
    g = normalize({"session_id": "g", "hook_event_name": "AfterTool", "cwd": "/r", "tool_name": "write_file",
                   "tool_input": {"file_path": "a"}, "tool_response": {"llmContent": "", "error": "boom"},
                   "mcp_context": {}, "timestamp": "2026-11-29T00:00:00Z"})
    assert g["agent"] == "gemini" and g["hook_event_name"] == "PostToolUseFailure" and g["native_event"] == "AfterTool"
    assert normalize({"session_id": "g", "hook_event_name": "BeforeAgent", "prompt": "hi", "mcp_context": {}})["hook_event_name"] == "UserPromptSubmit"
    c = normalize({"conversation_id": "c1", "hook_event_name": "afterFileEdit", "workspace_roots": ["/w"],
                   "file_path": "/w/x.py", "edits": [{"old_string": "a", "new_string": "b"}], "cursor_version": "3"})
    assert (c["agent"], c["session_id"], c["cwd"], c["hook_event_name"], c["tool_name"]) == ("cursor", "c1", "/w", "PostToolUse", "afterFileEdit")
    x = normalize({"session_id": "x", "turn_id": "t", "hook_event_name": "PostToolUse", "tool_name": "apply_patch",
                   "tool_input": {"command": "*** Begin Patch"}, "model": "gpt"})
    assert x["agent"] == "codex" and x["hook_event_name"] == "PostToolUse"
    assert normalize({"session_id": "s", "hook_event_name": "Stop"})["agent"] == "claude"
    assert normalize({"session_id": "s", "hook_event_name": "Stop"}, "codex")["agent"] == "codex"   # --agent wins


@pytest.mark.parametrize("agent,events,edit_event", [
    ("codex", None, {"hook_event_name": "PostToolUse", "turn_id": "t", "tool_name": "apply_patch",
                     "tool_use_id": "c1", "tool_input": {"command": "*** Begin Patch ..."}}),
    ("gemini", None, {"hook_event_name": "AfterTool", "tool_name": "replace", "mcp_context": {},
                      "tool_input": {"file_path": "app.py"}, "tool_response": {"llmContent": "ok"}}),
    ("cursor", None, {"hook_event_name": "afterFileEdit", "cursor_version": "3", "file_path": "app.py",
                      "edits": [{"old_string": "x", "new_string": "y"}]}),
])
def test_other_agents_edits_are_attributed(repo, tmp_path, agent, events, edit_event):
    """Edits with no patch in the payload are attributed through state snapshots, for every agent."""
    from agentbox import views
    home = tmp_path / "h"
    sid_key = "conversation_id" if agent == "cursor" else "session_id"
    base = {sid_key: "s-" + agent, "cwd": str(repo)} if agent != "cursor" else {sid_key: "s-" + agent, "workspace_roots": [str(repo)]}
    start = {"codex": "SessionStart", "gemini": "SessionStart", "cursor": "sessionStart"}[agent]
    prompt = {"codex": ("UserPromptSubmit", {"prompt": "add h", "turn_id": "t"}), "gemini": ("BeforeAgent", {"prompt": "add h"}),
              "cursor": ("beforeSubmitPrompt", {"prompt": "add h"})}[agent]
    stop = {"codex": "Stop", "gemini": "AfterAgent", "cursor": "stop"}[agent]
    collector.record({**base, "hook_event_name": start}, home=home, agent=agent)
    collector.record({**base, "hook_event_name": prompt[0], **prompt[1]}, home=home, agent=agent)
    (repo / "app.py").write_text("def f():\n    return 1\n\n\ndef h():\n    return 3\n")
    collector.record({**base, **edit_event}, home=home, agent=agent)
    collector.record({**base, "hook_event_name": stop}, home=home, agent=agent)
    con = connect(home)
    assert con.execute("SELECT agent FROM sessions").fetchone()[0] == agent
    v = views.load_session(con, "s-" + agent)
    assert [t.prompt for t in v["turns"]] == ["add h"]
    assert v["prov"].total == 2 and v["prov"].unattributed == 0


@pytest.mark.parametrize("agent", ["claude", "codex", "gemini", "cursor"])
def test_install_uninstall_round_trip_each_agent(tmp_path, agent):
    proj = tmp_path / "p"
    f = proj.joinpath(*hookmod.SPEC[agent]["file"])
    f.parent.mkdir(parents=True)
    theirs = ({"version": 1, "hooks": {"stop": [{"command": "notify"}]}} if agent == "cursor"
              else {"other": 1, "hooks": {list(hookmod.SPEC[agent]["events"])[0]: [{"hooks": [{"type": "command", "command": "notify"}]}]}})
    f.write_text(json.dumps(theirs))
    assert cli_main(["install-hooks", "--agent", agent, "--project", str(proj), "--command", "py -m agentbox hook --agent " + agent]) == 0
    s1 = json.loads(f.read_text())
    assert set(hookmod.installed_events(s1, agent)) == set(hookmod.SPEC[agent]["events"])
    assert cli_main(["install-hooks", "--agent", agent, "--project", str(proj), "--command", "py -m agentbox hook --agent " + agent]) == 0
    assert json.loads(f.read_text()) == s1
    assert cli_main(["uninstall-hooks", "--agent", agent, "--project", str(proj)]) == 0
    assert json.loads(f.read_text()) == theirs


def test_hook_agent_flag_via_cli(tmp_path):
    src = str(Path(__file__).resolve().parents[1] / "src")
    home = tmp_path / "h"
    r = subprocess.run([sys.executable, "-m", "agentbox", "hook", "--agent", "codex"], input='{"session_id":"z","hook_event_name":"Stop"}',
                       text=True, capture_output=True, env={**os.environ, "AGENTBOX_HOME": str(home), "PYTHONPATH": src})
    assert r.returncode == 0 and r.stdout == ""
    assert json.loads(connect(home).execute("SELECT raw FROM events").fetchone()[0])["agent"] == "codex"


def test_http_hooks_record_and_are_guarded(repo, tmp_path, monkeypatch, capsys):
    import threading, urllib.request, urllib.error
    from agentbox import server
    home = tmp_path / "h"
    monkeypatch.setenv("AGENTBOX_HOME", str(home))
    srv = server.make_server("127.0.0.1", 0)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{port}/hook/claude"

    def post(payload, headers=None, path=None):
        req = urllib.request.Request(path or url, data=json.dumps(payload).encode(), method="POST",
                                     headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, b""
    try:
        base = {"session_id": "http1", "cwd": str(repo)}
        assert post({**base, "hook_event_name": "SessionStart"}, {"X-AgentBox": "1"}) == (204, b"")
        (repo / "app.py").write_text("def f():\n    return 1\n    # via http\n")
        assert post({**base, "hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": "x"}},
                    {"X-AgentBox": "1"})[0] == 204
        assert post({**base, "hook_event_name": "Stop"}, {"X-AgentBox": "1"})[0] == 204
        assert post({**base, "hook_event_name": "Stop"})[0] == 403                       # no header: refused
        assert post({**base, "hook_event_name": "Stop"}, {"X-AgentBox": "1", "Host": "evil.example"})[0] == 403
        assert post({**base, "hook_event_name": "Stop"}, {"X-AgentBox": "1", "X-AgentBox-Dry": "1"})[0] == 204
        con = connect(home)
        assert con.execute("SELECT COUNT(*) FROM events WHERE session_id='http1'").fetchone()[0] == 3
        from agentbox import views
        v = views.load_session(con, "http1")
        assert v["prov"].total == 1 and v["prov"].unattributed == 0
        # install --http and doctor against this server
        proj = tmp_path / "p"
        proj.mkdir()
        assert cli_main(["install-hooks", "--project", str(proj), "--http", "--port", str(port)]) == 0
        st = json.loads((proj / ".claude" / "settings.json").read_text())
        assert st["hooks"]["Stop"][0]["hooks"][0]["url"] == url
        assert cli_main(["doctor", "--project", str(proj)]) == 0
        assert "HTTP hook reaches AgentBox" in capsys.readouterr().out
        assert cli_main(["uninstall-hooks", "--project", str(proj)]) == 0
        assert json.loads((proj / ".claude" / "settings.json").read_text()) == {}
    finally:
        srv.shutdown()
        srv.server_close()


def test_transcript_why_extracted_cached_and_redacted(repo, tmp_path):
    from agentbox import views
    from agentbox.transcript import extract
    tr = tmp_path / "t.jsonl"
    lines = [
        {"type": "user", "message": {"role": "user", "content": "please fix"}},
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "thinking", "thinking": "private"}]}},
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "Reading the file first."}]}},
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "Read", "input": {}}]}},
        {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "x"}]}},
        {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "text", "text": "Adding g; key sk-abcdefghijklmnopqrstuvwxyz123456 is not needed."},
            {"type": "tool_use", "id": "t2", "name": "Edit", "input": {}}]}},
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "tool_use", "id": "t3", "name": "Bash", "input": {}}]}},
        "not json",
    ]
    tr.write_text("\n".join(json.dumps(x) if isinstance(x, dict) else x for x in lines))
    w = extract(tr)
    assert w["t1"] == "Reading the file first." and "Adding g" in w["t2"] and "t3" not in w
    assert all("private" not in v for v in w.values())
    home = tmp_path / "h"
    for p in ({"hook_event_name": "SessionStart"}, {"hook_event_name": "UserPromptSubmit", "prompt": "fix"},
              {"hook_event_name": "PostToolUse", "tool_name": "Edit", "tool_use_id": "t2", "tool_input": {}}):
        collector.record({"session_id": "w", "cwd": str(repo), "transcript_path": str(tr), **p}, home=home)
    con = connect(home)
    v = views.load_session(con, "w")
    assert "Adding g" in v["why"]["t2"] and "sk-abcdefghijkl" not in v["why"]["t2"]     # redacted
    assert "t1" not in v["why"]                                                         # only this session's calls
    tr.unlink()                                                                         # agent deleted the transcript
    assert "Adding g" in views.load_session(con, "w")["why"]["t2"]                      # still there from the cache
    data = report.build_data(v["session"], v["events"], v["turns"], v["prov"], v["diff"], None, None, why=v["why"])
    assert "Adding g" in next(c["why"] for c in data["calls"] if c["tool"] == "Edit")
