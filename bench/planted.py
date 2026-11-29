"""Planted-edit benchmark: ground truth by construction.

Simulated agent sessions run on real git repos. Every action changes known lines, so we know which
action wrote each added line in the final diff. We emit hook payloads shaped like the REAL captures
(docs/RAW_PAYLOADS.md) and score each attribution method against the truth.

Truth rule: a line's owner is the last action that changed its text (difflib alignment against the
previous state). Actions whose effect cannot be seen from their hook payload (sed, formatters, human
edits, Edit-less shell writes we cannot parse) are "invisible": the correct answer is "unattributed".
Lines whose owner cannot be determined (alignment disagreement with git) are skipped and counted.

Usage: python bench/planted.py [--n 60] [--seed 7] [--out bench/results]
"""

from __future__ import annotations

import argparse
import copy
import difflib
import json
import math
import random
import re
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agentbox import gitmeta, provenance, replay  # noqa: E402

COMMON = [
    "    pass",
    "    return None",
    "        continue",
    "    return 0",
    "        pass",
    "    return x",
    "    else:",
]


def git(repo, *a):
    subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)


def wilson(k, n, z=1.96):
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def hunks_for(old, new):
    out = []
    cur = None
    for l in difflib.unified_diff(old, new, lineterm="", n=3):
        if l.startswith(("---", "+++")):
            continue
        m = re.match(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", l)
        if m:
            cur = {
                "oldStart": int(m.group(1)),
                "oldLines": int(m.group(2) or 1),
                "newStart": int(m.group(3)),
                "newLines": int(m.group(4) or 1),
                "lines": [],
            }
            out.append(cur)
        elif cur is not None:
            cur["lines"].append(l)
    return out


class Scenario:
    def __init__(self, tmp: Path, rng: random.Random, repeat_rate: float, weights: dict, n_actions: int, name: str):
        self.rng, self.rr, self.name = rng, repeat_rate, name
        self.repo = tmp / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.email", "b@b")
        git(self.repo, "config", "user.name", "b")
        self.files = {}
        for f in ("a.py", "b.py"):
            lines = [self.newline() for _ in range(14)]
            lines = [f"def f{i}():" if i % 5 == 0 else l for i, l in enumerate(lines)]
            self.files[f] = [[t, "base"] for t in lines]
            self.flush(f)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "base")
        self.base = gitmeta.head(self.repo)
        self.events = []
        self.ev2owner = {}
        self.cur_owner = None
        self.visible = set()  # action ids whose effect is derivable from their payload
        self.aid = 0
        self.turns = 0
        self.run(weights, n_actions)

    # --- helpers
    def newline(self):
        if self.rng.random() < self.rr:
            return self.rng.choice(COMMON)
        return f"    v{self.rng.randrange(10**6)} = {self.rng.randrange(1000)}"

    def texts(self, f):
        return [t for t, _ in self.files[f]]

    def flush(self, f):
        (self.repo / f).write_text("\n".join(self.texts(f)) + "\n", encoding="utf-8")

    def emit(self, event, **kw):
        self.ev2owner[len(self.events) + 1] = self.cur_owner
        self.events.append(
            {
                "id": len(self.events) + 1,
                "event": event,
                "tool_name": kw.get("tool_name"),
                "tool_use_id": f"t{len(self.events)}",
                "p": {"hook_event_name": event, **kw},
            }
        )

    def apply(self, f, new_texts, owner):
        old = self.texts(f)
        sm = difflib.SequenceMatcher(None, old, new_texts, autojunk=False)
        out = []
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "equal":
                out += self.files[f][i1:i2]
            elif tag in ("replace", "insert"):
                out += [[t, owner] for t in new_texts[j1:j2]]
        self.files[f] = out
        self.cur_owner = owner
        self.flush(f)
        return old

    def modified(self, f, k=None):
        t = self.texts(f)
        for _ in range(k or self.rng.randint(1, 3)):
            r = self.rng.random()
            i = self.rng.randrange(len(t) + 1)
            if r < 0.5 or not t:
                t[i:i] = [self.newline() for _ in range(self.rng.randint(1, 3))]
            elif r < 0.8:
                j = min(len(t), i + self.rng.randint(1, 2))
                t[i:j] = [self.newline() for _ in range(self.rng.randint(1, 2))]
            else:
                del t[i : i + self.rng.randint(1, 2)]
        return t

    # --- actions
    def a_edit(self, delete=False):
        f = self.rng.choice(list(self.files))
        old = self.texts(f)
        i = self.rng.randrange(len(old))
        ctx = old[i]
        j = min(len(old), i + 1 + self.rng.randint(0, 2))
        region = old[i:j]
        new = [ctx] + ([] if delete else [self.newline() for _ in range(self.rng.randint(1, 3))])
        t = old[:i] + new + old[j:]
        if t == old:
            return
        self.aid += 1
        owner = ("a", self.aid)
        pre = self.apply(f, t, owner)
        path = str(self.repo / f)
        ti = {"file_path": path, "old_string": "\n".join(region), "new_string": "\n".join(new), "replace_all": False}
        self.emit(
            "PostToolUse",
            tool_name="Edit",
            tool_input=ti,
            tool_response={"filePath": path, "structuredPatch": hunks_for(pre, t), "userModified": False},
        )
        self.visible.add(owner)

    def a_write(self):
        f = self.rng.choice(list(self.files))
        t = self.modified(f)
        if t == self.texts(f):
            return
        self.aid += 1
        owner = ("a", self.aid)
        pre = self.apply(f, t, owner)
        path = str(self.repo / f)
        self.emit(
            "PostToolUse",
            tool_name="Write",
            tool_input={"file_path": path, "content": "\n".join(t) + "\n"},
            tool_response={
                "type": "update",
                "filePath": path,
                "content": "\n".join(t) + "\n",
                "structuredPatch": hunks_for(pre, t),
                "userModified": False,
            },
        )
        self.visible.add(owner)

    def a_heredoc(self):
        f = self.rng.choice(list(self.files))
        t = self.modified(f)
        if t == self.texts(f):
            return
        self.aid += 1
        owner = ("a", self.aid)
        self.apply(f, t, owner)
        cmd = f"cat > {f} <<'EOF'\n" + "\n".join(t) + "\nEOF"
        if self.rng.random() < 0.3:
            self.emit(
                "PostToolUseFailure", tool_name="Bash", tool_input={"command": cmd + "\nls nope"}, error="Exit code 2"
            )
        else:
            self.emit("PostToolUse", tool_name="Bash", tool_input={"command": cmd}, tool_response={"stdout": ""})
        self.visible.add(owner)

    def a_append(self):
        f = self.rng.choice(list(self.files))
        add = [self.newline() for _ in range(self.rng.randint(1, 3))]
        self.aid += 1
        owner = ("a", self.aid)
        self.apply(f, self.texts(f) + [""] + add if False else self.texts(f) + add, owner)
        cmd = f"cat >> {f} <<'EOF'\n" + "\n".join(add) + "\nEOF"
        self.emit("PostToolUse", tool_name="Bash", tool_input={"command": cmd}, tool_response={"stdout": ""})
        self.visible.add(owner)

    def a_sed(self):
        f = self.rng.choice(list(self.files))
        t = self.texts(f)
        i = self.rng.randrange(len(t))
        t[i] = t[i] + "  # x"
        self.aid += 1
        owner = ("a", self.aid)
        self.apply(f, t, owner)
        self.emit(
            "PostToolUse",
            tool_name="Bash",
            tool_input={"command": f"sed -i '{i + 1}s/$/  # x/' {f}"},
            tool_response={"stdout": ""},
        )

    def a_format(self):
        f = self.rng.choice(list(self.files))
        t = [l.replace("    ", "  ", 1) if self.rng.random() < 0.25 else l for l in self.texts(f)]
        if t == self.texts(f):
            return
        self.aid += 1
        self.apply(f, t, ("a", self.aid))
        self.emit("PostToolUse", tool_name="Bash", tool_input={"command": "black ."}, tool_response={"stdout": ""})

    def a_human(self):
        f = self.rng.choice(list(self.files))
        t = self.modified(f, 1)
        if t == self.texts(f):
            return
        self.aid += 1
        self.apply(f, t, ("human", self.aid))

    def run(self, weights, n):
        kinds = list(weights)
        self.emit("SessionStart", source="startup")
        for _ in range(n):
            if self.turns == 0 or self.rng.random() < 0.5:
                self.turns += 1
                self.emit("UserPromptSubmit", prompt=f"turn {self.turns}")
            k = self.rng.choices(kinds, [weights[x] for x in kinds])[0]
            {
                "edit": self.a_edit,
                "delete": lambda: self.a_edit(True),
                "write": self.a_write,
                "heredoc": self.a_heredoc,
                "append": self.a_append,
                "sed": self.a_sed,
                "format": self.a_format,
                "human": self.a_human,
            }[k]()

    # --- scoring
    def truth(self, f, line):
        o = self.files[f][line - 1][1] if 0 < line <= len(self.files[f]) else None
        return o


