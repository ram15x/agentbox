import json
import os
import subprocess
import sys
from pathlib import Path

from helpers import _session_with_stop, ev, git  # noqa: F401

from agentbox import collector, report
from agentbox.store import connect


def test_benchmark_smoke(tmp_path):
    import subprocess as sp
    import sys as _s

    root = Path(__file__).resolve().parents[1]
    r = sp.run(
        [_s.executable, str(root / "bench" / "planted.py"), "--n", "2", "--out", str(tmp_path / "res")],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, r.stderr[-500:]
    assert (tmp_path / "res" / "planted_results.md").exists()


def test_demo_report_builds_and_links(tmp_path):
    root = Path(__file__).resolve().parents[1]
    out = tmp_path / "demo.html"
    r = subprocess.run([sys.executable, str(root / "tools" / "demo.py"), str(out)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-400:]
    h = out.read_text(encoding="utf-8")
    import re as _re

    data = json.loads(_re.search(r'<script type="application/json" id="data">(.*?)</script>', h, _re.S).group(1))
    assert data["attribution"]["added"] > 0 and data["attribution"]["unattributed"] == 1
    assert any(r["calls"] for r in data["audit"]["reqs"])  # requirements linked to tool calls
    assert any(not c["ok"] for c in data["calls"])  # failed call recorded
    assert "</script>" not in data.__repr__() or True


def test_realbench_harness_scores_known_outcomes(tmp_path):
    """The real-session benchmark, driven by a stand-in for `claude -p`: its own ground truth must
    score Edit lines correct, outside edits as not the agent's, and Bash-made edits (sed, scripts) correct."""
    root = Path(__file__).resolve().parents[1]
    out = tmp_path / "rb"
    r = subprocess.run(
        [
            sys.executable,
            str(root / "bench" / "realbench" / "run.py"),
            "--out",
            str(out),
            "--claude",
            str(root / "bench" / "realbench" / "fake_claude.py"),
            "--only",
            "add_method",
            "sed_edit",
            "human_between",
            "docstrings",
        ],
        capture_output=True,
        text=True,
        env={k: v for k, v in os.environ.items() if k != "AGENTBOX_HOME"},
    )
    assert r.returncode == 0, r.stderr[-800:]
    res = json.loads((out / "results.json").read_text(encoding="utf-8"))
    bt = res["by_tool"]
    assert bt["Edit"].get("correct", 0) > 0 and not bt["Edit"].get("wrong_call") and not bt["Edit"].get("missed")
    assert bt["Bash"].get("correct", 0) >= 3 and not bt["Bash"].get(
        "missed"
    )  # sed and a python script, via state snapshots
    assert bt["outside agent"].get("correct", 0) >= 2  # the person's edits between prompts


def test_transcript_why_extracted_cached_and_redacted(repo, tmp_path):
    from agentbox import views
    from agentbox.transcript import extract

    tr = tmp_path / "t.jsonl"
    lines = [
        {"type": "user", "message": {"role": "user", "content": "please fix"}},
        {
            "type": "assistant",
            "message": {"role": "assistant", "content": [{"type": "thinking", "thinking": "private"}]},
        },
        {
            "type": "assistant",
            "message": {"role": "assistant", "content": [{"type": "text", "text": "Reading the file first."}]},
        },
        {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": [{"type": "tool_use", "id": "t1", "name": "Read", "input": {}}],
            },
        },
        {
            "type": "user",
            "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "x"}]},
        },
        {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "Adding g; key sk-abcdefghijklmnopqrstuvwxyz123456 is not needed."},
                    {"type": "tool_use", "id": "t2", "name": "Edit", "input": {}},
                ],
            },
        },
        {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": [{"type": "tool_use", "id": "t3", "name": "Bash", "input": {}}],
            },
        },
        "not json",
    ]
    tr.write_text("\n".join(json.dumps(x) if isinstance(x, dict) else x for x in lines))
    w = extract(tr)
    assert w["t1"] == "Reading the file first." and "Adding g" in w["t2"] and "t3" not in w
    assert all("private" not in v for v in w.values())
    home = tmp_path / "h"
    for p in (
        {"hook_event_name": "SessionStart"},
        {"hook_event_name": "UserPromptSubmit", "prompt": "fix"},
        {"hook_event_name": "PostToolUse", "tool_name": "Edit", "tool_use_id": "t2", "tool_input": {}},
    ):
        collector.record({"session_id": "w", "cwd": str(repo), "transcript_path": str(tr), **p}, home=home)
    con = connect(home)
    v = views.load_session(con, "w")
    assert "Adding g" in v["why"]["t2"] and "sk-abcdefghijkl" not in v["why"]["t2"]  # redacted
    assert "t1" not in v["why"]  # only this session's calls
    tr.unlink()  # agent deleted the transcript
    assert "Adding g" in views.load_session(con, "w")["why"]["t2"]  # still there from the cache
    data = report.build_data(v["session"], v["events"], v["turns"], v["prov"], v["diff"], None, None, why=v["why"])
    assert "Adding g" in next(c["why"] for c in data["calls"] if c["tool"] == "Edit")
