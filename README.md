# AgentBox

Local-first flight recorder and auditor for coding-agent sessions (Claude Code hooks).
It records what an agent was asked, what it did, and what changed, then answers two questions:

1. **What changed, and which tool call / prompt produced each added line?** (line-level provenance)
2. **Did the change do what was asked?** (optional, via the separate PR Intent Audit package)

Everything stays on your machine (SQLite in `~/.agentbox`). Standard library only. No network.

## Status: first slice, not validated on real sessions
- 14 unit/integration tests pass against **simulated** hook payloads.
- Real payload field names (`prompt`, `tool_use_id`, ...) are read defensively but **not yet verified against a live Claude Code session**. Do that first (below).
- The PR Intent Audit adapter is written but **not yet run end to end**.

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

## How provenance works (and where it is weak)
For each Edit/MultiEdit/Write call we know the text the agent inserted. Each added line in the final `git diff <session-start HEAD>` is attributed to the **latest** recorded call that inserted an identical non-blank line in that file. Lines nothing explains are reported as **unattributed** (shell commands, formatters, human edits, lost events). The report shows that rate instead of hiding it.
Known limits: identical lines inserted by several calls resolve to the latest; edits made via Bash are invisible; a dirty tree at session start pollutes the diff (flagged); mid-session joins are flagged.

## Privacy
Best-effort secret redaction runs before storage (API keys, tokens, private keys, `*_KEY=` assignments). It is a regex filter, **not a guarantee**. The collector never touches the network and always exits 0 so it cannot break your agent.

## Prior art
See `docs/PRIOR_ART.md` (searched 2026-11-29 in an earlier session of this project): recording Claude Code sessions is crowded (Panopticon, Gryph, Aftcast and others). The only plausible edge is hunk-level provenance verified on planted edits with known answers, plus per-requirement verdicts from PR Intent Audit. Neither is proven yet.
Day-1 capture tooling (`tools/`, `docs/RAW_PAYLOADS.md`) is still the first gate: real payloads have not been captured, so field names here are unverified. Also untested: concurrent hook writers (parallel tool calls), and Windows hook execution.

## Not built yet
Experiment mode (which prompt/model change caused a regression; needs repeated runs and statistics), replay, multi-agent/subagent views, a real evaluation of attribution accuracy on planted edits.
