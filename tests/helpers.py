import subprocess

from agentbox import collector


def git(repo, *a):
    subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)


def ev(home, sid, event, cwd, **kw):
    collector.record({"session_id": sid, "hook_event_name": event, "cwd": str(cwd), **kw}, home=home)


def _session_with_stop(home, repo, sid="snap"):
    collector.record({"session_id": sid, "hook_event_name": "SessionStart", "cwd": str(repo)}, home=home)
    collector.record(
        {"session_id": sid, "hook_event_name": "UserPromptSubmit", "cwd": str(repo), "prompt": "add g"}, home=home
    )
    (repo / "app.py").write_text("def f():\n    return 1\n\n\ndef g():\n    return 2\n")
    collector.record(
        {
            "session_id": sid,
            "hook_event_name": "PostToolUse",
            "cwd": str(repo),
            "tool_name": "Edit",
            "tool_use_id": "e1",
            "tool_input": {"file_path": str(repo / "app.py")},
            "tool_response": {
                "structuredPatch": [
                    {
                        "oldStart": 1,
                        "oldLines": 2,
                        "newStart": 1,
                        "newLines": 6,
                        "lines": [" def f():", "     return 1", "+", "+", "+def g():", "+    return 2"],
                    }
                ]
            },
        },
        home=home,
    )
    collector.record({"session_id": sid, "hook_event_name": "Stop", "cwd": str(repo)}, home=home)
