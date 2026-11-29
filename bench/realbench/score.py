"""Score AgentBox's provenance against git-blame ground truth from the shadow repos.

    python bench/realbench/score.py OUT_DIR

Per session: AgentBox's answer comes from its end-of-session snapshot (views.load_session). The truth
is `git blame` at the shadow commit made by that session's last Stop hook: each line's last change
is a commit made right after one tool call (owner = that call), before a prompt (owner = outside the
agent), or the base. Lines are compared by position and checked to have identical text.

Outcomes per added non-blank line:
  correct      AgentBox names the same tool call as the truth, or both say "not this session's tools"
  wrong_call   both name a call, but different ones
  missed       truth names a call of this session, AgentBox says unattributed
  false_claim  truth says outside/other session, AgentBox names a call
  truth_base   blame says the line is unchanged since base (a move git's diff saw as add): excluded
  misaligned   line text differs between the two views: excluded (should not happen)
"""

from __future__ import annotations

import json
import math
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "src"))
from agentbox import views  # noqa: E402
from agentbox.store import connect  # noqa: E402


def wilson(k, n, z=1.96):
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def sg(repo, *a):
    return subprocess.run(
        ["git", f"--git-dir={repo / '.git-truth'}", f"--work-tree={repo}", *a],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def commits(repo):
    out = {}
    r = sg(repo, "log", "--format=%H%x00%B%x01")
    for block in r.stdout.split("\x01"):
        if "\x00" in block:
            sha, msg = block.strip().split("\x00", 1)
            try:
                out[sha.strip()] = json.loads(msg.strip())
            except ValueError:
                out[sha.strip()] = {"kind": "unknown"}
    return out


def blame(repo, rev, path):
    r = sg(repo, "blame", "--porcelain", rev, "--", path)
    lines, sha, final = {}, None, None
    for ln in r.stdout.splitlines():
        if ln.startswith("\t"):
            lines[final] = (sha, ln[1:])
        else:
            parts = ln.split(" ")
            if len(parts) >= 3 and len(parts[0]) == 40:
                sha, final = parts[0], int(parts[2])
    return lines


def score_session(con, sid, repo, cmap):
    v = views.load_session(con, sid)
    stops = [(m.get("ts", 0), sha) for sha, m in cmap.items() if m.get("session") == sid and m.get("kind") == "stop"]
    if not stops:
        return None, "no Stop commit in the truth history"
    rev = max(stops)[1]
    call_of_event = {e["id"]: e["tool_use_id"] for e in v["events"]}
    tool_of_call = {e["tool_use_id"]: e["tool_name"] for e in v["events"] if e["tool_use_id"]}
    res = Counter()
    by_tool = defaultdict(Counter)
    detail = []
    cache = {}
    for x in v["prov"].lines:
        if x.path not in cache:
            cache[x.path] = blame(repo, rev, x.path)
        b = cache[x.path].get(x.line)
        if not b or b[1] != x.text:
            res["misaligned"] += 1
            continue
        m = cmap.get(b[0], {"kind": "unknown"})
        if m.get("kind") == "base":
            res["truth_base"] += 1
            continue
        truth = m.get("tool_use_id") if (m.get("kind") == "tool" and m.get("session") == sid) else None
        got = call_of_event.get(x.event_id) if x.event_id else None
        if truth == got:
            o = "correct"
        elif truth and got:
            o = "wrong_call"
        elif truth:
            o = "missed"
        else:
            o = "false_claim"
        res[o] += 1
        tk = (
            (m.get("tool") or "?")
            if truth
            else ("outside agent" if m.get("kind") in ("external", "start") else "other")
        )
        by_tool[tk][o] += 1
        if o != "correct":
            detail.append(
                {
                    "file": x.path,
                    "line": x.line,
                    "text": x.text[:100],
                    "outcome": o,
                    "truth": tk,
                    "agentbox": tool_of_call.get(got) if got else None,
                }
            )
    return {
        "counts": dict(res),
        "by_tool": {k: dict(c) for k, c in by_tool.items()},
        "errors": detail[:40],
        "source": v["source"],
    }, None


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    out = Path(argv[0] if argv else HERE.parents[2] / "agentbox-realbench").resolve()
    con = connect(out / "store")
    rows = {}
    total, tools, sess_ok, sess_n = Counter(), defaultdict(Counter), 0, 0
    for repo in sorted((out / "repos").glob("*")):
        if not (repo / ".git-truth").is_dir():
            continue
        cmap = commits(repo)
        sids = [
            r["session_id"]
            for r in con.execute("SELECT session_id, cwd, repo_root FROM sessions")
            if Path(r["repo_root"] or r["cwd"] or "/nonexistent").resolve() == repo.resolve()
        ]
        rows[repo.name] = {"sessions": []}
        for sid in sids:
            r, why = score_session(con, sid, repo, cmap)
            if r is None:
                rows[repo.name]["sessions"].append({"session": sid, "skipped": why})
                continue
            rows[repo.name]["sessions"].append({"session": sid, **r})
            c = Counter(r["counts"])
            total.update(c)
            for k, cc in r["by_tool"].items():
                tools[k].update(cc)
            scored = sum(c[k] for k in ("correct", "wrong_call", "missed", "false_claim"))
            if scored:
                sess_n += 1
                sess_ok += int(c["correct"] == scored)
    n = sum(total[k] for k in ("correct", "wrong_call", "missed", "false_claim"))
    lo, hi = wilson(total["correct"], n)
    slo, shi = wilson(sess_ok, sess_n)
    md = [
        "# Real-session benchmark",
        "",
        "Claude Code sessions on practice repos. Ground truth: git blame over a shadow repository committed by a "
        "separate hook after every tool call and before every prompt (`bench/realbench/truth_hook.py`). "
        "Lines in one session are correlated, so the session-level figure is the more honest one.",
        "",
        f"**Lines:** {total['correct']}/{n} correct = {total['correct'] / max(n, 1):.1%} (95% CI {lo:.1%} to {hi:.1%})  ",
        f"**Sessions fully correct:** {sess_ok}/{sess_n} (95% CI {slo:.0%} to {shi:.0%})  ",
        f"Excluded: {total['truth_base']} lines blame traces to the base (moved lines), {total['misaligned']} misaligned.",
        "",
        "| who really wrote the line | lines | correct | wrong call | missed | false claim |",
        "|---|---|---|---|---|---|",
    ]
    for k in sorted(tools):
        c = tools[k]
        md.append(
            f"| {k} | {sum(c.values())} | {c['correct']} | {c['wrong_call']} | {c['missed']} | {c['false_claim']} |"
        )
    md += ["", "| scenario | sessions | lines | correct | not correct |", "|---|---|---|---|---|"]
    for name, r in rows.items():
        cc = Counter()
        for s in r["sessions"]:
            cc.update(s.get("counts", {}))
        m = sum(cc[k] for k in ("correct", "wrong_call", "missed", "false_claim"))
        skipped = [s["skipped"] for s in r["sessions"] if "skipped" in s]
        md.append(
            f"| {name} | {len(r['sessions'])} | {m} | {cc['correct']} | {m - cc['correct']}"
            + (f" (skipped: {skipped[0]})" if skipped else "")
            + " |"
        )
    errs = [dict(e, scenario=name) for name, r in rows.items() for s in r["sessions"] for e in s.get("errors", [])]
    if errs:
        md += [
            "",
            "## Lines AgentBox got wrong",
            "",
            "| scenario | file:line | truth | AgentBox said | outcome | text |",
            "|---|---|---|---|---|---|",
        ]
        for e in errs[:60]:
            md.append(
                f"| {e['scenario']} | {e['file']}:{e['line']} | {e['truth']} | {e['agentbox'] or 'unattributed'} | "
                f"{e['outcome']} | `{e['text'].replace('|', '/')}` |"
            )
    (out / "results.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    (out / "results.json").write_text(
        json.dumps(
            {
                "total": dict(total),
                "by_tool": {k: dict(v) for k, v in tools.items()},
                "sessions_ok": sess_ok,
                "sessions": sess_n,
                "scenarios": rows,
            },
            indent=1,
            default=str,
        ),
        encoding="utf-8",
    )
    print("\n".join(md[:9]))
    print(f"\nFull results: {out / 'results.md'}")


if __name__ == "__main__":
    main()
