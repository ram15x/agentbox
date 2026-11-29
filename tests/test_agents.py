import json

import pytest
from helpers import _session_with_stop, ev, git  # noqa: F401

from agentbox import collector, report
from agentbox import hooks as hookmod
from agentbox.cli import main as cli_main
from agentbox.store import connect


def test_normalize_each_agent():
    from agentbox.agents import normalize

    g = normalize(
        {
            "session_id": "g",
            "hook_event_name": "AfterTool",
            "cwd": "/r",
            "tool_name": "write_file",
            "tool_input": {"file_path": "a"},
            "tool_response": {"llmContent": "", "error": "boom"},
            "mcp_context": {},
            "timestamp": "2026-11-29T00:00:00Z",
        }
    )
    assert g["agent"] == "gemini" and g["hook_event_name"] == "PostToolUseFailure" and g["native_event"] == "AfterTool"
    assert (
        normalize({"session_id": "g", "hook_event_name": "BeforeAgent", "prompt": "hi", "mcp_context": {}})[
            "hook_event_name"
        ]
        == "UserPromptSubmit"
    )
    c = normalize(
        {
            "conversation_id": "c1",
            "hook_event_name": "afterFileEdit",
            "workspace_roots": ["/w"],
            "file_path": "/w/x.py",
            "edits": [{"old_string": "a", "new_string": "b"}],
            "cursor_version": "3",
        }
    )
    assert (c["agent"], c["session_id"], c["cwd"], c["hook_event_name"], c["tool_name"]) == (
        "cursor",
        "c1",
        "/w",
        "PostToolUse",
        "afterFileEdit",
    )
    x = normalize(
        {
            "session_id": "x",
            "turn_id": "t",
            "hook_event_name": "PostToolUse",
            "tool_name": "apply_patch",
            "tool_input": {"command": "*** Begin Patch"},
            "model": "gpt",
        }
    )
    assert x["agent"] == "codex" and x["hook_event_name"] == "PostToolUse"
    assert normalize({"session_id": "s", "hook_event_name": "Stop"})["agent"] == "claude"
    assert normalize({"session_id": "s", "hook_event_name": "Stop"}, "codex")["agent"] == "codex"  # --agent wins


@pytest.mark.parametrize(
    "agent,events,edit_event",
    [
        (
            "codex",
            None,
            {
                "hook_event_name": "PostToolUse",
                "turn_id": "t",
                "tool_name": "apply_patch",
                "tool_use_id": "c1",
                "tool_input": {"command": "*** Begin Patch ..."},
            },
        ),
        (
            "gemini",
            None,
            {
                "hook_event_name": "AfterTool",
                "tool_name": "replace",
                "mcp_context": {},
                "tool_input": {"file_path": "app.py"},
                "tool_response": {"llmContent": "ok"},
            },
        ),
        (
            "cursor",
            None,
            {
                "hook_event_name": "afterFileEdit",
                "cursor_version": "3",
                "file_path": "app.py",
                "edits": [{"old_string": "x", "new_string": "y"}],
            },
        ),
    ],
)
def test_other_agents_edits_are_attributed(repo, tmp_path, agent, events, edit_event):
    """Edits with no patch in the payload are attributed through state snapshots, for every agent."""
    from agentbox import views

    home = tmp_path / "h"
    sid_key = "conversation_id" if agent == "cursor" else "session_id"
    base = (
        {sid_key: "s-" + agent, "cwd": str(repo)}
        if agent != "cursor"
        else {sid_key: "s-" + agent, "workspace_roots": [str(repo)]}
    )
    start = {"codex": "SessionStart", "gemini": "SessionStart", "cursor": "sessionStart"}[agent]
    prompt = {
        "codex": ("UserPromptSubmit", {"prompt": "add h", "turn_id": "t"}),
        "gemini": ("BeforeAgent", {"prompt": "add h"}),
        "cursor": ("beforeSubmitPrompt", {"prompt": "add h"}),
    }[agent]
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
    theirs = (
        {"version": 1, "hooks": {"stop": [{"command": "notify"}]}}
        if agent == "cursor"
        else {
            "other": 1,
            "hooks": {list(hookmod.SPEC[agent]["events"])[0]: [{"hooks": [{"type": "command", "command": "notify"}]}]},
        }
    )
    f.write_text(json.dumps(theirs))
    assert (
        cli_main(
            [
                "install-hooks",
                "--agent",
                agent,
                "--project",
                str(proj),
                "--command",
                "py -m agentbox hook --agent " + agent,
            ]
        )
        == 0
    )
    s1 = json.loads(f.read_text())
    assert set(hookmod.installed_events(s1, agent)) == set(hookmod.SPEC[agent]["events"])
    assert (
        cli_main(
            [
                "install-hooks",
                "--agent",
                agent,
                "--project",
                str(proj),
                "--command",
                "py -m agentbox hook --agent " + agent,
            ]
        )
        == 0
    )
    assert json.loads(f.read_text()) == s1
    assert cli_main(["uninstall-hooks", "--agent", agent, "--project", str(proj)]) == 0
    assert json.loads(f.read_text()) == theirs


def test_install_merges_keeps_other_hooks_and_uninstall_removes_only_ours(tmp_path):
    proj = tmp_path / "proj"
    (proj / ".claude").mkdir(parents=True)
    theirs = {
        "model": "x",
        "hooks": {
            "Stop": [{"hooks": [{"type": "command", "command": "notify-me"}]}],
            "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "guard"}]}],
        },
    }
    f = proj / ".claude" / "settings.json"
    f.write_text(json.dumps(theirs))
    assert cli_main(["install-hooks", "--project", str(proj), "--command", "python -m agentbox hook"]) == 0
    s1 = json.loads(f.read_text())
    assert s1["model"] == "x"
    assert set(hookmod.installed_events(s1)) == set(hookmod.EVENTS)
    cmds = [h["command"] for g in s1["hooks"]["Stop"] for h in g["hooks"]]
    assert "notify-me" in cmds and "python -m agentbox hook" in cmds
    assert list((proj / ".claude").glob("settings.json.agentbox-backup-*"))  # backup kept
    assert cli_main(["install-hooks", "--project", str(proj), "--command", "python -m agentbox hook"]) == 0
    assert json.loads(f.read_text()) == s1  # idempotent, no duplicates
    assert cli_main(["uninstall-hooks", "--project", str(proj)]) == 0
    assert json.loads(f.read_text()) == theirs  # exactly back to theirs


def test_subagent_calls_are_tagged(repo, tmp_path):
    from agentbox import views

    home = tmp_path / "h"
    collector.record(
        {"session_id": "sub", "hook_event_name": "UserPromptSubmit", "cwd": str(repo), "prompt": "x"}, home=home
    )
    collector.record(
        {
            "session_id": "sub",
            "hook_event_name": "PostToolUse",
            "cwd": str(repo),
            "tool_name": "Read",
            "agent_id": "a1",
            "agent_type": "Explore",
            "tool_input": {"file_path": "app.py"},
        },
        home=home,
    )
    con = connect(home)
    v = views.load_session(con, "sub")
    data = report.build_data(v["session"], v["events"], v["turns"], v["prov"], v["diff"], None, None)
    assert data["calls"][0]["agent"] == "Explore"
    assert views.session_rows(con)[0]["subagent_calls"] == 1
