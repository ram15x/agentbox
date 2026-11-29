# Decisions
- 2026-11-29 Stdlib-only core; PR Intent Audit stays a separate package called via subprocess adapter, so AgentBox works without it and an audit crash cannot corrupt the store.
- Store raw redacted payloads as source of truth; derived views (turns, provenance) are recomputed.
- Provenance by line-match to recorded inserts, latest wins; unattributed rate is a first-class output.
- Blank added lines are excluded from the attribution rate (no signal).
- Hook command never imports CLI/report code (keeps it fast); fail-open, silent.
- `install-hooks --project` refuses to modify an existing hooks block.
- Open: real payload verification; attribution accuracy on planted edits (Ram's planted-fault style would fit).

## Earlier entries (day 1, previous session)
# DECISIONS

## 2026-11-29 (a) Day 1 start
- Followed HANDOFF_agentbox.md. Docs re-read the same day (code.claude.com/docs/en/hooks) and they differ from the handoff in ways that matter:
  - 33 hook events now exist (not ~10); tool events carry `tool_use_id`; common fields include `prompt_id`, `permission_mode`, `effort`.
  - `PostToolUse` fires concurrently when Claude makes parallel tool calls: the collector must tolerate concurrent writers (SQLite lock handling, test it).
  - Hook stdout can change behaviour (JSON fields such as `permissionDecision`, `updatedToolOutput`, `continue:false`); plain text on exit 0 changes nothing except on SessionStart / UserPromptSubmit / UserPromptExpansion / PostModelSwitch, where it is ADDED TO THE MODEL'S CONTEXT. So the collector must print nothing at all.
  - On Windows without Git Bash, a hook that exits with a code other than 0 or 2 on PreToolUse/PermissionRequest can block the tool call. Fail-open therefore means "always exit 0", which `tools/capture_payload.py` does and tests.
  - `Edit` and `Read` `tool_response` shapes are NOT in the docs I read; `Write` is `{filePath, type}`; `Bash` has `stdout, stderr, interrupted, isImage` (+ `bashEditDiff` on v2.1.269+). Still to be read from real payloads.
- Prior art is much more crowded than the handoff suggests: see docs/PRIOR_ART.md.
- Scratch repo lives next to this folder (`../agentbox-scratch`), not inside it, so there is no nested git repo. Its project-level `.claude/settings.json` registers the capture hook; nothing global was touched.
- The raw capture goes to `captures/raw.jsonl` (gitignored: prompts and code).
- Commits carry no assistant attribution lines (owner's standing instruction).

## 2026-11-29 (c) After capture 1
- Provenance now treats Bash commands (success OR failure) as insert sources by line match against the command text, because agents write files with heredocs. Lower confidence than Edit/Write; shown as tool=Bash.
- Field names `prompt`, `tool_use_id`, `prompt_id` confirmed. Next: capture 2 forcing Edit/Write/MultiEdit to learn their tool_response shapes.
- Transcript (`transcript_path`) is a possible completeness cross-check; not used yet.

## 2026-11-29 (d) After capture 2
- Provenance uses structuredPatch '+' lines for Edit/Write when present; falls back to tool_input text.
- Validation so far: n=2 sessions, 11 lines, 100% attributed. Not evidence of accuracy. Next: planted-edit benchmark with known answers (repeated identical lines, reverted edits, formatter changes, shell sed edits).

## 2026-11-29 (e) Benchmark + replay
- Added bench/planted.py (ground truth by construction, 9 categories incl. adversarial) and replay.py (v2, now CLI default; v1 kept as baseline).
- n=900 simulated: v2 >= v1 everywhere; weakest: lost events (81% of sessions fully right), mixed/heavy-repeat human edits (88%).
- Not claimed: real-world accuracy. Needs real sessions with labelled ground truth.
- First v2 run on the REAL captures attributed only 6/11 lines: the real agent used `cat >> file <<EOF` (append) which the heredoc parser missed. Fixed (parser + simulator now include appends); real captures back to 11/11. Lesson: the simulator only knows what I thought of; real captures keep finding gaps, so every new real session should be replayed.

## 2026-11-29 (f) PR Intent Audit integration
- Kept pr-intent-audit as a separate repo (own history, still being worked on); AgentBox calls it via the subprocess adapter, no code copied.
- Verified against the real pr_audit source (container): without keys -> clean AuditUnavailable; with a stand-in keyword judge -> correct per-requirement output through the real run_audit.
- Bug found: only pr-audit's CLI loaded its .env, so via the adapter the LLM judge would never see keys. Runner now calls load_env(root/.env). Test added.
- Added `agentbox check --repo --base --ask` (audit without a recorded session).
- Real LLM run must happen on the owner's machine (container cannot reach Groq/Gemini).
- E2E run with real judge: 4/4 requirement verdicts correct; pr-audit's aggregate said 'done' with one requirement missing -> reported to the PR Intent Audit work.
- (g) Full pipeline on Windows: live session recorded by AgentBox collector -> provenance 13/13 -> HTML report. CI workflow added from examples/ci.yml by owner. First slice complete.
- (h) Interactive report UI (flight trace, line provenance by prompt colour, requirement -> call/line links), demo generator, screenshot. Real-capture replay after the owner hand-copied hook settings: the 24 settings.json lines are correctly unexplained; all 25 agent-written lines across 3 real sessions attributed.

## 2026-11-29 (i) v0.2: dashboard, snapshots, concurrency, setup
- Dashboard (`serve`, `export`) reuses the report's visual language; activity strip of sessions; live updates by polling a cheap stamp (event count, snapshot id, audit id) rather than websockets (stdlib only).
- Reports now read end-of-session snapshots. Found while designing the dashboard: old reports silently included later edits.
- Concurrency: measured event loss under parallel hooks, fixed, regression-tested.
- install-hooks merges (backup, idempotent, uninstall restores the file exactly); doctor actually runs the installed hook.
- Server is read-only, 127.0.0.1, Host-header checked, strict CSP; it never runs the intent audit (that sends code to an LLM).
- Rejected for now: websockets/live streaming (needs a dependency), a JS framework (single-file HTML keeps reports portable), auth on the server (local-only bind instead).
- (j) Real-session benchmark: run 1 (v0.2) 77% of lines; Bash-made edits invisible. v0.3 records repo state after file-changing calls and before prompts; run 2 148/148. Caveat recorded: for Bash lines the method now resembles the ground truth's.

## 2026-11-29 (k) v0.4: any agent, resident service, architecture doc
- Owner asked "why only Claude Code?". Checked docs: Codex CLI, Gemini CLI and Cursor now all have hooks. Added adapters that normalize their payloads to the Claude-shaped internal event; their patch-less edit tools are attributed via v0.3 state snapshots, so the pipeline is agent-agnostic. Not yet verified with real sessions of those agents.
- HTTP hooks (Claude Code `type: "http"`) into `agentbox serve`: 3.1 ms vs 38 ms per event on Linux. Opt-in, because events are lost while the server is down. CSRF guard: required custom header (no CORS preflight is ever approved).
- docs/ARCHITECTURE.md with component, data-model and sequence diagrams (rendered and checked with mermaid 11 before publishing).
- (l) v0.5: 'why' per call from the agent transcript (read at report time, redacted, cached because agents delete transcripts); time slider showing how the final diff was built call by call. The transcript format is not a stable interface: parser is defensive and verified only against the documented/observed Claude Code shape.
- (m) Code quality: tests split by area (6 files + helpers/conftest), ruff (lint + format) and mypy in CI, doctor moved to its own module (fixed loop-variable capture), mypy found a real crash in the diff parser (now tested), CI builds the wheel and runs it outside the source tree.
- (n) v0.6 experiment mode: N runs per variant in fresh clones, recorded, judged by a check command; Wilson CIs, Fisher exact, permutation tests (verified equal to SciPy); report with strip plots and links to each run. Chosen over 'bisect across commits' because agent runs are nondeterministic: comparing variants with repeated runs is the honest version of 'which change caused the regression'.
