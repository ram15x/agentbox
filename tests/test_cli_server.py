import json
import sys
from pathlib import Path

import pytest
from helpers import _session_with_stop, ev, git  # noqa: F401

from agentbox.cli import main as cli_main
from agentbox.store import connect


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


def test_doctor_runs_the_installed_hook(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AGENTBOX_HOME", str(tmp_path / "h"))
    proj = tmp_path / "p"
    proj.mkdir()
    shim = Path(__file__).resolve().parents[1] / "tools" / "hook.py"
    assert cli_main(["install-hooks", "--project", str(proj), "--command", f'"{sys.executable}" "{shim}"']) == 0
    assert cli_main(["doctor", "--project", str(proj)]) == 0
    out = capsys.readouterr().out
    assert "hook runs and records" in out and "per tool call" in out and "[FAIL]" not in out


def test_server_routes_and_guards(repo, tmp_path, monkeypatch):
    import threading
    import urllib.error
    import urllib.request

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
        assert get("/", host="evil.example:80")[0] == 403  # DNS-rebinding guard
        assert get("/", method="POST")[0] == 405
    finally:
        srv.shutdown()
        srv.server_close()


def test_http_hooks_record_and_are_guarded(repo, tmp_path, monkeypatch, capsys):
    import threading
    import urllib.error
    import urllib.request

    from agentbox import server

    home = tmp_path / "h"
    monkeypatch.setenv("AGENTBOX_HOME", str(home))
    srv = server.make_server("127.0.0.1", 0)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{port}/hook/claude"

    def post(payload, headers=None, path=None):
        req = urllib.request.Request(
            path or url,
            data=json.dumps(payload).encode(),
            method="POST",
            headers={"Content-Type": "application/json", **(headers or {})},
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, b""

    try:
        base = {"session_id": "http1", "cwd": str(repo)}
        assert post({**base, "hook_event_name": "SessionStart"}, {"X-AgentBox": "1"}) == (204, b"")
        (repo / "app.py").write_text("def f():\n    return 1\n    # via http\n")
        assert (
            post(
                {**base, "hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": "x"}},
                {"X-AgentBox": "1"},
            )[0]
            == 204
        )
        assert post({**base, "hook_event_name": "Stop"}, {"X-AgentBox": "1"})[0] == 204
        assert post({**base, "hook_event_name": "Stop"})[0] == 403  # no header: refused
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


def test_export_and_purge(repo, tmp_path, monkeypatch):
    home = tmp_path / "h"
    monkeypatch.setenv("AGENTBOX_HOME", str(home))
    _session_with_stop(home, repo)
    out = tmp_path / "site"
    assert cli_main(["export", "--out", str(out)]) == 0
    assert (out / "index.html").exists() and (out / "s" / "snap.html").exists()
    assert "s/{id}.html" in (out / "index.html").read_text(encoding="utf-8")
    assert cli_main(["purge", "snap"]) == 1  # refuses without --yes
    assert cli_main(["purge", "snap", "--yes"]) == 0
    con = connect(home)
    assert sum(con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("events", "sessions", "snapshots")) == 0


def test_audit_unavailable_message(monkeypatch):
    from agentbox import audit

    monkeypatch.delenv("AGENTBOX_PR_AUDIT", raising=False)
    with pytest.raises(audit.AuditUnavailable):
        audit.run(".", "ask", "HEAD")


def test_adapter_runner_loads_dotenv_and_reports_errors(tmp_path, monkeypatch, repo):
    """Fake pr_audit package: proves the runner loads <root>/.env and that failures become AuditUnavailable."""
    from agentbox import audit

    pkg = tmp_path / "pra" / "src" / "pr_audit"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "env.py").write_text(
        "import os\ndef load_env(p):\n    import os.path\n    if not os.path.exists(p): return\n    for l in open(p):\n        k,v=l.strip().split('=',1); os.environ[k]=v\n"
    )
    (pkg / "local.py").write_text("def bundle_from_git(repo, ask, base, head): return ask\n")
    (pkg / "pipeline.py").write_text(
        "import os, types\n"
        "def make_pipeline(*a, **k):\n"
        "    if os.environ.get('GROQ_API_KEY') != 'k': raise ValueError('no key')\n"
        "    return types.SimpleNamespace(scorer=None, clf=None, cfg={'tau':0.5,'band':0.1}, judge=None)\n"
    )
    (pkg / "audit.py").write_text(
        "import types\n"
        "def run_audit(b, s, c, tau, band, judge):\n"
        "    r = types.SimpleNamespace(id=1, text=b, status='done', score=0.9, evidence=[], note='')\n"
        "    return types.SimpleNamespace(pr_verdict='done', creep=[], reqs=[r])\n"
    )
    monkeypatch.setenv("AGENTBOX_PR_AUDIT", str(tmp_path / "pra"))
    with pytest.raises(audit.AuditUnavailable, match="no key"):
        audit.run(str(repo), "ask", "HEAD")
    (tmp_path / "pra" / ".env").write_text("GROQ_API_KEY=k\n")
    out = audit.run(str(repo), "do the thing", "HEAD")
    assert out["pr_verdict"] == "done" and out["reqs"][0]["text"] == "do the thing"
