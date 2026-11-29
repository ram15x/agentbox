from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from . import __version__, hooks, report, views
from . import audit as audit_mod
from .store import connect, resolve_session


def _fmt(ts):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else "-"


# ---------- setup ----------
from .doctor import AGENT_NAMES  # noqa: E402


def cmd_install(a):
    if a.http and a.agent != "claude":
        raise SystemExit("HTTP hooks are a Claude Code feature; the other agents use command hooks (drop --http).")
    cmd = hooks.http_entry(a.port, a.agent) if a.http else (a.command or hooks.default_command(a.python, a.agent))
    path = hooks.settings_path(a.project, a.user, a.agent)
    cur = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    new = hooks.merged(cur, cmd, a.agent)
    if a.dry_run:
        print(json.dumps(new, indent=2))
        return 0
    if new == cur:
        print(f"AgentBox hooks are already installed in {path}")
        return 0
    backup = hooks.write_with_backup(path, new)
    print(
        f"Installed AgentBox hooks for {AGENT_NAMES[a.agent]} in {path} ({len(hooks.SPEC[a.agent]['events'])} events)."
    )
    print(f"Hook: {cmd['url'] + ' (HTTP, needs `agentbox serve` running)' if isinstance(cmd, dict) else cmd}")
    if backup:
        print(f"Your previous settings are saved at {backup}")
    print(
        "Other hooks in that file were left as they were. Remove ours with: agentbox uninstall-hooks"
        + (f" --agent {a.agent}" if a.agent != "claude" else "")
        + (" --user" if a.user else f" --project {a.project}" if a.project else "")
    )
    if a.agent == "codex":
        print("Codex runs new project hooks only after you trust them: open Codex in that folder and use /hooks.")
    return 0


def cmd_uninstall(a):
    path = hooks.settings_path(a.project, a.user, a.agent)
    if not path.exists():
        print(f"No settings file at {path}; nothing to remove.")
        return 0
    cur = json.loads(path.read_text(encoding="utf-8"))
    new, n = hooks.removed(cur, a.agent)
    if not n:
        print(f"No AgentBox hooks in {path}.")
        return 0
    backup = hooks.write_with_backup(path, new)
    print(f"Removed {n} AgentBox hook entries from {path}. Backup: {backup}")
    return 0


def cmd_doctor(a):
    from .doctor import run

    return run(a.project, a.user)


# ---------- browse ----------
def cmd_sessions(a):
    con = connect()
    rows = views.session_rows(con)[: a.limit]
    if not rows:
        print("No sessions recorded yet. Install the hooks (agentbox install-hooks) and run Claude Code in that repo.")
        return 0
    for r in rows:
        state = "live" if r["live"] else ""
        req = f"{r['requirements'][0]}/{r['requirements'][1]} req" if r["requirements"] else ""
        print(
            f"{r['id'][:8]}  {_fmt(r['start'])}  {r['prompts']:>2} prompts {r['calls']:>4} calls  {req:>8}  {state:4}  "
            f"{(r['prompt'] or '')[:60]}"
        )
    return 0


def _session(con, prefix, base=None, live=False):
    sid = resolve_session(con, prefix)
    return sid, views.load_session(con, sid, base, live)


def cmd_show(a):
    con = connect()
    sid, v = _session(con, a.session)
    s = v["session"]
    print(f"session {sid}\nrepo {s.get('repo_root')}  base {s.get('head_start')}  events {len(v['events'])}")
    for t in v["turns"]:
        print(f"  prompt {t.index}: {t.prompt[:100]!r}")
    return 0


def cmd_prov(a):
    con = connect()
    sid, v = _session(con, a.session, a.base, a.live)
    if not v["session"].get("repo_root"):
        raise SystemExit("this session did not run inside a git repo, so there is no diff to attribute")
    prov = v["prov"]
    from .provenance import summarize

    sm = summarize(prov, v["turns"])
    src = v["source"] or {}
    if a.json:
        print(json.dumps({**sm, "source": src}, indent=2))
    else:
        where = "snapshot at end of session" if src.get("kind") == "snapshot" else "current working tree"
        print(
            f"{sm['added_lines']} added lines, {sm['attributed_rate'] * 100:.1f}% attributed, "
            f"{sm['unattributed']} unattributed  (from {where})"
        )
    return 0


def _run_audit(con, sid, v, retrieval, ask=None):
    ask = ask or "\n\n".join(t.prompt for t in v["turns"])
    res = audit_mod.run(v["session"]["repo_root"], ask, v["base"], retrieval)
    con.execute(
        "INSERT INTO audits(session_id,ts,auditor,base,ask,ok,result) VALUES(?,?,?,?,?,?,?)",
        (sid, time.time(), "pr-intent-audit", v["base"], ask, 1, json.dumps(res)),
    )
    return res


