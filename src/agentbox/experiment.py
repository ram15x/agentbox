"""Experiment mode: run the same task many times per variant and compare the outcomes with statistics.

A variant is an agent plus its options (a different model, flags, or prompt wording). Each run gets a
fresh clone of the repo, is recorded by AgentBox like any session, and is then judged by a check
command (for example the test suite). Results: pass rate with Wilson intervals, Fisher's exact test
for pass/fail between two variants, a permutation test for counts and durations, and links to every
run's session report.

Spec (JSON):
{
  "name": "prompt wording A/B",
  "repo": "path/to/a/git/repo",            # cloned per run; default ref HEAD
  "ref": "HEAD",
  "task": "Add input validation to ...",    # or a list of prompts, run in order (--continue style)
  "check": "python -m pytest -q",          # exit 0 = pass; runs in the run's folder after the agent
  "runs": 5,
  "timeout": 600,
  "variants": [
    {"name": "A", "agent": "claude", "args": ["--model", "sonnet"]},
    {"name": "B", "agent": "claude", "args": ["--model", "sonnet"], "prompt_prefix": "Write tests first. "}
  ]
}
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import hooks, report, stats, views
from .store import connect

CLAUDE_TOOLS = "Bash,Read,Edit,Write,MultiEdit,Glob,Grep"


def agent_command(agent: str, exe: str, prompt: str, args: list[str], first: bool) -> list[str]:
    base = [sys.executable, exe] if exe.endswith(".py") else [exe]
    if agent == "claude":
        return base + ([] if first else ["--continue"]) + ["-p", prompt, "--allowedTools", CLAUDE_TOOLS] + args
    if agent == "codex":
        return base + ["exec", "--full-auto", "--dangerously-bypass-hook-trust"] + args + [prompt]
    if agent == "gemini":
        return base + ["--yolo"] + args + ["-p", prompt]
    if agent == "cursor":
        return base + ["-p", "--force"] + args + [prompt]
    raise ValueError(f"unknown agent {agent!r}")


EXECUTABLES = {"claude": "claude", "codex": "codex", "gemini": "gemini", "cursor": "cursor-agent"}


def find_exe(agent: str, override: str | None = None) -> str:
    if override:
        return str(Path(override).resolve()) if override.endswith(".py") else override
    name = EXECUTABLES[agent]
    exe = shutil.which(name)
    if exe:
        return exe
    for p in (Path.home() / ".local" / "bin" / f"{name}.exe", Path.home() / ".local" / "bin" / name):
        if p.exists():
            return str(p)
    raise SystemExit(f"{name} was not found on PATH (needed for agent {agent!r})")


def _git(cwd: Path, *a: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(cwd), "-c", "user.name=agentbox", "-c", "user.email=agentbox@local", *a],
        capture_output=True,
        text=True,
    )


def prepare_run(repo: Path, ref: str, dest: Path, agent: str, hook_cmd: str) -> None:
    r = subprocess.run(["git", "clone", "-q", "--no-hardlinks", str(repo), str(dest)], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"git clone failed: {r.stderr.strip()[:300]}")
    _git(dest, "checkout", "-q", ref)
    path = hooks.settings_path(str(dest), False, agent)
    cur = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(hooks.merged(cur, hook_cmd, agent), indent=2), encoding="utf-8")
    # the hook settings are part of the run's starting point, not a change the agent made
    _git(dest, "add", "-A")
    _git(dest, "commit", "-qm", "agentbox experiment base", "--allow-empty")


def run_experiment(spec: dict, out: Path, exe_overrides: dict | None = None, log=print) -> dict:
    repo = Path(spec["repo"]).resolve()
    if not (repo / ".git").exists():
        raise SystemExit(f"{repo} is not a git repository")
    out.mkdir(parents=True, exist_ok=True)
    store = out / "store"
    tasks = spec["task"] if isinstance(spec["task"], list) else [spec["task"]]
    runs, timeout = int(spec.get("runs", 5)), int(spec.get("timeout", 600))
    shim = Path(__file__).resolve().parents[2] / "tools" / "hook.py"
    results: dict = {"spec": spec, "started": time.time(), "runs": []}
    for v in spec["variants"]:
        agent = v.get("agent", "claude")
        exe = find_exe(agent, (exe_overrides or {}).get(v["name"]) or v.get("exe"))
        hook_cmd = (
            f'"{sys.executable}" -m agentbox hook --agent {agent}'
            if not shim.exists()
            else f'"{sys.executable}" "{shim.as_posix()}" --agent {agent}'
        )
        for i in range(1, runs + 1):
            dest = out / "runs" / f"{v['name']}-{i}"
            if dest.exists():
                shutil.rmtree(dest)
            prepare_run(repo, spec.get("ref", "HEAD"), dest, agent, hook_cmd)
            env = {**os.environ, "AGENTBOX_HOME": str(store)}
            t0 = time.time()
            status = "ok"
            for k, task in enumerate(tasks):
                prompt = v.get("prompt_prefix", "") + task + v.get("prompt_suffix", "")
                try:
                    p = subprocess.run(
                        agent_command(agent, exe, prompt, list(v.get("args", [])), k == 0),
                        cwd=str(dest),
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=timeout,
                        encoding="utf-8",
                        errors="replace",
                    )
                    if p.returncode:
                        status = f"agent exit {p.returncode}"
                except subprocess.TimeoutExpired:
                    status = "timeout"
                    break
            seconds = time.time() - t0
            passed = None
            if spec.get("check"):
                try:
                    c = subprocess.run(
                        spec["check"], shell=True, cwd=str(dest), capture_output=True, text=True, timeout=300
                    )
                    passed = c.returncode == 0
                except subprocess.TimeoutExpired:
                    passed = False
            row = {
                "variant": v["name"],
                "run": i,
                "status": status,
                "seconds": round(seconds, 1),
                "passed": passed,
                "folder": str(dest),
            }
            row.update(_session_metrics(store, dest))
            results["runs"].append(row)
            log(
                f"{v['name']} run {i}/{runs}: {status}, check {'pass' if passed else 'fail' if passed is False else '-'}, "
                f"{row.get('tool_calls', 0)} tool calls, {seconds:.0f} s"
            )
    results["finished"] = time.time()
    (out / "experiment.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    write_report(results, out)
    return results


def _session_metrics(store: Path, dest: Path) -> dict:
    con = connect(store)
    sids = [
        r["session_id"]
        for r in con.execute("SELECT session_id, repo_root, cwd FROM sessions ORDER BY start_ts")
        if Path(r["repo_root"] or r["cwd"] or "/nonexistent").resolve() == dest.resolve()
    ]
    if not sids:
        return {"recorded": False}
    m: dict = {
        "recorded": True,
        "sessions": sids,
        "tool_calls": 0,
        "failed_calls": 0,
        "lines_added": 0,
        "unattributed": 0,
        "files_changed": 0,
    }
    for sid in sids:
        v = views.load_session(con, sid)
        m["tool_calls"] += sum(1 for e in v["events"] if e["event"] in ("PostToolUse", "PostToolUseFailure"))
        m["failed_calls"] += sum(1 for e in v["events"] if e["event"] == "PostToolUseFailure")
        m["lines_added"] = v["prov"].total  # the last session's view covers the final diff
        m["unattributed"] = v["prov"].unattributed
        m["files_changed"] = len({x.path for x in v["prov"].lines})
    return m


METRICS = [
    ("seconds", "Duration (s)"),
    ("tool_calls", "Tool calls"),
    ("failed_calls", "Failed tool calls"),
    ("lines_added", "Lines added"),
    ("files_changed", "Files changed"),
]


def summarize(results: dict) -> dict:
    names = [v["name"] for v in results["spec"]["variants"]]
    by = {n: [r for r in results["runs"] if r["variant"] == n] for n in names}
    out: dict = {"variants": {}, "comparisons": []}
    for n, rs in by.items():
        judged = [r for r in rs if r["passed"] is not None]
        k = sum(1 for r in judged if r["passed"])
        lo, hi = stats.wilson(k, len(judged))
        out["variants"][n] = {
            "runs": len(rs),
            "passed": k,
            "judged": len(judged),
            "pass_ci": [lo, hi],
            "recorded": sum(1 for r in rs if r.get("recorded")),
            "medians": {key: stats.median([r[key] for r in rs if key in r]) for key, _ in METRICS},
        }
    for i, a in enumerate(names):
        for b in names[i + 1 :]:
            A, B = out["variants"][a], out["variants"][b]
            comp = {"a": a, "b": b}
            if A["judged"] and B["judged"]:
                comp["pass_p"] = stats.fisher_exact(
                    A["passed"], A["judged"] - A["passed"], B["passed"], B["judged"] - B["passed"]
                )
            comp["metric_p"] = {
                key: stats.permutation_test([r[key] for r in by[a] if key in r], [r[key] for r in by[b] if key in r])
                for key, _ in METRICS
            }
            out["comparisons"].append(comp)
    return out


def write_report(results: dict, out: Path) -> Path:
    """experiment.md (readable anywhere) and index.html (with links to every run's session report)."""
    s = summarize(results)
    spec = results["spec"]
    md = [
        f"# Experiment: {spec.get('name', 'unnamed')}",
        "",
        f"Task: {spec['task'] if isinstance(spec['task'], str) else ' / '.join(spec['task'])}  ",
        f"Check: `{spec.get('check') or 'none'}`, {spec.get('runs', 5)} runs per variant.",
        "",
        "| variant | passed | 95% CI | " + " | ".join(lbl + " (median)" for _, lbl in METRICS) + " |",
        "|---|---|---|" + "---|" * len(METRICS),
    ]
    for n, v in s["variants"].items():
        meds = " | ".join("-" if v["medians"][k] is None else f"{v['medians'][k]:g}" for k, _ in METRICS)
        md.append(f"| {n} | {v['passed']}/{v['judged']} | {v['pass_ci'][0]:.0%}-{v['pass_ci'][1]:.0%} | {meds} |")
    md += [
        "",
        "| comparison | pass/fail (Fisher exact p) | "
        + " | ".join(lbl + " (permutation p)" for _, lbl in METRICS)
        + " |",
        "|---|---|" + "---|" * len(METRICS),
    ]
    for c in s["comparisons"]:
        ps = " | ".join(f"{c['metric_p'][k]:.3f}" for k, _ in METRICS)
        md.append(f"| {c['a']} vs {c['b']} | {c.get('pass_p', float('nan')):.3f} | {ps} |")
    md += [
        "",
        "Small samples: a p-value above 0.05 means *no evidence of a difference*, not *no difference*. "
        f"With {spec.get('runs', 5)} runs per variant only large effects can show up.",
    ]
    (out / "experiment.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    # HTML: per-run session reports + an overview page in the same visual language
    store = out / "store"
    pages = out / "s"
    pages.mkdir(exist_ok=True)
    con = connect(store)
    for r in results["runs"]:
        for sid in r.get("sessions", []):
            v = views.load_session(con, sid)
            data = report.build_data(
                v["session"],
                v["events"],
                v["turns"],
                v["prov"],
                v["diff"],
                views.latest_audit(con, sid),
                None,
                source=v["source"],
                links={"index": "../index.html"},
                why=v.get("why"),
            )
            (pages / f"{sid}.html").write_text(report.render_data(data), encoding="utf-8")
    tpl = (Path(__file__).parent / "experiment_template.html").read_text(encoding="utf-8")
    html = tpl.replace(
        "__DATA__", report._embed({"results": results, "summary": s, "metrics": [list(m) for m in METRICS]})
    )
    (out / "index.html").write_text(html, encoding="utf-8")
    return out / "index.html"
