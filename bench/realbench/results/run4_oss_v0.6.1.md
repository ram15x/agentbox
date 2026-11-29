<!-- run 3: open-source suite (pallets/itsdangerous 2.2.0), AgentBox v0.6.1, 2026-11-29, after the UTF-8 fix -->
# Real-session benchmark

Claude Code sessions on practice repos. Ground truth: git blame over a shadow repository committed by a separate hook after every tool call and before every prompt (`bench/realbench/truth_hook.py`). Lines in one session are correlated, so the session-level figure is the more honest one.

**Lines:** 96/96 correct = 100.0% (95% CI 96.2% to 100.0%)  
**Sessions fully correct:** 5/5 (95% CI 57% to 100%)  
Excluded: 0 lines blame traces to the base (moved lines), 0 misaligned.

| who really wrote the line | lines | correct | wrong call | missed | false claim |
|---|---|---|---|---|---|
| Bash | 56 | 56 | 0 | 0 | 0 |
| Edit | 39 | 39 | 0 | 0 | 0 |
| outside agent | 1 | 1 | 0 | 0 | 0 |

| scenario | sessions | lines | correct | not correct |
|---|---|---|---|---|
| oss_feature | 1 | 39 | 39 | 0 |
| oss_long_session | 1 | 26 | 26 | 0 |
| oss_parallel_edits | 1 | 3 | 3 | 0 |
| oss_script_edit | 1 | 8 | 8 | 0 |
| oss_subagent | 1 | 20 | 20 | 0 |
