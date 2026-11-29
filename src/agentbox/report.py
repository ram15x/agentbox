"""Static, self-contained HTML report. Everything from the session is HTML-escaped."""
from __future__ import annotations
import html
import time

E = html.escape

CSS = ("body{font:14px/1.5 system-ui,sans-serif;max-width:980px;margin:2rem auto;padding:0 1rem;color:#1b1f24}"
       "h1,h2{margin:1.2em 0 .4em}table{border-collapse:collapse;width:100%}td,th{border:1px solid #d0d7de;padding:4px 8px;"
       "text-align:left;vertical-align:top}th{background:#f6f8fa}code,pre{background:#f6f8fa;padding:1px 4px;border-radius:4px}"
       "pre{padding:8px;overflow:auto}.warn{background:#fff8c5;border:1px solid #d4a72c;padding:8px;border-radius:6px}"
       ".un{color:#9a6700}.muted{color:#656d76}")


def render(session: dict, turns, summary: dict, prov, audit: dict | None, audit_error: str | None, tool_counts: dict) -> str:
    fmt = lambda t: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)) if t else "-"
    o = [f"<!doctype html><meta charset=utf-8><title>AgentBox {E(session['session_id'][:8])}</title><style>{CSS}</style>",
         f"<h1>AgentBox session {E(session['session_id'][:8])}</h1>",
         f"<p class=muted>repo {E(str(session.get('repo_root') or session.get('cwd')))} · {fmt(session.get('start_ts'))} → {fmt(session.get('end_ts'))}"
         f" · base <code>{E(str(session.get('head_start') or '?')[:10])}</code></p>"]
    if not session.get("start_known"):
        o.append("<p class=warn>Recording began mid-session: the base commit is the state when the first event arrived, "
                 "so earlier edits may be missing from provenance.</p>")
    if session.get("dirty_start"):
        o.append("<p class=warn>The working tree was already dirty at session start; pre-existing changes show up as unattributed.</p>")
    o.append("<h2>Prompts</h2><ol>" + "".join(f"<li>{E(t.prompt[:600])}</li>" for t in turns) + "</ol>")
    o.append("<h2>Tool calls</h2><table><tr><th>tool</th><th>count</th></tr>" +
             "".join(f"<tr><td>{E(k)}</td><td>{v}</td></tr>" for k, v in sorted(tool_counts.items())) + "</table>")
    o.append(f"<h2>Provenance</h2><p>{summary['added_lines']} added lines in the net diff; "
             f"<b>{summary['attributed_rate']*100:.1f}%</b> attributed to a recorded edit, "
             f"<span class=un>{summary['unattributed']} unattributed</span>.</p>")
    o.append("<table><tr><th>file</th><th>added</th><th>unattributed</th></tr>" +
             "".join(f"<tr><td>{E(f)}</td><td>{v['added']}</td><td>{v['unattributed']}</td></tr>"
                     for f, v in sorted(summary["per_file"].items())) + "</table>")
    o.append("<pre>" + "".join(
        f"{E(x.path)}:{x.line} [{('turn %s %s' % (x.turn, x.tool)) if x.event_id else 'unattributed'}] {E(x.text)}\n"
        for x in prov.lines[:400]) + "</pre>")
    o.append("<h2>Intent audit</h2>")
    if audit:
        o.append(f"<p>PR verdict: <b>{E(str(audit['pr_verdict']))}</b> · scope creep: {E(str(audit['creep']))}</p>"
                 "<table><tr><th>requirement</th><th>status</th><th>score</th></tr>" +
                 "".join(f"<tr><td>{E(str(r['text']))}</td><td>{E(str(r['status']))}</td><td>{r['score']:.2f}</td></tr>"
                         for r in audit["reqs"]) + "</table>")
    else:
        o.append(f"<p class=muted>Not run: {E(audit_error or 'no audit requested')}</p>")
    return "\n".join(o)