CATEGORIES = {
    "unique_edits": (0.0, {"edit": 4, "write": 2}, None),
    "repeated_lines": (0.7, {"edit": 4, "write": 2, "delete": 1}, None),
    "reverts": (0.3, {"edit": 4, "delete": 3}, None),
    "heredoc_writes": (0.3, {"heredoc": 3, "append": 2, "edit": 2}, None),
    "invisible_changes": (0.3, {"edit": 3, "sed": 1, "format": 1, "human": 1}, None),
    "mixed": (
        0.35,
        {"edit": 3, "write": 1, "heredoc": 1, "append": 1, "delete": 1, "sed": 1, "format": 1, "human": 1},
        None,
    ),
    # adversarial: things that happen to real hook streams
    "heavy_repeats_human": (0.9, {"edit": 4, "write": 1, "human": 2, "sed": 1}, None),
    "events_out_of_order": (0.5, {"edit": 5, "write": 1}, "swap"),
    "events_lost_15pct": (0.5, {"edit": 5, "write": 1, "heredoc": 1}, "drop"),
}


def perturb(sc, kind, rng):
    """Simulate hook-stream damage. Truth is recomputed: a dropped event's lines become 'invisible'."""
    objs = list(zip(sc.events, [sc.ev2owner.get(e["id"]) for e in sc.events]))
    if kind == "swap":
        for i in range(len(objs) - 1):
            if (
                objs[i][0]["event"].startswith("PostToolUse")
                and objs[i + 1][0]["event"].startswith("PostToolUse")
                and rng.random() < 0.3
            ):
                objs[i], objs[i + 1] = objs[i + 1], objs[i]
    elif kind == "drop":
        keep = []
        for e, o in objs:
            if e["event"].startswith("PostToolUse") and rng.random() < 0.15:
                sc.visible.discard(o)
                continue
            keep.append((e, o))
        objs = keep
    sc.events, sc.ev2owner = [], {}
    for n, (e, o) in enumerate(objs, 1):
        e = dict(e)
        e["id"] = n
        sc.events.append(e)
        sc.ev2owner[n] = o


