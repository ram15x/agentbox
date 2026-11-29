"""Replay captures/raw.jsonl (real hook payloads) through AgentBox provenance and print the result.
Usage: python tools/validate_capture.py RAW.jsonl REPO_PATH BASE_REF [WINDOWS_ROOT_PREFIX]
REPO_PATH is where git can run; WINDOWS_ROOT_PREFIX is the path as written in the payloads (for relative paths)."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agentbox import gitmeta, provenance, replay

raw, repo, base = sys.argv[1:4]
root = sys.argv[4] if len(sys.argv) > 4 else repo
events = []
for i, line in enumerate(open(raw, encoding="utf-8"), 1):
    d = json.loads(line)
    p = d["payload"]
    events.append(
        {
            "id": i,
            "event": p.get("hook_event_name"),
            "tool_name": p.get("tool_name"),
            "tool_use_id": p.get("tool_use_id"),
            "p": p,
        }
    )
turns, inserts = provenance.turns_and_inserts(events, root)
diff = gitmeta.net_diff(repo, base)
if len(sys.argv) > 5 and sys.argv[5] == "v1":
    prov = provenance.attribute(diff, inserts)
else:
    prov = replay.attribute_replay(repo, base, events, diff, root)
print("turns:", [t.prompt[:50] for t in turns])
for x in prov.lines:
    src = f"turn{x.turn} {x.tool}" if x.event_id else "UNATTRIBUTED"
    print(f"{x.path}:{x.line:<3} [{src}] {x.text}")
print(
    provenance.summarize(prov, turns)["attributed_rate"],
    "attributed;",
    prov.unattributed,
    "of",
    prov.total,
    "lines unattributed",
)
