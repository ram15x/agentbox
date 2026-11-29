"""Build a demo session and its report without Claude Code: python tools/demo.py [out.html]

Creates a throwaway git repo and a throwaway AgentBox store, feeds the collector hook payloads in the
same shape as real Claude Code 2.1.332 captures (docs/RAW_PAYLOADS.md), adds one change made outside
any recorded tool, stores an example intent-audit result, and renders the report. Nothing here is a
real agent run: it exists so the report can be seen and tested.
"""

from __future__ import annotations

import difflib
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agentbox import collector, gitmeta, provenance, replay, report, views  # noqa: E402
from agentbox.store import connect  # noqa: E402

BASE_PY = '''import re


def slugify(text):
    """Lower-case URL slug."""
    text = text.lower()
    return re.sub(r"[^a-z0-9]+", "-", text)
'''
BASE_TEST = """from slug import slugify


def test_basic():
    assert slugify("Hello World") == "hello-world"
"""


def patch(old: str, new: str):
    out, cur = [], None
    import re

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


def main(
    out="agentbox-demo.html",
    home=None,
    sid=None,
    start=None,
    repo_name="slugkit",
    write=True,
    first_prompt=None,
    repos_root=None,
    clean=False,
    live=False,
    agent="claude",
):
    tmp = Path(repos_root) if repos_root else Path(tempfile.mkdtemp(prefix="agentbox-demo-"))
    repo = tmp / repo_name
    home = Path(home) if home else tmp / "store"
    g = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)
    if (repo / ".git").exists():  # reuse the repo: put it back to its base commit
        g("reset", "-q", "--hard")
        g("clean", "-qfd")
    else:
        repo.mkdir(parents=True)
        g("init", "-q")
        g("config", "user.email", "demo@example.com")
        g("config", "user.name", "demo")
        (repo / "slug.py").write_text(BASE_PY)
        (repo / "test_slug.py").write_text(BASE_TEST)
        g("add", "-A")
        g("commit", "-qm", "base")
    sid = sid or "7f3c2a91-demo-4e1b-9a55-0c1d2e3f4a5b"
    t = [start if start is not None else time.time() - 140]

    transcript = tmp / f"{sid}.jsonl"  # a transcript in Claude Code's JSONL shape, for the "why" panel
    tlines = []
    why_next = [None]

    def ev(name, dt=1.0, **kw):
        t[0] += dt
        collector.record(
            {"session_id": sid, "hook_event_name": name, "cwd": str(repo), "transcript_path": str(transcript), **kw},
            home=home,
            now=t[0],
            agent=agent,
        )

    def say(text):
        why_next[0] = text

    def tool(name, ti, dt, dur_ms, resp=None, fail=None):
        tid = f"toolu_demo_{len(tlines)}_{int(t[0] * 1000)}"
        content = ([{"type": "text", "text": why_next[0]}] if why_next[0] else []) + [
            {"type": "tool_use", "id": tid, "name": name, "input": ti}
        ]
        tlines.append(json.dumps({"type": "assistant", "message": {"role": "assistant", "content": content}}))
        tlines.append(
            json.dumps(
                {
                    "type": "user",
                    "message": {
                        "role": "user",
                        "content": [{"type": "tool_result", "tool_use_id": tid, "content": "ok"}],
                    },
                }
            )
        )
        transcript.write_text("\n".join(tlines) + "\n", encoding="utf-8")
        why_next[0] = None
        ev("PreToolUse", 0.1, tool_name=name, tool_input=ti, tool_use_id=tid)
        if fail:
            ev("PostToolUseFailure", dt, tool_name=name, tool_input=ti, tool_use_id=tid, error=fail, duration_ms=dur_ms)
        else:
            ev(
                "PostToolUse",
                dt,
                tool_name=name,
                tool_input=ti,
                tool_use_id=tid,
                tool_response=resp or {},
                duration_ms=dur_ms,
            )

    def edit(path, new_text, dt=2.0):
        f = repo / path
        old = f.read_text()
        f.write_text(new_text)
        tool(
            "Edit",
            {"file_path": str(f), "old_string": "...", "new_string": "..."},
            dt,
            180,
            {"filePath": str(f), "structuredPatch": patch(old, new_text), "userModified": False},
        )

    ev("SessionStart", 0, source="startup")
    ev(
        "UserPromptSubmit",
        1,
        prompt=first_prompt
        or (
            "Fix slugify so it trims spaces and never leaves a hyphen at either end, "
            "add a truncate_words(text, n) helper with tests, and make the tests pass."
        ),
    )
    say("I'll start by reading the module and its tests to see how slugify behaves today.")
    tool("Read", {"file_path": str(repo / "slug.py")}, 0.4, 60, {"type": "text"})
    tool("Read", {"file_path": str(repo / "test_slug.py")}, 0.3, 55, {"type": "text"})
    tool(
        "Bash",
        {"command": "python -m pytest -q", "description": "Run the test suite"},
        3.5,
        2900,
        {"stdout": "1 passed"},
    )
    py = BASE_PY.replace(
        '    text = text.lower()\n    return re.sub(r"[^a-z0-9]+", "-", text)\n',
        '    text = text.strip().lower()\n    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")\n',
    )
    say(
        "The trailing hyphen comes from re.sub turning surrounding spaces and punctuation into '-'. "
        "Stripping the input first and stripping '-' from the result fixes both ends."
    )
    edit("slug.py", py)
    say("Now I'll add edge-case tests for leading/trailing punctuation and run the suite.")
    cmd = (
        'cat >> test_slug.py <<\'EOF\'\n\n\ndef test_edges():\n    assert slugify("  Hello, World!  ") == "hello-world"\n'
        '    assert slugify("--a--") == "a"\nEOF\npython -m pytest -q; ls build'
    )
    (repo / "test_slug.py").write_text(
        BASE_TEST
        + '\n\ndef test_edges():\n    assert slugify("  Hello, World!  ") == "hello-world"\n    assert slugify("--a--") == "a"\n'
    )
    if clean:
        tool("Bash", {"command": cmd.replace("; ls build", "")}, 4.2, 3400, {"stdout": "2 passed"})
    else:
        tool(
            "Bash",
            {"command": cmd},
            4.2,
            3400,
            fail="Exit code 2\nls: cannot access 'build': No such file or directory",
        )
    py2 = (
        py
        + '\n\ndef truncate_words(text, n):\n    """Return the first n words of text."""\n    return " ".join(text.split()[:max(n, 0)])\n'
    )
    say("Adding truncate_words: split on whitespace, take the first n words, and treat negative n as 0.")
    edit("slug.py", py2, 3.0)
    if live:  # stop mid-session: the dashboard shows it as running
        return None
    ev("Stop", 1)

    ev(
        "UserPromptSubmit",
        22,
        prompt="Also add slug_unique(text, existing) that appends -2, -3 and so on when the slug is taken.",
    )
    tool("Grep", {"pattern": "def slugify"}, 0.5, 40, {})
    py3 = py2 + (
        '\n\ndef slug_unique(text, existing):\n    """slugify(text), suffixed -2, -3, ... until unused."""\n'
        '    base = slug = slugify(text)\n    i = 2\n    while slug in existing:\n        slug = f"{base}-{i}"\n        i += 1\n    return slug\n'
    )
    say("slug_unique keeps the base slug and appends -2, -3, ... until the candidate is not in `existing`.")
    edit("slug.py", py3, 4.0)
    tt = (repo / "test_slug.py").read_text() + (
        '\n\ndef test_unique():\n    from slug import slug_unique\n    assert slug_unique("A b", ["a-b"]) == "a-b-2"\n'
    )
    say("A test for the collision case.")
    edit("test_slug.py", tt, 2.5)
    tool(
        "Bash",
        {"command": "python -m pytest -q", "description": "Run the test suite"},
        3.1,
        2700,
        {"stdout": "3 passed"},
    )
    ev("Stop", 1)

    ev("UserPromptSubmit", 18, prompt="Document truncate_words in the README.")
    tool("Glob", {"pattern": "*.md"}, 0.4, 30, {})
    ev("Stop", 6, last_assistant_message="There is no README in this repo; I did not create one.")
    # a change nobody recorded: someone edits the file by hand after the session
    (repo / "slug.py").write_text(
        (repo / "slug.py")
        .read_text()
        .replace('    """Lower-case URL slug."""', '    """Lower-case URL slug."""  # TODO: unicode')
    )
    ev("SessionEnd", 2, reason="prompt_input_exit")

    con = connect(home)
    s = dict(con.execute("SELECT * FROM sessions WHERE session_id=?", (sid,)).fetchone())
    events = provenance.load_events(con, sid)
    turns, _ = provenance.turns_and_inserts(events, s["repo_root"])
    diff = gitmeta.net_diff(s["repo_root"], s["head_start"])
    prov = replay.attribute_replay(s["repo_root"], s["head_start"], events, diff, s["repo_root"])
    audit = {
        "pr_verdict": "partial",
        "creep": [],
        "reqs": [
            {
                "text": "Fix slugify so it trims spaces and never leaves a hyphen at either end.",
                "status": "done",
                "note": "slugify now strips the input and strips hyphens from the result.",
                "evidence": [
                    [
                        "h1",
                        0.9,
                        ["    text = text.strip().lower()", '    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")'],
                    ]
                ],
            },
            {
                "text": "Add a truncate_words(text, n) helper.",
                "status": "done",
                "note": "Added in slug.py.",
                "evidence": [["h2", 0.88, ["def truncate_words(text, n):"]]],
            },
            {
                "text": "Add tests for it.",
                "status": "partial",
                "note": "Edge-case tests for slugify were added, but no test calls truncate_words.",
                "evidence": [["h3", 0.6, ["def test_edges():"]]],
            },
            {
                "text": "Make the tests pass.",
                "status": "unclear",
                "note": "Needs execution or CI evidence: a diff cannot show that tests passed.",
                "evidence": [],
            },
            {
                "text": "Add slug_unique(text, existing) that appends -2, -3 when the slug is taken.",
                "status": "done",
                "note": "Implemented with a loop over suffixes, with a test.",
                "evidence": [["h4", 0.92, ["def slug_unique(text, existing):", "def test_unique():"]]],
            },
            {
                "text": "Document truncate_words in the README.",
                "status": "missing",
                "note": "No README was added or changed.",
                "evidence": [],
            },
        ],
    }
    if clean:
        for r in audit["reqs"]:
            if r["status"] in ("partial", "missing"):
                r["status"], r["note"] = "done", "Done in this session."
    con.execute(
        "INSERT INTO audits(session_id,ts,auditor,base,ask,ok,result) VALUES(?,?,?,?,?,?,?)",
        (sid, t[0], "example", s["head_start"], "", 1, json.dumps(audit)),
    )
    if not write:
        return None
    data = report.build_data(s, events, turns, prov, diff, audit, None, why=views.why_notes(con, sid, events))
    Path(out).write_text(report.render_data(data), encoding="utf-8")
    print(f"wrote {out}  ({prov.total} added lines, {prov.unattributed} unexplained)")
    return out


