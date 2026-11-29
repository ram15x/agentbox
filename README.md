# AgentBox

Local-first flight recorder and auditor for coding-agent sessions (Claude Code hooks).
It records what an agent was asked, what it did, and what changed, then answers two questions:

1. **What changed, and which tool call / prompt produced each added line?** (line-level provenance)
2. **Did the change do what was asked?** (optional, via the separate PR Intent Audit package)

Everything stays on your machine (SQLite in `~/.agentbox`). Standard library only. No network.

## Status: first slice, not validated on real sessions
- 19 tests pass. Payload field names are verified against 2 real Claude Code sessions (not more).
- Provenance is benchmarked on simulated sessions (below); not yet on a corpus of real sessions.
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

## How provenance works
Method v2 (`replay.py`, used by the CLI): start from each file as it was at the session's base commit, apply every recorded Edit/Write patch (Claude Code's `structuredPatch`) and Bash `cat > f <<EOF` heredoc in order, tagging each inserted line with the call that inserted it, then align the replayed state with the real file on disk. Lines that do not align (sed, formatters, human edits, lost events) are reported as **unattributed**; the report shows that rate instead of hiding it.
Method v1 (`provenance.py`, kept as the baseline): attribute each added line to the latest recorded call that inserted identical text.

## Evidence (planted-edit benchmark, `bench/planted.py`)
900 simulated sessions (100 per category, seed 7) on real git repos, with payload shapes copied from real captures and ground truth known by construction. Full tables with Wilson CIs: `bench/results/planted_results.md`.

| category | v1 line acc | v2 line acc | v1 sessions fully right | v2 sessions fully right |
|---|---|---|---|---|
| unique edits | 100% | 100% | 100/100 | 100/100 |
| repeated identical lines | 88% | 100% | 46/100 | 100/100 |
| reverts | 99% | 100% | 93/100 | 100/100 |
| heredoc writes | 49% | 100% | 8/100 | 100/100 |
| invisible changes (sed, formatter, human) | 94% | 99.9% | 62/100 | 99/100 |
| mixed | 81% | 97.5% | 42/100 | 88/100 |
| heavy repeats + human edits | 84% | 96% | 40/100 | 88/100 |
| events out of order | 92% | 99% | 48/100 | 94/100 |
| 15% of events lost | 73% | 96% | 26/100 | 81/100 |

**How far to trust this:** it is a simulation I wrote, and v2 replays the same kind of representation the simulator uses, so near-perfect scores in friendly categories are partly by construction. The informative rows are the adversarial ones (lost / reordered events, human edits next to repeated lines). Known remaining failures: an invisible edit that inserts a line identical to its neighbour (alignment cannot tell which copy is new), and events lost entirely (those lines cannot be attributed). Real-world accuracy on actual agent sessions is **not measured**: on 2 real captured sessions (11 lines) v2 attributed all 11 correctly, which only shows the plumbing works.

**Real payload facts** (Claude Code 2.1.332, `docs/RAW_PAYLOADS.md`): agents sometimes write files with Bash heredocs instead of Edit/Write; Edit/Write responses carry `structuredPatch`; hooks fire in `claude -p` mode.

## Privacy
Best-effort secret redaction runs before storage (API keys, tokens, private keys, `*_KEY=` assignments). It is a regex filter, **not a guarantee**. The collector never touches the network and always exits 0 so it cannot break your agent.

## Prior art
See `docs/PRIOR_ART.md`. This is not a new category; the angle is local-first, line-level provenance plus intent audit, with measured honesty about attribution rate.

## Not built yet
Experiment mode (which prompt/model change caused a regression; needs repeated runs and statistics), replay, multi-agent/subagent views, a real evaluation of attribution accuracy on planted edits.
