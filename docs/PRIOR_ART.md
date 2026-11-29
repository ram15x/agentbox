# Prior art (checked 2026-11-29, about an hour of searching)

Sources are the projects' own README / PyPI / blog pages as returned by search; none of these tools was installed or tested.
"Not stated" means the page I read did not say, not that the feature is absent. Read each README before relying on a row.

## Tools that record Claude Code sessions through hooks
| Tool | What its page says it does |
|---|---|
| Aftcast (Hypership-Software/aftcast) | Local observability; tamper-evident metadata trail; project-first view of what shipped, time taken, failures. Records numeric line-change counts, never file contents or code. Line-level provenance: not stated. Requirement checking: not stated. |
| cLens (silouone/clens) | Hooks write complete session traces to local JSONL; `list`, `distill` to analyse a session. |
| Panopticon (fml-inc/panopticon) | OpenTelemetry, hook events, API traffic and session files from Claude Code, Gemini CLI, Codex CLI, Pi into SQLite, queryable over MCP. `intent_for_code` shows prompt history for a file and whether each edit's inserted content survived; `outcomes_for_intent` reports edits as landed, churned or unreconciled. Closest to our provenance idea; how it is computed is not stated. Stores file snapshots, not git diffs. |
| hooklens (PyPI) | Claude Code, Codex and Cursor hooks into a local DB with a session UI and `doctor`. |
| agent-strace (PyPI) | Claude Code hooks, replay, export (JSON, CSV, NDJSON, OTLP), a pause button, VS Code extension. |
| Patchwork (jonogitty/patchwork-audit) | Tamper-evident audit trail with risk classification, policy enforcement (fail-closed mode) and a dashboard. |
| Gryph (SafeDep) | Local-first audit trail; per file write it keeps timestamp, agent, session, path, change counts and a before/after unified diff (`gryph diff <event>`). Git hunks and "did it do what was asked": not mentioned. |
| agentmetry (PyPI) | Records a trail, raises findings (e.g. a private-key read then an upload), `verify` detects a tampered trail. |
| cc-logger | Sessions, sub-agents and tool calls to Postgres over HTTP hooks. |
| cc-audit-log | Parses `~/.claude/projects` transcripts into a readable audit trail (no hooks). |
| Arthur Engine integration | Hooks to OpenInference traces. |
| meshai-claude-code | OTel connector aimed at EU AI Act Article 12 record-keeping. |
| Grafana agento11y, superbased-observer | Sessions, tokens, cost across several agents. |
| WorkOS (blog, Aug 2026) | One cloud audit trail for Claude Code, Codex and others via mTLS to an edge worker. |

## Adjacent, but a different job
- **agentprdiff**: you wrap your own agent function, record a baseline run, assert on later runs in CI. It tests agents you build, not coding-agent sessions in a repo.
- Research, not tools: TDAD (graph-based impact analysis to cut regressions), Agent-Diff and SWE-STEPS (benchmarks).

## What this means for AgentBox
- Recording, timelines and audit trails for Claude Code sessions are **crowded**: at least a dozen tools do the capture part. A recorder alone is not a reason for this project to exist.
- The plausible differences, each to be **verified rather than assumed**:
  1. Verdicts per requirement with quotes checked against the real diff (PR Intent Audit). I found no page that claims this. Its accuracy edge over a plain prompt is not shown (see that repo's docs).
  2. Edit-to-git-hunk provenance in a scripted test with known answers. Panopticon and Gryph are close (per-file survival, before/after diff); hunk-level mapping was not stated by any page I read.
  3. Local-first with the repo's git history as the spine.
- Not a differentiator: hooks, SQLite, a web timeline, redaction.
