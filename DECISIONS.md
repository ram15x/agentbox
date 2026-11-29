# Decisions
- 2026-11-29 Stdlib-only core; PR Intent Audit stays a separate package called via subprocess adapter, so AgentBox works without it and an audit crash cannot corrupt the store.
- Store raw redacted payloads as source of truth; derived views (turns, provenance) are recomputed.
- Provenance by line-match to recorded inserts, latest wins; unattributed rate is a first-class output.
- Blank added lines are excluded from the attribution rate (no signal).
- Hook command never imports CLI/report code (keeps it fast); fail-open, silent.
- `install-hooks --project` refuses to modify an existing hooks block.
- Open: real payload verification; attribution accuracy on planted edits (Ram's planted-fault style would fit).
