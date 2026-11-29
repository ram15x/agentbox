# AgentBox

Local-first flight recorder and auditor for coding-agent sessions (Claude Code hooks).
It records what an agent was asked, what it did, and what changed, then answers two questions:

1. **What changed, and which tool call / prompt produced each added line?** (line-level provenance)
2. **Did the change do what was asked?** (optional, via the separate PR Intent Audit package)

Everything stays on your machine (SQLite in `~/.agentbox`). Standard library only. No network.

## Status: first slice, not validated on real sessions
- 19 tests pass. Payload field names verified against 2 real Claude Code sessions (`docs/RAW_PAYLOADS.md`).
- PR Intent Audit adapter ran end to end once on a real repo with a real LLM judge: 4/4 requirement verdicts correct, including a planted missing one (`docs/EVIDENCE.md`).

## Quick start (use a scratch repo, not a real one)
```
pip install -e .
agentbox install-hooks --project /path/to/scratch-repo     # writes .claude/settings.json (refuses if hooks exist)
# run a short Claude Code session in that repo, then:
agentbox payloads --limit 10        # verify real field names match what the collector expects
agentbox sessions
agentbox provenance <session-prefix>
agentbox report <session-prefix> --out report.html
```
Optional intent audit: `set AGENTBOX_PR_AUDIT=<path to pr-intent-audit>` (and `AGENTBOX_PR_AUDIT_PYTHON` if its deps live in another interpreter), then `agentbox audit <session>`.

## How provenance works
v2 (`src/agentbox/replay.py`, CLI default) replays each recorded Edit/Write patch (`structuredPatch`) and Bash heredoc onto a per-line ownership map starting from the session's base commit, then aligns with the real file; anything that does not align is reported as **unattributed**. v1 (`provenance.py`) matches identical line text to the latest call and is kept as the baseline.
On 900 simulated sessions with known answers v2 beats v1 in every category (e.g. heredoc writes and appends 100% vs 58% line accuracy; 15% lost events 96% vs 73%). It is a simulation: real-world accuracy is **not measured**. Tables, CIs and caveats: `docs/EVIDENCE.md`, `bench/results/planted_results.md`. Reproduce: `python bench/planted.py --n 100 --seed 7`.

## Privacy
Best-effort secret redaction runs before storage (API keys, tokens, private keys, `*_KEY=` assignments). It is a regex filter, **not a guarantee**. The collector never touches the network and always exits 0 so it cannot break your agent.

## Prior art
See `docs/PRIOR_ART.md` (searched 2026-11-29 in an earlier session of this project): recording Claude Code sessions is crowded (Panopticon, Gryph, Aftcast and others). The only plausible edge is hunk-level provenance verified on planted edits with known answers, plus per-requirement verdicts from PR Intent Audit. Neither is proven yet.
Day-1 capture tooling (`tools/`, `docs/RAW_PAYLOADS.md`) is still the first gate: real payloads have not been captured, so field names here are unverified. Also untested: concurrent hook writers (parallel tool calls), and Windows hook execution.

## Not built yet
Experiment mode (which prompt/model change caused a regression; needs repeated runs and statistics), replay, multi-agent/subagent views, a real evaluation of attribution accuracy on planted edits.
