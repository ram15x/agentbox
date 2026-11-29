# Changelog

All dates 2026-11-29. Each version was driven by something measured; the reason is in brackets.

## 1.0.0
- **Failed hook runs are no longer invisible.** The hook still never breaks the agent, but now appends the error to `~/.agentbox/hook_errors.log` (bounded at 200 KB) and `agentbox doctor` shows how many runs failed and the last error. [The cp1252 bug in 0.6.1 was silent for the whole project and was only found by comparing against a second recorder.]
- **Real-world evidence added** for the open-source suite (96/96 lines, 5/5 sessions after the 0.6.1 fix), the Claude Code HTTP-hook path, and a first real Sonnet-vs-Haiku experiment (3/3 vs 3/3, no detectable difference). The Codex, Gemini CLI and Cursor adapters are still untested on real sessions.
- MIT licence.

## 0.6.1
- Fisher's exact test now uses exact integer arithmetic. On Python 3.10 a p-value that should be exactly 1 came out as 0.9999999999999999 (float `sum()` changed in 3.12), which failed the 3.10 CI jobs from v0.6.0 on. I had only run the tests on 3.13 locally.
- Experiment report states the real number of runs (it always said 5).
- **Fixed silent event loss on Windows.** The hook read its input through the system text codec (cp1252), not UTF-8. Any payload containing text that codec cannot decode, for example CJK characters in a file the agent edited, raised an error that the fail-open handler swallowed, so the event was never stored. [Found by the open-source benchmark: one session scored 12 of 37 lines, because both of the main agent's edits to a test file were dropped. The 12 practice repos were pure ASCII, so the first benchmark never hit it.] Regression test added; the same fix applied to the capture and truth-recorder scripts.

## 0.6.0
- **Experiment mode** (`agentbox experiment run SPEC.json`): repeat a task per variant (model, flags, prompt wording, agent) in fresh clones, judge each run with a check command, compare with Wilson intervals, Fisher's exact test and permutation tests (verified equal to SciPy). Report page with strip plots and links to every run.
- **Harder real benchmark**: an open-source suite on pallets/itsdangerous 2.2.0 (parallel edits, a subagent, a long session with a person's edit), a real-agent smoke test, and a real model-comparison experiment.

## 0.5.0
- **Why panel**: each tool call shows what the agent said right before it, read from the agent's transcript (redacted, cached because agents delete old transcripts).
- **Time slider**: replay how the final change was built, call by call.
- **Code quality**: tests split by area, ruff and mypy in CI, wheel built and installed in CI. [mypy found a crash in the diff parser on a `+++` line with no `---` line; fixed and tested]

## 0.4.0
- **Any agent**: adapters for Codex CLI, Gemini CLI and Cursor next to Claude Code; `install-hooks --agent`. [the owner asked why only Claude Code; all four now have hook systems]
- **HTTP hooks** into `agentbox serve`: 3.1 ms per event instead of 38 ms (Linux). Guarded by a required custom header against cross-site injection.
- `docs/ARCHITECTURE.md` with component, data-model and sequence diagrams.

## 0.3.0
- Edits made through Bash (`sed -i`, `python - <<EOF` scripts) are attributed by recording the repo state after every call that can change files invisibly, and before every prompt. [first real-session benchmark: 77% of lines; every miss was a Bash-made edit. After: 148/148]

## 0.2.0
- Local dashboard (`agentbox serve`), live while a session runs; static `export`.
- End-of-session snapshots so old reports do not change when the repo does. [found while designing the dashboard]
- No events lost when hooks fire in parallel. [measured: 3 of 80 lost before, 0 of 120 after]
- `install-hooks` merges and backs up, `uninstall-hooks` restores exactly, `doctor`, `purge`, subagent tags. Fewer git processes on a session's first event. [Windows: 328 ms to 251 ms]

## 0.1.0
- Hook collector (silent, always exits 0), SQLite store, redaction, line provenance v1 and v2 (patch replay), planted-edit benchmark (900 simulated sessions), PR Intent Audit adapter, interactive HTML report.
