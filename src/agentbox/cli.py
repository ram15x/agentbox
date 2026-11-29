from __future__ import annotations
import argparse
import json
import sys
import time
from pathlib import Path

from . import audit as audit_mod
from . import gitmeta, provenance, replay, report
from .store import connect, resolve_session

HOOK_EVENTS = ["SessionStart", "SessionEnd", "UserPromptSubmit", "PostToolUse", "PostToolUseFailure", "Stop"]


def hooks_config(python: str = "python") -> dict:
    cmd = f'"{python}" -m agentbox hook'
    return {"hooks": {e: [{"hooks": [{"type": "command", "command": cmd}]}] if e in ("SessionStart", "SessionEnd", "UserPromptSubmit", "Stop")
                      else [{"matcher": "*", "hooks": [{"type": "command", "command": cmd}]}] for e in HOOK_EVENTS}}


def cmd_install(a):
    cfg = hooks_config(a.python)
    if not a.project:
        print(json.dumps(cfg, indent=2))
        print("\n# Merge the \"hooks\" object into <repo>/.claude/settings.json (or use --project <repo>).", file=sys.stderr)
        return 0
    target = Path(a.project) / ".claude" / "settings.json"
    cur = json.loads(target.read_text(encoding="utf-8")) if target.exists() else {}
    if cur.get("hooks"):
        print(f"{target} already has hooks; not touching it. Merge this by hand:\n{json.dumps(cfg, indent=2)}")
        return 1
    cur["hooks"] = cfg["hooks"]
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(cur, indent=2), encoding="utf-8")
    print(f"wrote hooks to {target}")
    return 0


def cmd_sessions(a):
    con = connect()
    for r in con.execute("SELECT s.*, (SELECT COUNT(*) FROM events e WHERE e.session_id=s.session_id) n FROM sessions s ORDER BY start_ts DESC LIMIT ?", (a.limit,)):
        print(f"{r['session_id'][:8]}  {time.strftime('%Y-%m-%d %H:%M', time.localtime(r['start_ts']))}  {r['n']:>4} events  {r['repo_root'] or r['cwd']}")
    return 0


def _load(con, prefix):
    sid = resolve_session(con, prefix)
    s = dict(con.execute("SELECT * FROM sessions WHERE session_id=?", (sid,)).fetchone())
    ev = provenance.load_events(con, sid)
    turns, inserts = provenance.turns_and_inserts(ev, s.get("repo_root"))
    return sid, s, ev, turns, inserts


def _prov(s, ev, base=None):
    repo = s.get("repo_root")
    if not repo:
        raise SystemExit("session was not inside a git repo; no diff to attribute")
    b = base or s.get("head_start")
    if not b:
        raise SystemExit("no base commit recorded for this session; pass --base")
    return replay.attribute_replay(repo, b, ev, gitmeta.net_diff(repo, b), repo), b


def cmd_show(a):
    con = connect()
    sid, s, ev, turns, inserts = _load(con, a.session)
    print(f"session {sid}\nrepo {s.get('repo_root')}  base {s.get('head_start')}  events {len(ev)}")
    for t in turns:
        print(f"  turn {t.index}: {t.prompt[:100]!r}")
    return 0


def cmd_prov(a):
    con = connect()
    sid, s, ev, turns, inserts = _load(con, a.session)
    prov, b = _prov(s, ev, a.base)
    sm = provenance.summarize(prov, turns)
    print(json.dumps(sm, indent=2) if a.json else
          f"{sm['added_lines']} added lines, {sm['attributed_rate']*100:.1f}% attributed, {sm['unattributed']} unattributed")
    return 0


