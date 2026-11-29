# Evidence: provenance accuracy

### How provenance works
Method v2 (`replay.py`, used by the CLI): start from each file as it was at the session's base commit, apply every recorded Edit/Write patch (Claude Code's `structuredPatch`) and Bash `cat > f <<EOF` heredoc in order, tagging each inserted line with the call that inserted it, then align the replayed state with the real file on disk. Lines that do not align (sed, formatters, human edits, lost events) are reported as **unattributed**; the report shows that rate instead of hiding it.
Method v1 (`provenance.py`, kept as the baseline): attribute each added line to the latest recorded call that inserted identical text.

### Evidence (planted-edit benchmark, `bench/planted.py`)
900 simulated sessions (100 per category, seed 7) on real git repos, with payload shapes copied from real captures and ground truth known by construction. Full tables with Wilson CIs: `bench/results/planted_results.md`.

| category | v1 line acc | v2 line acc | v1 sessions fully right | v2 sessions fully right |
|---|---|---|---|---|
| unique edits | 100% | 100% | 100/100 | 100/100 |
| repeated identical lines | 88% | 100% | 46/100 | 100/100 |
| reverts | 99% | 100% | 93/100 | 100/100 |
| heredoc writes and appends | 58% | 100% | 14/100 | 100/100 |
| invisible changes (sed, formatter, human) | 94% | 99.9% | 62/100 | 99/100 |
| mixed | 84% | 98% | 49/100 | 91/100 |
| heavy repeats + human edits | 84% | 96% | 40/100 | 88/100 |
| events out of order | 92% | 99% | 48/100 | 94/100 |
| 15% of events lost | 73% | 96% | 26/100 | 81/100 |

**How far to trust this:** it is a simulation I wrote, and v2 replays the same kind of representation the simulator uses, so near-perfect scores in friendly categories are partly by construction. The informative rows are the adversarial ones (lost / reordered events, human edits next to repeated lines). Known remaining failures: an invisible edit that inserts a line identical to its neighbour (alignment cannot tell which copy is new), and events lost entirely (those lines cannot be attributed). Real-world accuracy on actual agent sessions is **not measured**: on 2 real captured sessions (11 lines) v2 attributed all 11 correctly, which only shows the plumbing works.

**Real payload facts** (Claude Code 2.1.332, `docs/RAW_PAYLOADS.md`): agents sometimes write files with Bash heredocs instead of Edit/Write; Edit/Write responses carry `structuredPatch`; hooks fire in `claude -p` mode.


### Intent audit, end to end (2026-11-29, owner's machine, real LLM judge)
`agentbox check --repo ../agentbox-scratch --base fbe39ca --ask examples/scratch_ask.txt` -> 4 requirements:
- "Run the tests, fix the failing one": unclear (correct: a diff cannot prove tests were run)
- "Add truncate_words": done (correct) / "Add a test for it": done (correct)
- "Add a README section" (planted, never done): missing (correct)
- Overall `PR verdict: done` despite one missing requirement. That aggregate comes from pr-intent-audit, not AgentBox; flagged there. n=1 run: shows the integration works, not accuracy.

### First session recorded by AgentBox's own collector (2026-11-29, Windows, Claude Code 2.1.332, `claude -p`)
Session f84c1bb6: 16 events, tools Bash 1 / Edit 2 / Glob 1 / Read 2. Net diff 13 added non-blank lines (slug.py 8, test_slug.py 5); provenance v2 attributed 13/13 to turn 1 Edit calls, which matches the session. Collector ran as a Windows hook with no errors and no agent disruption. Still n=1 for the full pipeline.