def fleet(store: str, n: int = 6):
    """Fill a store with several demo sessions spread over the past week (for the dashboard)."""
    now = time.time()
    plan = [
        (
            6.2,
            "slugkit",
            "Make slugify handle accented letters by transliterating them to ASCII.",
            True,
            False,
            "claude",
        ),
        (
            4.9,
            "billing-api",
            "Add an idempotency key to the refund endpoint and cover retries with tests.",
            False,
            False,
            "codex",
        ),
        (
            3.1,
            "slugkit",
            "Fix slugify so it trims spaces and never leaves a hyphen at either end.",
            True,
            False,
            "claude",
        ),
        (
            1.6,
            "web-console",
            "Debounce the search box and show an empty state when nothing matches.",
            True,
            False,
            "gemini",
        ),
        (
            0.4,
            "billing-api",
            "Log the request id on every 5xx response and add a regression test.",
            False,
            False,
            "cursor",
        ),
        (0.0, "slugkit", "Add a slug_unique helper and document the slug rules in the README.", True, True, "claude"),
    ]
    roots = Path(tempfile.mkdtemp(prefix="agentbox-fleet-"))
    for i, (days, name, prompt, clean, live, agent) in enumerate(plan[:n]):
        main(
            None,
            home=store,
            sid=f"demo{i}-{name}-{int(now)}",
            start=now - days * 86400 - (40 if live else 140),
            repo_name=name,
            write=False,
            first_prompt=prompt,
            repos_root=roots,
            clean=clean,
            live=live,
            agent=agent,
        )
    print(f"filled {store} with {min(n, len(plan))} demo sessions")


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--fleet":
        fleet(sys.argv[2])
    else:
        main(*(sys.argv[1:2]))
