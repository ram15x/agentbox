"""Summarise captures/raw.jsonl: events seen, the field names each event carried, and (with --examples) one redacted-length sample.
Usage: python tools/summarize_captures.py [path] [--examples]"""

import collections
import json
import sys
from pathlib import Path

path = Path(
    next(
        (a for a in sys.argv[1:] if not a.startswith("--")), Path(__file__).resolve().parents[1] / "captures/raw.jsonl"
    )
)
rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
by = collections.defaultdict(list)
for r in rows:
    p = r["payload"] if isinstance(r["payload"], dict) else {}
    by[(p.get("hook_event_name", "?"), p.get("tool_name", ""))].append(r)
print(
    f"{len(rows)} events in {path}; sessions: {len({(r['payload'] or {}).get('session_id') for r in rows if isinstance(r['payload'], dict)})}"
)
ms = sorted(r["capture_ms"] for r in rows)
print(f"capture time ms: median {ms[len(ms) // 2]} max {ms[-1]}" if ms else "")
for (ev, tool), rs in sorted(by.items()):
    keys = collections.Counter(k for r in rs if isinstance(r["payload"], dict) for k in r["payload"])
    print(
        f"\n{ev} {tool}  x{len(rs)}\n  fields: "
        + ", ".join(f"{k}({n})" if n != len(rs) else k for k, n in keys.items())
    )
    for sub in ("tool_input", "tool_response"):
        sk = collections.Counter(
            k
            for r in rs
            if isinstance(r["payload"], dict) and isinstance(r["payload"].get(sub), dict)
            for k in r["payload"][sub]
        )
        if sk:
            print(f"  {sub}: " + ", ".join(sk))
        elif any(isinstance(r["payload"], dict) and sub in r["payload"] for r in rs):
            print(
                f"  {sub}: (not an object) e.g. {type(next(r['payload'][sub] for r in rs if isinstance(r['payload'], dict) and sub in r['payload'])).__name__}"
            )
    if "--examples" in sys.argv:

        def cut(v):
            return (
                {
                    k: (
                        cut(x)
                        if isinstance(x, (dict, list))
                        else (x[:80] + f"…[{len(x)} chars]" if isinstance(x, str) and len(x) > 80 else x)
                    )
                    for k, x in v.items()
                }
                if isinstance(v, dict)
                else ([cut(x) if isinstance(x, (dict, list)) else x for x in v[:3]] if isinstance(v, list) else v)
            )

        print("  example:", json.dumps(cut(rs[0]["payload"]), ensure_ascii=False)[:900])
