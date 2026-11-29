"""Real-session accuracy benchmark: runs Claude Code on fresh practice repos and scores AgentBox.

    python bench/realbench/run.py [--out DIR] [--only NAME ...] [--timeout 600]

For each scenario it creates a small practice repo, installs two hooks (AgentBox's collector, and
`truth_hook.py`, which commits every state into a shadow repo for ground truth), runs one or more
`claude -p` prompts, and between prompts may make "outside" edits (a person, a formatter). Then
`score.py` compares AgentBox's line provenance with git blame over the shadow history.

Uses your Claude Code login and usage. Each scenario runs in its own throwaway folder under --out;
nothing else on the machine is touched. AgentBox records into --out/store, not your normal store.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TOOLS = "Bash,Read,Edit,Write,MultiEdit,Glob,Grep"

TEMPLATE = {
    "inventory.py": '''"""A tiny inventory model used as a practice repo."""


class Item:
    def __init__(self, sku, name, qty=0, price=0.0):
        self.sku = sku
        self.name = name
        self.qty = qty
        self.price = price

    def value(self):
        return self.qty * self.price


class Inventory:
    def __init__(self):
        self.items = {}

    def add(self, item):
        if item.sku in self.items:
            raise ValueError("duplicate sku")
        self.items[item.sku] = item

    def remove(self, sku):
        del self.items[sku]

    def restock(self, sku, n):
        self.items[sku].qty += n

    def sell(self, sku, n):
        item = self.items[sku]
        item.qty -= n
        return n * item.price

    def total_value(self):
        total = 0
        for item in self.items.values():
            total += item.value()
        return total
''',
    "report.py": """from inventory import Inventory


def low_stock(inv, threshold=5):
    out = []
    for item in inv.items.values():
        if item.qty < threshold:
            out.append(item.sku)
    return out


def summary(inv):
    lines = []
    for item in inv.items.values():
        lines.append(f"{item.sku}: {item.name} x{item.qty}")
    return "\\n".join(lines)
""",
    "test_inventory.py": """from inventory import Inventory, Item


def make():
    inv = Inventory()
    inv.add(Item("A1", "bolt", 10, 0.5))
    inv.add(Item("B2", "nut", 3, 0.2))
    return inv


def test_total_value():
    assert make().total_value() == 10 * 0.5 + 3 * 0.2


def test_sell_reduces_qty():
    inv = make()
    inv.sell("A1", 4)
    assert inv.items["A1"].qty == 6