def cmd_audit(a):
    con = connect()
    sid, v = _session(con, a.session, a.base)
    try:
        res = _run_audit(con, sid, v, a.retrieval, Path(a.ask).read_text(encoding="utf-8") if a.ask else None)
    except audit_mod.AuditUnavailable as e:
        print(f"audit unavailable: {e}", file=sys.stderr)
        return 2
    print(json.dumps(res, indent=2))
    return 0


def cmd_check(a):
    """Audit any repo state against an ask, without a recorded session (pr-intent-audit via the adapter)."""
    try:
        res = audit_mod.run(a.repo, Path(a.ask).read_text(encoding="utf-8"), a.base, a.retrieval)
    except audit_mod.AuditUnavailable as e:
        print(f"audit unavailable: {e}", file=sys.stderr)
        return 2
    print(f"PR verdict: {res['pr_verdict']}")
    for r in res["reqs"]:
        print(f"  [{r['status']:>7}] {r['text']}" + (f"  -- {r['note'][:120]}" if r.get("note") else ""))
    return 0


def session_html(con, sid, base=None, live=False, audit_now=False, retrieval="auto", links=None):
    v = views.load_session(con, sid, base, live)
    err = None
    res = None
    if audit_now:
        try:
            res = _run_audit(con, sid, v, retrieval)
        except audit_mod.AuditUnavailable as e:
            err = f"Intent audit could not run: {e}"
    res = res or views.latest_audit(con, sid)
    data = report.build_data(
        v["session"],
        v["events"],
        v["turns"],
        v["prov"],
        v["diff"],
        res,
        err,
        source=v["source"],
        links=links,
        why=v.get("why"),
    )
    return report.render_data(data)


def cmd_report(a):
    con = connect()
    sid = resolve_session(con, a.session)
    if (
        not con.execute("SELECT repo_root FROM sessions WHERE session_id=?", (sid,)).fetchone()["repo_root"]
        and not a.base
    ):
        raise SystemExit("this session did not run inside a git repo; pass --base to compare against a commit")
    Path(a.out).write_text(session_html(con, sid, a.base, a.live, a.audit, a.retrieval), encoding="utf-8")
    print(f"wrote {a.out}")
    return 0


def cmd_serve(a):
    from .server import serve

    return serve(a.host, a.port, open_browser=not a.no_open)


def cmd_export(a):
    from .server import export

    n = export(Path(a.out))
    print(f"wrote {n} session pages and index.html to {a.out}")
    return 0


def cmd_experiment(a):
    from .experiment import run_experiment, write_report

    if a.action == "report":
        results = json.loads((Path(a.target) / "experiment.json").read_text(encoding="utf-8"))
        print(f"wrote {write_report(results, Path(a.target))}")
        return 0
    spec = json.loads(Path(a.target).read_text(encoding="utf-8"))
    if a.runs:
        spec["runs"] = a.runs
    out = Path(a.out or f"agentbox-experiment-{time.strftime('%Y%m%d-%H%M%S')}").resolve()
    overrides = dict(x.split("=", 1) for x in (a.exe or []))
    run_experiment(spec, out, overrides)
    print(f"\nResults: {out / 'experiment.md'}\nReport:  {out / 'index.html'}")
    return 0


def cmd_payloads(a):
    con = connect()
    q = (
        "SELECT event, raw FROM events "
        + ("WHERE session_id LIKE ? " if a.session else "")
        + "ORDER BY id DESC LIMIT ?"
    )
    for r in con.execute(q, ((a.session + "%", a.limit) if a.session else (a.limit,))):
        print(r["event"], r["raw"][: a.width])
    return 0