def cmd_audit(a):
    con = connect()
    sid, s, ev, turns, inserts = _load(con, a.session)
    ask = Path(a.ask).read_text(encoding="utf-8") if a.ask else "\n\n".join(t.prompt for t in turns)
    try:
        res = audit_mod.run(s["repo_root"], ask, a.base or s["head_start"], a.retrieval)
    except audit_mod.AuditUnavailable as e:
        print(f"audit unavailable: {e}", file=sys.stderr)
        return 2
    with con:
        con.execute("INSERT INTO audits(session_id,ts,auditor,base,ask,ok,result) VALUES(?,?,?,?,?,?,?)",
                    (sid, time.time(), "pr-intent-audit", a.base or s["head_start"], ask, 1, json.dumps(res)))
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
        print(f"  [{r['status']:>7}] {r['text']}" + (f"  -- {r['note'][:120]}" if r.get('note') else ""))
    return 0


def cmd_report(a):
    con = connect()
    sid, s, ev, turns, inserts = _load(con, a.session)
    base = a.base or s.get("head_start")
    if not s.get("repo_root") or not base:
        raise SystemExit("session has no git repo or base commit; pass --base")
    diff = gitmeta.net_diff(s["repo_root"], base)
    prov = replay.attribute_replay(s["repo_root"], base, ev, diff, s["repo_root"])
    res, err = None, None
    if a.audit:
        ask = "\n\n".join(t.prompt for t in turns)
        try:
            res = audit_mod.run(s["repo_root"], ask, base, a.retrieval)
            with con:
                con.execute("INSERT INTO audits(session_id,ts,auditor,base,ask,ok,result) VALUES(?,?,?,?,?,?,?)",
                            (sid, time.time(), "pr-intent-audit", base, ask, 1, json.dumps(res)))
        except audit_mod.AuditUnavailable as e:
            err = f"Intent audit could not run: {e}"
    if res is None:
        row = con.execute("SELECT result FROM audits WHERE session_id=? AND ok=1 ORDER BY id DESC LIMIT 1", (sid,)).fetchone()
        if row:
            res = json.loads(row["result"])
    data = report.build_data(s, ev, turns, prov, diff, res, err)
    Path(a.out).write_text(report.render_data(data), encoding="utf-8")
    print(f"wrote {a.out}")
    return 0


def cmd_payloads(a):
    con = connect()
    q = "SELECT event, raw FROM events " + ("WHERE session_id LIKE ? " if a.session else "") + "ORDER BY id DESC LIMIT ?"
    for r in con.execute(q, ((a.session + "%", a.limit) if a.session else (a.limit,))):
        print(r["event"], r["raw"][:a.width])
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="agentbox")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("install-hooks"); p.add_argument("--project"); p.add_argument("--python", default="python"); p.set_defaults(f=cmd_install)
    p = sub.add_parser("sessions"); p.add_argument("--limit", type=int, default=20); p.set_defaults(f=cmd_sessions)
    p = sub.add_parser("show"); p.add_argument("session"); p.set_defaults(f=cmd_show)
    p = sub.add_parser("provenance"); p.add_argument("session"); p.add_argument("--base"); p.add_argument("--json", action="store_true"); p.set_defaults(f=cmd_prov)
    p = sub.add_parser("audit"); p.add_argument("session"); p.add_argument("--ask"); p.add_argument("--base"); p.add_argument("--retrieval", default="auto"); p.set_defaults(f=cmd_audit)
    p = sub.add_parser("check"); p.add_argument("--repo", default="."); p.add_argument("--base", default="HEAD"); p.add_argument("--ask", required=True); p.add_argument("--retrieval", default="auto"); p.set_defaults(f=cmd_check)
    p = sub.add_parser("report"); p.add_argument("session"); p.add_argument("--base"); p.add_argument("--out", default="agentbox-report.html"); p.add_argument("--audit", action="store_true", help="run the intent audit first"); p.add_argument("--retrieval", default="auto"); p.set_defaults(f=cmd_report)
    p = sub.add_parser("payloads"); p.add_argument("--session"); p.add_argument("--limit", type=int, default=20); p.add_argument("--width", type=int, default=400); p.set_defaults(f=cmd_payloads)
    a = ap.parse_args(argv)
    try:
        return a.f(a)
    except KeyError as e:
        print(e.args[0], file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
