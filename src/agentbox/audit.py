"""Adapter to PR Intent Audit (separate package). AgentBox works without it; the audit is optional.

Set AGENTBOX_PR_AUDIT to the pr-intent-audit root (contains src/pr_audit and, optionally, models/ and .env).
Optionally set AGENTBOX_PR_AUDIT_PYTHON to the interpreter that has pr-audit's dependencies installed.
The audit runs in a subprocess so AgentBox itself stays dependency-free and a failure never corrupts it.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

RUNNER = r"""
import json, sys
from pathlib import Path
root = Path(sys.argv[1]); repo = Path(sys.argv[2]); ask = Path(sys.argv[3]).read_text(encoding="utf-8")
base = sys.argv[4]; retrieval = sys.argv[5]
sys.path.insert(0, str(root / "src"))
from pr_audit.env import load_env
load_env(root / ".env")  # keys live in pr-intent-audit/.env; only its own CLI loaded them before
from pr_audit.local import bundle_from_git
from pr_audit.pipeline import make_pipeline
from pr_audit.audit import run_audit
bundle = bundle_from_git(repo, ask, base=base, head=None)
pl = make_pipeline(root, root / "models", False, retrieval, False, log=lambda s: None)
a = run_audit(bundle, pl.scorer, pl.clf, tau=pl.cfg["tau"], band=pl.cfg["band"], judge=pl.judge)
reqs = [{"id": r.id, "text": r.text, "status": str(r.status), "score": float(r.score),
         "evidence": r.evidence if isinstance(r.evidence, (list, str, type(None))) else str(r.evidence),
         "note": r.note} for r in a.reqs]
print("@@RESULT@@" + json.dumps({"pr_verdict": str(a.pr_verdict), "creep": str(a.creep), "reqs": reqs}, default=str))
"""


class AuditUnavailable(Exception):
    pass


def available() -> str | None:
    root = os.environ.get("AGENTBOX_PR_AUDIT")
    if root and (Path(root) / "src" / "pr_audit").is_dir():
        return root
    return None


def run(repo: str, ask: str, base: str, retrieval: str = "auto", timeout: int = 600) -> dict:
    root = available()
    if not root:
        raise AuditUnavailable("AGENTBOX_PR_AUDIT is not set to a pr-intent-audit checkout")
    py = os.environ.get("AGENTBOX_PR_AUDIT_PYTHON") or sys.executable
    with tempfile.TemporaryDirectory() as d:
        ask_f = Path(d) / "ask.txt"
        ask_f.write_text(ask, encoding="utf-8")
        runner = Path(d) / "runner.py"
        runner.write_text(RUNNER, encoding="utf-8")
        try:
            r = subprocess.run(
                [py, "-I", str(runner), root, repo, str(ask_f), base, retrieval],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as e:
            raise AuditUnavailable(f"audit timed out after {timeout}s") from e
    for line in reversed(r.stdout.splitlines()):
        if line.startswith("@@RESULT@@"):
            return json.loads(line[len("@@RESULT@@") :])
    raise AuditUnavailable(f"audit failed (exit {r.returncode}): {(r.stderr or r.stdout).strip()[-400:]}")
