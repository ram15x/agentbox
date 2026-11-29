import pytest
from helpers import _session_with_stop, ev, git  # noqa: F401

from agentbox import collector, diffparse, gitmeta, provenance
from agentbox.store import connect


def test_diffparse():
    d = "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,3 @@\n a\n+b\n c\n"
    f = diffparse.parse(d)
    assert f[0].path == "x.py" and f[0].hunks[0].added == [(2, "b")]


def test_diffparse_new_file():
    d = "diff --git a/n.py b/n.py\nnew file mode 100644\n--- /dev/null\n+++ b/n.py\n@@ -0,0 +1,2 @@\n+x\n+y\n"
    f = diffparse.parse(d)[0]
    assert f.is_new and f.path == "n.py" and [t for _, t in f.hunks[0].added] == ["x", "y"]


def test_diffparse_tolerates_missing_minus_header():
    """Found by mypy: a '+++' line without a preceding '---' line used to crash on None."""
    f = diffparse.parse("+++ b/x.py\n@@ -0,0 +1 @@\n+a\n")
    assert f[0].path == "x.py" and f[0].hunks[0].added == [(1, "a")]
    g = diffparse.parse("+++ /dev/null\n@@ -1 +0,0 @@\n-a\n")
    assert g[0].is_deleted


def test_end_to_end_provenance(repo, tmp_path):
    home = tmp_path / "home"
    sid = "sess-1234567890"
    ev(home, sid, "SessionStart", repo)
    ev(home, sid, "UserPromptSubmit", repo, prompt="add a g function")
    # agent edits app.py via Edit
    (repo / "app.py").write_text("def f():\n    return 1\n\ndef g():\n    return 2\n")
    ev(
        home,
        sid,
        "PostToolUse",
        repo,
        tool_name="Edit",
        tool_use_id="t1",
        tool_input={"file_path": str(repo / "app.py"), "old_string": "", "new_string": "\ndef g():\n    return 2\n"},
    )
    ev(home, sid, "UserPromptSubmit", repo, prompt="add a test")
    # agent writes new file via Write
    (repo / "test_app.py").write_text("from app import g\n\ndef test_g():\n    assert g() == 2\n")
    ev(
        home,
        sid,
        "PostToolUse",
        repo,
        tool_name="Write",
        tool_use_id="t2",
        tool_input={
            "file_path": str(repo / "test_app.py"),
            "content": "from app import g\n\ndef test_g():\n    assert g() == 2\n",
        },
    )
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
        ev(
            home,
            sid,
            "PostToolUse",
            repo,
            tool_name="Edit",
            tool_use_id=f"t{n}",
            tool_input={"file_path": str(repo / "app.py"), "new_string": "    return 1\n"},
        )
    (repo / "app.py").write_text("def f():\n    return 1\n    return 1\n")
    con = connect(home)
    events = provenance.load_events(con, sid)
    turns, inserts = provenance.turns_and_inserts(events, str(repo))
    prov = provenance.attribute(gitmeta.net_diff(str(repo), gitmeta.head(repo)), inserts)
    assert prov.lines[0].turn == 2


def test_bash_heredoc_counts_even_when_command_fails(repo, tmp_path):
    """Real capture: the agent wrote files via `cat > f <<EOF` and the call ended as PostToolUseFailure."""
    home = tmp_path / "h"
    sid = "s-bash"
    ev(home, sid, "SessionStart", repo)
    ev(home, sid, "UserPromptSubmit", repo, prompt="fix it", prompt_id="p1")
    cmd = "cat > app.py <<'EOF'\ndef f():\n    return 1\n\ndef h():\n    return 3\nEOF\nls does-not-exist"
    (repo / "app.py").write_text("def f():\n    return 1\n\ndef h():\n    return 3\n")
    ev(
        home,
        sid,
        "PostToolUseFailure",
        repo,
        tool_name="Bash",
        tool_use_id="tb",
        tool_input={"command": cmd},
        error="Exit code 2",
    )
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
    ev(
        home,
        sid,
        "PostToolUse",
        repo,
        tool_name="Edit",
        tool_use_id="te",
        tool_input={
            "file_path": str(repo / "app.py"),
            "old_string": "    return 1",
            "new_string": "def f():\n    return 2",
        },
        tool_response={
            "structuredPatch": [
                {
                    "oldStart": 1,
                    "oldLines": 2,
                    "newStart": 1,
                    "newLines": 2,
                    "lines": [" def f():", "-    return 1", "+    return 2"],
                }
            ]
        },
    )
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
    ev(
        home,
        sid,
        "PostToolUse",
        repo,
        tool_name="Edit",
        tool_use_id="t1",
        tool_input={
            "file_path": str(repo / "app.py"),
            "old_string": "    return 1",
            "new_string": "    return 1\n    pass",
        },
        tool_response={
            "structuredPatch": [
                {
                    "oldStart": 1,
                    "oldLines": 2,
                    "newStart": 1,
                    "newLines": 3,
                    "lines": [" def f():", "     return 1", "+    pass"],
                }
            ]
        },
    )
    ev(home, sid, "UserPromptSubmit", repo, prompt="two")
    (repo / "app.py").write_text("def f():\n    return 1\n    pass\n    pass\n")
    ev(
        home,
        sid,
        "PostToolUse",
        repo,
        tool_name="Edit",
        tool_use_id="t2",
        tool_input={"file_path": str(repo / "app.py"), "old_string": "    pass", "new_string": "    pass\n    pass"},
        tool_response={
            "structuredPatch": [
                {
                    "oldStart": 1,
                    "oldLines": 3,
                    "newStart": 1,
                    "newLines": 4,
                    "lines": [" def f():", "     return 1", "     pass", "+    pass"],
                }
            ]
        },
    )
    con = connect(home)
    events = provenance.load_events(con, sid)
    prov = replay.attribute_replay(
        str(repo), gitmeta.head(repo), events, gitmeta.net_diff(str(repo), gitmeta.head(repo)), str(repo)
    )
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
    prov = replay.attribute_replay(
        str(repo), gitmeta.head(repo), events, gitmeta.net_diff(str(repo), gitmeta.head(repo)), str(repo)
    )
    assert prov.lines and all(x.event_id is None for x in prov.lines)