def strip_patches(events):
    ev = copy.deepcopy(events)
    for e in ev:
        e["p"].pop("tool_response", None)
    return ev


def methods(sc: Scenario, diff):
    root = str(sc.repo)
    out = {}
    turns, ins = provenance.turns_and_inserts(sc.events, root)
    out["v1_patch"] = provenance.attribute(diff, ins)
    nop = strip_patches(sc.events)
    turns, ins = provenance.turns_and_inserts(nop, root)
    out["v1_nopatch"] = provenance.attribute(diff, ins)
    out["v2_replay"] = replay.attribute_replay(root, sc.base, sc.events, diff, root)
    out["v2_nopatch"] = replay.attribute_replay(root, sc.base, nop, diff, root)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=60)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default=str(Path(__file__).parent / "results"))
    a = ap.parse_args()
    rng = random.Random(a.seed)
    res = defaultdict(lambda: defaultdict(Counter))  # cat -> method -> outcome counts
    scen_ok = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    skipped = Counter()
    for cat, (rr, w, pert) in CATEGORIES.items():
        for s in range(a.n):
            with tempfile.TemporaryDirectory() as td:
                sc = Scenario(Path(td), random.Random(rng.randrange(10**9)), rr, w, rng.randint(3, 8), cat)
                if pert:
                    perturb(sc, pert, rng)
                diff = gitmeta.net_diff(str(sc.repo), sc.base)
                prov = methods(sc, diff)
                for m, pr in prov.items():
                    ok_all = True
                    for lp in pr.lines:
                        t = sc.truth(lp.path, lp.line)
                        if t is None or t == "base":
                            skipped[m] += 1
                            continue
                        truth_vis = t in sc.visible
                        pred = lp.event_id
                        pred_owner = sc.ev2owner.get(pred) if pred else None
                        if truth_vis:
                            o = "correct" if pred_owner == t else ("missed" if pred is None else "wrong_call")
                        else:
                            o = "correct" if pred is None else "false_claim"
                        res[cat][m][o] += 1
                        ok_all &= o == "correct"
                    scen_ok[cat][m][0] += int(ok_all)
                    scen_ok[cat][m][1] += 1
    # report
    Path(a.out).mkdir(parents=True, exist_ok=True)
    names = ["v1_nopatch", "v1_patch", "v2_nopatch", "v2_replay"]
    lines = [
        "# Planted-edit benchmark",
        "",
        f"seed={a.seed}, scenarios per category={a.n}, 3-8 actions each. "
        "Synthetic sessions with payload shapes copied from real captures; this measures the algorithms, "
        "not real-world agents. Line-level CIs treat lines as independent, which understates uncertainty "
        "(lines in one scenario are correlated); the scenario-level column is the honest one.",
        "",
    ]
    summary = {}
    for cat in CATEGORIES:
        lines += [
            f"## {cat}",
            "",
            "| method | lines | correct | wrong call | missed | false claim | line acc (95% CI) | scenarios fully correct (95% CI) |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for m in names:
            c = res[cat][m]
            n = sum(c.values())
            lo, hi = wilson(c["correct"], n)
            k, sn = scen_ok[cat][m]
            slo, shi = wilson(k, sn)
            lines.append(
                f"| {m} | {n} | {c['correct']} | {c['wrong_call']} | {c['missed']} | {c['false_claim']} | "
                f"{c['correct'] / max(n, 1):.3f} ({lo:.3f}-{hi:.3f}) | {k}/{sn} = {k / max(sn, 1):.2f} ({slo:.2f}-{shi:.2f}) |"
            )
            summary[f"{cat}/{m}"] = dict(c)
        lines.append("")
    lines += ["Skipped lines (owner unknown/base due to alignment disagreement): " + json.dumps(dict(skipped)), ""]
    (Path(a.out) / "planted_results.md").write_text("\n".join(lines), encoding="utf-8")
    (Path(a.out) / "planted_results.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
