# Real-session benchmark: Run 2, AgentBox v0.3, 2026-11-29, Windows, Claude Code 2.1.332

Claude Code sessions on practice repos. Ground truth: git blame over a shadow repository committed by a separate hook after every tool call and before every prompt (`bench/realbench/truth_hook.py`). Lines in one session are correlated, so the session-level figure is the more honest one.

**Lines:** 148/148 correct = 100.0% (95% CI 97.5% to 100.0%)  
**Sessions fully correct:** 12/12 (95% CI 76% to 100%)  
Excluded: 0 lines blame traces to the base (moved lines), 0 misaligned.

| who really wrote the line | lines | correct | wrong call | missed | false claim |
|---|---|---|---|---|---|
| Bash | 38 | 38 | 0 | 0 | 0 |
| Edit | 67 | 67 | 0 | 0 | 0 |
| Write | 39 | 39 | 0 | 0 | 0 |
| outside agent (edit before a resumed prompt) | 4 | 4 | 0 | 0 | 0 |

| scenario | sessions | lines | correct | not correct |
|---|---|---|---|---|
| add_method | 1 | 5 | 5 | 0 |
| boilerplate | 1 | 15 | 15 | 0 |
| docstrings | 1 | 10 | 10 | 0 |
| fix_and_refactor | 1 | 2 | 2 | 0 |
| formatter_between | 1 | 11 | 11 | 0 |
| heredoc_write | 1 | 16 | 16 | 0 |
| human_between | 1 | 22 | 22 | 0 |
| multi_file | 1 | 16 | 16 | 0 |
| new_module | 1 | 39 | 39 | 0 |
| rename_across_files | 1 | 3 | 3 | 0 |
| revert | 1 | 4 | 4 | 0 |
| sed_edit | 1 | 5 | 5 | 0 |
