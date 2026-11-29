# AgentBox

A local flight recorder and auditor for Claude Code sessions. It answers two questions about what a coding agent did:

1. **Which prompt and which tool call wrote each line of the final diff?** (line-level provenance)
2. **Did the change do what was asked?** (per-requirement verdicts from [PR Intent Audit](../pr-intent-audit), a separate project, called through an adapter)

Everything stays on your machine: SQLite in `~/.agentbox`, no network, standard library only.

![AgentBox session report: requirements linked to the prompt and tool call that wrote each line](docs/report.png)

The report is one offline HTML file. Its flight trace shows every tool call over time, coloured by prompt and sized by duration, with failed calls in orange. The diff tags every added line with the call that wrote it, and lines no recorded call explains are hatched. Each requirement links to the calls and lines that delivered it. Hover anything to highlight what it connects to; click to pin. See it without Claude Code: `python tools/demo.py demo.html` (a scripted demo session, not a real agent run).

## What is actually shown (and what is not)
| Claim | Evidence | Strength |
|---|---|---|
| Hook payload fields are read correctly | 2 real Claude Code 2.1.332 sessions captured (`docs/RAW_PAYLOADS.md`) | real, but n=2 |
| Provenance is accurate | 900 simulated sessions with known answers (`docs/EVIDENCE.md`) | simulation I wrote; real-world accuracy **not measured** |
| Provenance works on real payloads | the 2 real sessions replay to 11/11 lines attributed correctly | plumbing check, not an accuracy rate |
| Intent audit integration works | 1 real run with a real LLM judge: 4/4 requirement verdicts correct, incl. a planted missing one | n=1 |
| Collector never breaks the agent | tests: bad input and an unwritable store both exit 0 with no output, via `python -m agentbox hook` and `tools/hook.py` | tested |

Not tested yet: concurrent hook writers from parallel tool calls, a full session recorded by AgentBox's own collector on Windows, subagents.

## Quick start (use a scratch repo, not a real one)
```
pip install -e .
agentbox install-hooks --project path/to/scratch-repo   # prints/writes .claude/settings.json; refuses if hooks already exist
# without pip install, use:  python <agentbox>/tools/hook.py   as the hook command (see examples/scratch-settings.json)
# run a Claude Code session in that repo, then:
agentbox sessions
agentbox show <session-prefix>
agentbox provenance <session-prefix>
agentbox report <session-prefix | last> --out report.html [--audit]   # --audit runs the intent check first
agentbox payloads --limit 10          # raw (redacted) events, to check fields
```
Intent audit: set `AGENTBOX_PR_AUDIT=<path to pr-intent-audit>` and `AGENTBOX_PR_AUDIT_PYTHON=<its .venv python>`; keys are read from that project's `.env`. Then `agentbox audit <session>` (uses the session's prompts as the ask), or audit any repo state directly:
```
agentbox check --repo ../agentbox-scratch --base fbe39ca --ask examples/scratch_ask.txt
```

## How provenance works
**v2** (`src/agentbox/replay.py`, CLI default): start from each file at the session's base commit, replay every recorded Edit/Write patch (Claude Code's `structuredPatch`) and Bash heredoc (`cat > f`, `cat >> f`) in order, tagging each inserted line with the call that inserted it, then align the replayed state with the real file on disk. Lines that do not align (sed, formatters, human edits, lost events) are reported as **unattributed**, and the report shows that rate.
**v1** (`src/agentbox/provenance.py`, baseline): give each added line to the latest call that inserted identical text.

Benchmark (`bench/planted.py`, 100 sessions per category, seed 7; share of added lines attributed correctly):

| category | v1 | v2 |
|---|---|---|
| unique edits | 100% | 100% |
| repeated identical lines | 88% | 100% |
| heredoc writes and appends | 58% | 100% |
| invisible changes (sed, formatter, human) | 94% | 99.9% |
| mixed | 84% | 98% |
| heavy repeats + human edits | 84% | 96% |
| events out of order | 92% | 99% |
| 15% of events lost | 73% | 96% |

Caveat: the simulator and v2 were written by the same person, so friendly categories score well partly by construction; the adversarial rows are the informative ones. Session-level numbers, Wilson CIs and known failure modes are in `docs/EVIDENCE.md`. Reproduce: `python bench/planted.py --n 100 --seed 7`.

Real captures found two things the simulator had missed (agents write files with Bash heredocs, including appends, sometimes inside a command that "fails"); both are handled now. More real sessions will likely find more.

## Privacy
Regex redaction runs before anything is stored (API keys, tokens, private keys, `*_KEY=` assignments, JSON secret fields). It is best-effort, **not a guarantee**. The collector prints nothing (on some hook events stdout would be added to the model's context) and always exits 0.

## Prior art
Recording Claude Code sessions is a crowded space (Panopticon, Gryph, Aftcast, agent-strace and more; see `docs/PRIOR_ART.md`). AgentBox's angle is narrower: line-level provenance measured against known answers, plus requirement-level intent verdicts. The capture itself is not novel.

## Layout
`src/agentbox/` collector, store, redaction, git helpers, provenance v1/v2, audit adapter, report, CLI · `bench/` planted-edit benchmark and results · `tools/` hook shim, Day-1 payload capture, replay of captures · `docs/` evidence, raw payload notes, prior art · `DECISIONS.md` how the plan changed and why.

## Not built
Experiment mode (which prompt or model change caused a regression; needs repeated runs and statistics), subagent views, a labelled corpus of real sessions for a real-world accuracy number.