def test_replay_heredoc_append_real_command(repo, tmp_path):
    """Real capture: `cat >> test_slug.py <<'EOF' ...` after a `cat > slug.py <<'EOF'` in one failing Bash call."""
    from agentbox import replay

    home = tmp_path / "h"
    sid = "s-app"
    ev(home, sid, "SessionStart", repo)
    ev(home, sid, "UserPromptSubmit", repo, prompt="x")
    (repo / "app.py").write_text("def f():\n    return 1\ndef g():\n    return 2\n")
    (repo / "t.py").write_text("import app\ndef test_g():\n    assert app.g() == 2\n")
    cmd = (
        "cat > app.py <<'EOF'\ndef f():\n    return 1\ndef g():\n    return 2\nEOF\n"
        "cat >> t.py <<'EOF'\ndef test_g():\n    assert app.g() == 2\nEOF\nls does-not-exist"
    )
    ev(
        home,
        sid,
        "PostToolUseFailure",
        repo,
        tool_name="Bash",
        tool_use_id="t1",
        tool_input={"command": cmd},
        error="Exit code 2",
    )
    (repo / "t.py").write_text("import app\n")
    git(repo, "add", "t.py")
    git(repo, "commit", "-qm", "t")
    (repo / "t.py").write_text("import app\ndef test_g():\n    assert app.g() == 2\n")
    con = connect(home)
    events = provenance.load_events(con, sid)
    base = gitmeta.head(repo)
    prov = replay.attribute_replay(str(repo), base, events, gitmeta.net_diff(str(repo), base), str(repo))
    assert prov.lines and all(x.tool == "Bash" for x in prov.lines if x.path == "t.py")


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
    collector.record(
        {"session_id": sid, "hook_event_name": "UserPromptSubmit", "cwd": str(repo), "prompt": "x"}, home=home
    )
    (repo / "app.py").write_text("def f():\n    return 1\n    return 42\n")
    collector.record(
        {
            "session_id": sid,
            "hook_event_name": "PostToolUse",
            "cwd": str(repo),
            "tool_name": "Edit",
            "tool_input": {"file_path": str(link / "app.py")},
            "tool_response": {
                "structuredPatch": [
                    {
                        "oldStart": 1,
                        "oldLines": 2,
                        "newStart": 1,
                        "newLines": 3,
                        "lines": [" def f():", "     return 1", "+    return 42"],
                    }
                ]
            },
        },
        home=home,
    )
    con = connect(home)
    events = provenance.load_events(con, sid)
    root = gitmeta.repo_root(repo)
    prov = replay.attribute_replay(root, gitmeta.head(repo), events, gitmeta.net_diff(root, gitmeta.head(repo)), root)
    assert prov.total == 1 and prov.unattributed == 0


def test_bash_script_edit_attributed_and_outside_edit_not(repo, tmp_path, monkeypatch):
    """Real sessions edit files with `python - <<EOF` scripts or sed: the payload has no file text.
    The collector records the repo state after such calls; an edit made before a prompt stays outside."""
    from agentbox import views

    home = tmp_path / "h"
    rec = lambda **p: collector.record({"session_id": "st", "cwd": str(repo), **p}, home=home)
    rec(hook_event_name="SessionStart")
    rec(hook_event_name="UserPromptSubmit", prompt="one")
    (repo / "app.py").write_text("def f():\n    return 1\n\n\ndef by_script():\n    return 5\n")
    rec(
        hook_event_name="PostToolUse",
        tool_name="Bash",
        tool_use_id="b1",
        tool_input={"command": "python - <<'EOF'\nopen('app.py','a').write(...)\nEOF"},
        tool_response={"stdout": ""},
    )
    rec(hook_event_name="Stop")
    (repo / "app.py").write_text((repo / "app.py").read_text() + "# a person added this\n")
    rec(hook_event_name="UserPromptSubmit", prompt="two")
    (repo / "app.py").write_text((repo / "app.py").read_text() + "x = 'sed made this'\n")
    rec(
        hook_event_name="PostToolUse",
        tool_name="Bash",
        tool_use_id="b2",
        tool_input={"command": "sed -i '$a x' app.py"},
    )
    rec(hook_event_name="Stop")
    v = views.load_session(connect(home), "st")
    who = {x.text: (x.turn, x.tool) for x in v["prov"].lines}
    assert who["def by_script():"] == (1, "Bash") and who["    return 5"] == (1, "Bash")
    assert who["# a person added this"] == (None, None)
    assert who["x = 'sed made this'"] == (2, "Bash")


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
