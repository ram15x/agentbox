"""A small real experiment: Claude Code with two models on the same task, judged by a hidden check.

    python bench/realbench/experiment_models.py [--runs 3] [--models sonnet haiku] [--out DIR]

The check script lives outside the repo, so the agent cannot see or change it. It verifies that
Inventory.sell rejects n <= 0 and over-selling with ValueError, and still sells correctly.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(HERE))
from run import TEMPLATE  # noqa: E402

from agentbox.experiment import run_experiment  # noqa: E402

CHECK = r"""
import sys
sys.path.insert(0, ".")
from inventory import Inventory, Item
def fresh():
    inv = Inventory(); inv.add(Item("A1", "bolt", 10, 0.5)); return inv
for bad in (0, -1):
    try:
        fresh().sell("A1", bad); sys.exit("sell accepted n=%r" % bad)
    except ValueError:
        pass
try:
    fresh().sell("A1", 11); sys.exit("sell accepted more than the stock")
except ValueError:
    pass
inv = fresh()
assert inv.sell("A1", 4) == 2.0 and inv.items["A1"].qty == 6, "normal sell broke"
print("ok")
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--models", nargs="+", default=["sonnet", "haiku"])
    ap.add_argument("--out", default=str(ROOT.parent / f"agentbox-experiment-{time.strftime('%Y%m%d-%H%M%S')}"))
    a = ap.parse_args()
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    repo = out / "practice-repo"
    repo.mkdir()
    for n, t in TEMPLATE.items():
        (repo / n).write_text(t, encoding="utf-8")
    for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=x", "-c", "user.email=x@x", "commit", "-qm", "base"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
    check = out / "check_sell.py"
    check.write_text(CHECK, encoding="utf-8")
    spec = {
        "name": f"Claude Code model comparison: {' vs '.join(a.models)}",
        "repo": str(repo),
        "task": "Add input validation to Inventory.sell in inventory.py: raise ValueError if n <= 0 or if there is "
        "not enough stock. Keep the existing behaviour otherwise, and add tests.",
        "check": f'"{sys.executable}" "{check}"',
        "runs": a.runs,
        "timeout": 600,
        "variants": [{"name": m, "agent": "claude", "args": ["--model", m]} for m in a.models],
    }
    (out / "spec.json").write_text(json.dumps(spec, indent=2), encoding="utf-8")
    run_experiment(spec, out)
    print(f"\nResults: {out / 'experiment.md'}\nReport:  {out / 'index.html'}")


if __name__ == "__main__":
    main()