""",
    "README.md": "# inventory\n\nA practice repository for AgentBox's real-session benchmark.\n",
    ".gitignore": "__pycache__/\n.pytest_cache/\n.git-truth/\n*.pyc\n",
}


def human_edit(repo: Path):
    """A person edits two lines between prompts (outside any agent tool)."""
    f = repo / "inventory.py"
    s = f.read_text(encoding="utf-8")
    s = s.replace("        self.items = {}", "        self.items = {}  # sku -> Item", 1)
    s += "\n\n# TODO(owner): persist inventory to disk\n"
    f.write_text(s, encoding="utf-8")


def formatter(repo: Path):
    """A formatter rewrites quotes and spacing in every Python file (outside any agent tool)."""
    for f in repo.glob("*.py"):
        s = f.read_text(encoding="utf-8")
        f.write_text(
            s.replace('"duplicate sku"', "'duplicate sku'").replace("total = 0", "total = 0.0"), encoding="utf-8"
        )


# name, [prompt | callable(repo)] in order; a callable is an outside edit between prompts
SCENARIOS = [
    (
        "add_method",
        [
            "Add a method `count()` to Inventory in inventory.py that returns the total quantity "
            "of all items, and add a test for it in test_inventory.py."
        ],
    ),
    (
        "rename_across_files",
        ["Rename the method `total_value` to `stock_value` everywhere in this repo (definition, callers and tests)."],
    ),
    (
        "new_module",
        [
            "Create a new file pricing.py with functions apply_discount(price, pct) and "
            "bulk_price(price, qty) (10% off for qty >= 100), plus test_pricing.py with tests."
        ],
    ),
    (
        "sed_edit",
        [
            "Using a single `sed -i` shell command (not the Edit tool), rename the parameter `n` to "
            "`amount` in the restock and sell methods of inventory.py. Then show the changed lines."
        ],
    ),
    (
        "heredoc_write",
        [
            "Using a bash heredoc (cat > file <<'EOF'), create csv_io.py with functions "
            "load_csv(path) and save_csv(inv, path) for the Inventory class. Do not use the Write tool."
        ],
    ),
    (
        "docstrings",
        [
            "Add a one-line docstring to every method in inventory.py and every function in report.py "
            "that does not have one."
        ],
    ),
    (
        "human_between",
        [
            "Add input validation to Inventory.sell: raise ValueError if n <= 0 or if there is not enough stock.",
            human_edit,
            "Now add tests for the validation you added to sell.",
        ],
    ),
    (
        "revert",
        [
            "Add a print() debug line at the start of every method of Inventory in inventory.py.",
            "Remove the debug print lines you added to restock and sell, keep the others.",
        ],
    ),
    (
        "formatter_between",
        [
            "Add a method `find_by_name(name)` to Inventory that returns the first item with that name or None.",
            formatter,
            "Add a test for find_by_name in test_inventory.py.",
        ],
    ),
    (
        "boilerplate",
        [
            "Add five placeholder methods to Inventory named export_json, export_xml, import_json, "
            "import_xml and validate. Each must contain only a docstring and `pass`."
        ],
    ),
    (
        "multi_file",
        [
            "Make three independent changes: in report.py change the default threshold of low_stock to 10; "
            "in README.md add a 'Usage' section with a short example; in test_inventory.py add a test "
            "for Inventory.remove."
        ],
    ),
    (
        "fix_and_refactor",
        [
            "Refactor Inventory.total_value to use sum() with a generator expression, refactor "
            "report.summary to use a list comprehension, and make sure the tests still pass."
        ],
    ),
]


def find_claude() -> str:
    c = shutil.which("claude")
    if c:
        return c
    for p in (Path.home() / ".local" / "bin" / "claude.exe", Path.home() / ".local" / "bin" / "claude"):
        if p.exists():
            return str(p)
    raise SystemExit("Claude Code (claude) was not found on PATH or in ~/.local/bin")


def git(repo, *a):
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=bench", "-c", "user.email=bench@local", *a],
        capture_output=True,
        text=True,
        check=True,
    )


def make_repo(repo: Path):
    py = sys.executable
    hook_ab = f'"{py}" "{(ROOT / "tools" / "hook.py").as_posix()}"'
    hook_truth = f'"{py}" "{(HERE / "truth_hook.py").as_posix()}"'
    repo.mkdir(parents=True)
    for name, text in TEMPLATE.items():
        (repo / name).write_text(text, encoding="utf-8")
    events = [
        "SessionStart",
        "SessionEnd",
        "UserPromptSubmit",
        "PostToolUse",
        "PostToolUseFailure",
        "Stop",
        "SubagentStop",
    ]
    hooks = {}
    for ev in events:
        hs = [{"type": "command", "command": hook_ab, "timeout": 20}]
        if ev in ("SessionStart", "UserPromptSubmit", "PostToolUse", "PostToolUseFailure", "Stop"):
            hs.append({"type": "command", "command": hook_truth, "timeout": 60})
        hooks[ev] = [{"matcher": "*", "hooks": hs}] if ev.startswith("PostToolUse") else [{"hooks": hs}]
    (repo / ".claude").mkdir()
    (repo / ".claude" / "settings.json").write_text(json.dumps({"hooks": hooks}, indent=2), encoding="utf-8")
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    shadow = repo / ".git-truth"
    subprocess.run(["git", f"--git-dir={shadow}", f"--work-tree={repo}", "init", "-q"], check=True, capture_output=True)
    subprocess.run(
        [
            "git",
            f"--git-dir={shadow}",
            f"--work-tree={repo}",
            "-c",
            "user.name=truth",
            "-c",
            "user.email=truth@local",
            "add",
            "-A",
        ],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [
            "git",
            f"--git-dir={shadow}",
            f"--work-tree={repo}",
            "-c",
            "user.name=truth",
            "-c",
            "user.email=truth@local",
            "commit",
            "-qm",
            json.dumps({"kind": "base"}),
        ],
        check=True,
        capture_output=True,
    )


def run_scenario(name, steps, out: Path, claude: str, timeout: int, store: Path):
    repo = out / "repos" / name
    if repo.exists():
        shutil.rmtree(repo)
    make_repo(repo)
    env = {**os.environ, "AGENTBOX_HOME": str(store)}
    log = []
    first = True
    for step in steps:
        if callable(step):
            step(repo)
            log.append({"outside_edit": step.__name__})
            continue
        cmd = ([sys.executable, claude] if claude.endswith(".py") else [claude]) + ["-p", step, "--allowedTools", TOOLS]
        if not first:
            cmd.insert(len(cmd) - 4, "--continue")
        t = time.time()
        try:
            r = subprocess.run(
                cmd,
                cwd=str(repo),
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout,
                encoding="utf-8",
                errors="replace",
            )
            log.append(
                {
                    "prompt": step,
                    "exit": r.returncode,
                    "seconds": round(time.time() - t, 1),
                    "reply": r.stdout[-1500:],
                    "stderr": r.stderr[-800:],
                }
            )
        except subprocess.TimeoutExpired:
            log.append({"prompt": step, "exit": "timeout", "seconds": timeout})
        first = False
    (repo.parent / f"{name}.log.json").write_text(json.dumps(log, indent=2), encoding="utf-8")
    return log


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT.parent / "agentbox-realbench"))
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--claude", help="path to the claude executable (default: found on PATH)")
    a = ap.parse_args()
    out = Path(a.out).resolve()
    if out.exists() and any(out.iterdir()) and not a.only:
        prev = out.with_name(out.name + "-" + time.strftime("%Y%m%d-%H%M%S"))
        out.rename(prev)  # keep the previous run's results for comparison; start clean
        print(f"Previous run moved to {prev}")
    store = out / "store"
    store.mkdir(parents=True, exist_ok=True)
    claude = str(Path(a.claude).resolve()) if a.claude else find_claude()
    todo = [s for s in SCENARIOS if not a.only or s[0] in a.only]
    print(f"Running {len(todo)} scenarios with {claude}\nOutput: {out}\n")
    for i, (name, steps) in enumerate(todo, 1):
        t = time.time()
        print(f"[{i}/{len(todo)}] {name} ...", end=" ", flush=True)
        log = run_scenario(name, steps, out, claude, a.timeout, store)
        bad = [x for x in log if "exit" in x and x["exit"] != 0]
        print(f"{time.time() - t:.0f} s" + (f"  (problem: {bad[0]['exit']})" if bad else ""))
    print("\nScoring ...\n")
    sys.path.insert(0, str(HERE))
    import score

    score.main([str(out)])


if __name__ == "__main__":
    main()
