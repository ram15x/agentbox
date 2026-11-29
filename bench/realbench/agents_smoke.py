"""Smoke test with real agents: does AgentBox record each coding agent installed on this machine?

    python bench/realbench/agents_smoke.py [--out DIR]

For each agent CLI found on PATH (claude, codex, gemini, cursor-agent) it makes a fresh practice repo,
installs AgentBox's hooks for that agent, runs one non-interactive prompt that edits a file with the
agent's edit tool and appends a line with a shell command, and reports what AgentBox recorded and
attributed. Claude Code is also run once with HTTP hooks into an in-process `agentbox serve`.

Uses each agent's own login and usage. Agents that are not installed or not logged in are reported
and skipped. Everything happens under --out (default: ../agentbox-agents-smoke).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(HERE))
from run import TEMPLATE  # noqa: E402

PROMPT = (
    "Add a method count() to the Inventory class in inventory.py that returns the total quantity of all items, "
    "using your file editing tool. Then, using a shell command, append the line '# reviewed' to the end of report.py. "
    "Do not ask questions; just do it."
)
AGENTS = [
    ("claude", "claude", lambda exe: [exe, "-p", PROMPT, "--allowedTools", "Bash,Read,Edit,Write,Glob,Grep"]),
    ("codex", "codex", lambda exe: [exe, "exec", "--full-auto", "--dangerously-bypass-hook-trust", PROMPT]),
    ("gemini", "gemini", lambda exe: [exe, "--yolo", "-p", PROMPT]),
    ("cursor", "cursor-agent", lambda exe: [exe, "-p", "--force", PROMPT]),
]


def find(name):
    exe = shutil.which(name)
    if exe:
        return exe
    for p in (Path.home() / ".local" / "bin" / f"{name}.exe", Path.home() / ".local" / "bin" / name):
        if p.exists():
            return str(p)
    return None


def make_repo(repo: Path):
    repo.mkdir(parents=True)
    for n, t in TEMPLATE.items():
        (repo / n).write_text(t, encoding="utf-8")


def commit_base(repo: Path):
    """After the hooks are installed, so the settings file is part of the base, not a change."""
    g = lambda *a: subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=s", "-c", "user.email=s@l", *a], check=True, capture_output=True
    )
    g("init", "-q")
    g("add", "-A")
    g("commit", "-qm", "base")


def cli(*args, env=None):
    return subprocess.run(
        [sys.executable, "-m", "agentbox", *args],
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src"), **(env or {})},
    )


def summarize(store: Path, repo: Path):
    from agentbox import views
    from agentbox.store import connect

    con = connect(store)
    rows = [
        r
        for r in con.execute("SELECT session_id, agent, repo_root, cwd FROM sessions")
        if Path(r["repo_root"] or r["cwd"] or "/x").resolve() == repo.resolve()
    ]
    if not rows:
        return {"recorded": False}
    out = {"recorded": True, "sessions": len(rows), "agent_tag": rows[0]["agent"]}
    v = views.load_session(con, rows[-1]["session_id"])
    ev = v["events"]
    out.update(
        {
            "events": len(ev),
            "prompts": len(v["turns"]),
            "tool_calls": sum(1 for e in ev if e["event"].startswith("PostToolUse")),
            "tools": sorted({e["tool_name"] for e in ev if e["tool_name"]}),
            "native_events": sorted({e["p"].get("native_event") or e["event"] for e in ev}),
            "lines_added": v["prov"].total,
            "unattributed": v["prov"].unattributed,
            "by_tool": {},
        }
    )
    for x in v["prov"].lines:
        k = x.tool or "unattributed"
        out["by_tool"][k] = out["by_tool"].get(k, 0) + 1
    return out


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT.parent / "agentbox-agents-smoke"))
    ap.add_argument("--timeout", type=int, default=420)
    a = ap.parse_args()
    out = Path(a.out).resolve()
    if out.exists():
        out = out.with_name(out.name + "-" + time.strftime("%H%M%S"))
    store = out / "store"
    store.mkdir(parents=True)
    os.environ["AGENTBOX_HOME"] = str(store)
    results = {}
    runs = [(n, b, f, False) for n, b, f in AGENTS] + [("claude", "claude", AGENTS[0][2], True)]
    for name, binary, cmdf, http in runs:
        label = name + (" (HTTP hooks)" if http else "")
        exe = find(binary)
        print(f"{label:22}", end=" ", flush=True)
        if not exe:
            print("not installed, skipped")
            results[label] = {"skipped": f"{binary} not found on PATH"}
            continue
        repo = out / "repos" / (name + ("-http" if http else ""))
        make_repo(repo)
        srv = None
        if http:
            from agentbox import server

            port = free_port()
            srv = server.make_server("127.0.0.1", port)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            r = cli("install-hooks", "--project", str(repo), "--http", "--port", str(port))
        else:
            r = cli(
                "install-hooks",
                "--agent",
                name,
                "--project",
                str(repo),
                "--command",
                f'"{sys.executable}" "{(ROOT / "tools" / "hook.py").as_posix()}"'
                + ("" if name == "claude" else f" --agent {name}"),
            )
        if r.returncode:
            print("install failed:", r.stderr[-300:])
            results[label] = {"error": "install-hooks failed", "stderr": r.stderr[-500:]}
            continue
        commit_base(repo)
        t = time.time()
        try:
            p = subprocess.run(
                cmdf(exe),
                cwd=str(repo),
                capture_output=True,
                text=True,
                timeout=a.timeout,
                encoding="utf-8",
                errors="replace",
                env={**os.environ, "AGENTBOX_HOME": str(store)},
            )
            code, tail, err = p.returncode, p.stdout[-600:], p.stderr[-600:]
        except subprocess.TimeoutExpired:
            code, tail, err = "timeout", "", ""
        res = {"exit": code, "seconds": round(time.time() - t, 1), "agent_output_tail": tail, "agent_stderr_tail": err}
        if http:
            body = json.dumps({"session_id": "ping", "hook_event_name": "PostToolUse", "cwd": str(repo)}).encode()
            ts = []
            for _ in range(10):
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/hook/claude",
                    data=body,
                    method="POST",
                    headers={"Content-Type": "application/json", "X-AgentBox": "1", "X-AgentBox-Dry": "1"},
                )
                t0 = time.perf_counter()
                urllib.request.urlopen(req, timeout=5).read()
                ts.append((time.perf_counter() - t0) * 1000)
            res["http_hook_ms_median"] = round(sorted(ts)[5], 1)
            srv.shutdown()
            srv.server_close()
        res.update(summarize(store, repo))
        results[label] = res
        if not res.get("recorded"):
            print(f"agent exit {code}, NOTHING RECORDED (hooks did not fire)")
        else:
            att = res["lines_added"] - res["unattributed"]
            print(
                f"agent exit {code}, {res['events']} events, {res['tool_calls']} tool calls, "
                f"{att}/{res['lines_added']} lines attributed  tools={res['tools']}"
                + (f"  http={res['http_hook_ms_median']} ms" if http else "")
            )
    (out / "agents_smoke.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"\nDetails: {out / 'agents_smoke.json'}")


if __name__ == "__main__":
    main()