### v0.2 robustness checks (2026-11-29)
- **Parallel hooks.** Measured by firing N hook processes at once into one store. Before: N=40 lost 2, N=80 lost 3 (300 ms lock wait, schema creation on every connect, and a race on creating the session row that rolled back the losing event). After (5 s lock wait, schema created once, `INSERT OR IGNORE`, git work moved outside the write lock, retries): N=10/40/80/120 all stored, 0 lost. CI regression test: 30 at once.
- **Stable reports.** At every Stop the collector stores a compressed snapshot of the diff and the changed files. Reports and the dashboard read the latest snapshot, so editing the repo later no longer changes an old session's report (test: `test_snapshot_keeps_old_reports_stable`). `--live` shows the working tree instead.
- **Windows short names.** CI on Windows found Edit lines going unattributed because payload paths used the 8.3 short temp name (`RUNNER~1`) while git reported the long one. Paths are now compared after resolving both; test reproduces it with a symlink.
- **Hook overhead** (Linux container, Python 3.13, 30 runs): tool-call hook median 38 ms (max 55), of which Python start-up is 17 ms; end-of-turn hook with snapshot median 80 ms. Windows numbers: run `agentbox doctor`.
- **Hook overhead on Windows** (owner's laptop, Python 3.12, measured by `agentbox doctor` through the shell): 328 ms for a session's first event with the v0.2.0 collector, which then ran 4 git processes. The first event now runs 2 (`git rev-parse --show-toplevel HEAD --abbrev-ref HEAD` in one call, plus `git status`). Ordinary tool-call events run no git. `doctor` now reports the two cases separately.
- After that change, on the owner's laptop: **144 ms per tool call, 251 ms for a session's first event** (was 328 ms), via `agentbox doctor`.

### Real sessions, run 1 (2026-11-29, owner's Windows laptop, Claude Code 2.1.332, `bench/realbench`)
12 scenarios, 12 sessions, ground truth from git blame over per-call shadow commits. Lines: 123/159 correct = 77.4% (95% CI 70.3-83.2%); sessions fully correct 8/12. Every Edit line (62/62) and Write line (41/41) correct; 36 of 52 Bash-written lines missed (never a wrong call, never a false claim). Cause: real sessions edit files through `sed -i` and `python - <<EOF` scripts, whose payloads carry the command, not the resulting text. Fix in v0.3: the collector records the repo state after every call that can change files invisibly (Bash, MCP, unknown tools) and before every prompt; replay credits the call with what changed (and changes before a prompt to "outside the agent"). Cost: one git diff per such call (Linux: 63 ms vs 38 ms). Note: this makes AgentBox's method closer to the benchmark's ground-truth method for Bash lines (both compare states after the call), so a rerun measures timing and alignment differences for those lines, not an independent method.

### Real sessions, run 2 (same day, AgentBox v0.3, same 12 scenarios)
Lines 148/148 = 100% (95% CI 97.5-100%); sessions 12/12 (95% CI 76-100%). Edit 67/67, Write 39/39, Bash 38/38, outside-the-agent 4/4. 11 Bash calls, each with a recorded state. Caveat: for Bash lines AgentBox's method is now similar to the ground truth's (states after the call), so this shows the recording works rather than independent agreement; Edit/Write lines remain independent. Full tables: `bench/realbench/results/`.

### Real sessions, runs 3 and 4 (open-source repo, pallets/itsdangerous 2.2.0, 5 scenarios)
Run 3 (v0.6.0): 88/113 lines = 77.9% (95% CI 69.4-84.5%); sessions 4/5. All 25 wrong or missed lines were in one session (`oss_subagent`, test file written by the main agent). Cause, found by comparing against the truth recorder's tool-call list: both of the main agent's Edit events were missing from the store. The base test file contains a byte (0x90) that Windows' cp1252 cannot decode, every Edit payload carries the whole original file, and the hook read stdin through the locale codec, so decoding raised and the fail-open handler discarded the event. Reproduced with `PYTHONIOENCODING=cp1252`; fixed by reading bytes and decoding as UTF-8 (v0.6.1); regression test fails without the fix.
Run 4 (v0.6.1, same scenarios): 96/96 lines = 100% (95% CI 96.2-100%); sessions 5/5 (95% CI 57-100%). Bash 56/56, Edit 39/39, outside-the-agent 1/1. Caveats: the same scenarios were used before and after the fix, and the fix was targeted at the failure they exposed; one session per scenario; Bash lines still share a method with the ground truth (see run 2). The silent failure is the lesson: a fail-open hook cannot tell you what it dropped, so v1.0 writes every failed hook run to `~/.agentbox/hook_errors.log` and `agentbox doctor` reports the count and the last error.

### Agent smoke test and experiment (2026-11-29)
Claude Code recorded through command hooks and through HTTP hooks (0.7 ms per event on the owner's Windows laptop): 3/3 lines attributed in both. Codex, Gemini CLI and Cursor were not installed, so those adapters remain unverified. Experiment mode, Claude Code Sonnet vs Haiku, 3 runs each on one small task with a hidden check: 3/3 vs 3/3, Fisher p = 1.0; no difference detectable at this sample size.