def cmd_purge(a):
    con = connect()
    if a.session:
        ids = [resolve_session(con, a.session)]
    elif a.older_than is not None:
        cut = time.time() - a.older_than * 86400
        ids = [r[0] for r in con.execute("SELECT session_id FROM sessions WHERE COALESCE(end_ts,start_ts) < ?", (cut,))]
    elif a.all:
        ids = [r[0] for r in con.execute("SELECT session_id FROM sessions")]
    else:
        raise SystemExit("say what to delete: a session id, --older-than DAYS, or --all")
    if not ids:
        print("Nothing to delete.")
        return 0
    if not a.yes:
        print(
            f"This permanently deletes {len(ids)} session(s) and everything recorded for them. Re-run with --yes to confirm."
        )
        return 1
    con.execute("BEGIN IMMEDIATE")
    for t in ("events", "snapshots", "audits", "sessions"):
        con.executemany(f"DELETE FROM {t} WHERE session_id=?", [(i,) for i in ids])
    con.execute("COMMIT")
    con.execute("VACUUM")
    print(f"Deleted {len(ids)} session(s).")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="agentbox", description="Local flight recorder for Claude Code sessions.")
    ap.add_argument("--version", action="version", version=f"agentbox {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="command")

    def add(name, f, help_):
        p = sub.add_parser(name, help=help_, description=help_)
        p.set_defaults(f=f)
        return p

    for name, f, h in (
        (
            "install-hooks",
            cmd_install,
            "Add AgentBox's hooks to a Claude Code settings file (keeps other hooks, backs the file up)",
        ),
        ("uninstall-hooks", cmd_uninstall, "Remove only AgentBox's hooks from a settings file"),
    ):
        p = add(name, f, h)
        p.add_argument("--project", help="repo whose settings to change (default: current folder)")
        p.add_argument(
            "--agent",
            choices=["claude", "codex", "gemini", "cursor"],
            default="claude",
            help="which coding agent's hook file (default: claude)",
        )
        p.add_argument("--user", action="store_true", help="change ~/.claude/settings.json instead (every repo)")
        if name == "install-hooks":
            p.add_argument("--python", help="interpreter the hook should use (default: this one)")
            p.add_argument("--command", help="exact hook command to install")
            p.add_argument(
                "--dry-run", action="store_true", help="print the resulting settings instead of writing them"
            )
            p.add_argument(
                "--http",
                action="store_true",
                help="Claude Code only: send events to a running `agentbox serve` instead of starting a process per event",
            )
            p.add_argument("--port", type=int, default=8765, help="port of `agentbox serve` for --http (default 8765)")
    p = add("doctor", cmd_doctor, "Check that recording works end to end")
    p.add_argument("--project")
    p.add_argument("--user", action="store_true")
    p = add("sessions", cmd_sessions, "List recorded sessions")
    p.add_argument("--limit", type=int, default=20)
    p = add("show", cmd_show, "Show a session's prompts")
    p.add_argument("session")
    p = add("provenance", cmd_prov, "Which recorded call wrote each added line")
    p.add_argument("session")
    p.add_argument("--base")
    p.add_argument("--json", action="store_true")
    p.add_argument(
        "--live", action="store_true", help="use the working tree now instead of the end-of-session snapshot"
    )
    p = add("audit", cmd_audit, "Check a session against its prompts with PR Intent Audit")
    p.add_argument("session")
    p.add_argument("--ask")
    p.add_argument("--base")
    p.add_argument("--retrieval", default="auto")
    p = add("check", cmd_check, "Check any repo state against a list of requirements")
    p.add_argument("--repo", default=".")
    p.add_argument("--base", default="HEAD")
    p.add_argument("--ask", required=True)
    p.add_argument("--retrieval", default="auto")
    p = add("report", cmd_report, "Write one session's interactive HTML report")
    p.add_argument("session", help="id prefix, or 'last'")
    p.add_argument("--base")
    p.add_argument("--out", default="agentbox-report.html")
    p.add_argument("--live", action="store_true")
    p.add_argument("--audit", action="store_true", help="run the intent audit first")
    p.add_argument("--retrieval", default="auto")
    p = add("serve", cmd_serve, "Open the local dashboard of all sessions (live while a session runs)")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-open", action="store_true", help="do not open a browser")
    p = add("export", cmd_export, "Write the dashboard and every session report as static HTML")
    p.add_argument("--out", default="agentbox-site")
    p = add(
        "experiment",
        cmd_experiment,
        "Run a task many times per variant (model, flags, prompt) and compare with statistics",
    )
    p.add_argument(
        "action", choices=["run", "report"], help="run SPEC.json, or rebuild the report of an experiment folder"
    )
    p.add_argument("target", help="spec file (run) or experiment folder (report)")
    p.add_argument("--out", help="output folder (default: agentbox-experiment-<time>)")
    p.add_argument("--runs", type=int, help="override runs per variant")
    p.add_argument("--exe", action="append", metavar="VARIANT=PATH", help="use this agent executable for a variant")
    p = add("payloads", cmd_payloads, "Print raw (redacted) hook events")
    p.add_argument("--session")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--width", type=int, default=400)
    p = add("purge", cmd_purge, "Delete recorded sessions")
    p.add_argument("session", nargs="?")
    p.add_argument("--older-than", type=float, metavar="DAYS")
    p.add_argument("--all", action="store_true")
    p.add_argument("--yes", action="store_true")
    a = ap.parse_args(argv)
    try:
        return a.f(a)
    except KeyError as e:
        print(e.args[0], file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
