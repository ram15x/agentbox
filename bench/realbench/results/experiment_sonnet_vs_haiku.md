# Experiment: Claude Code model comparison: sonnet vs haiku

Task: Add input validation to Inventory.sell in inventory.py: raise ValueError if n <= 0 or if there is not enough stock. Keep the existing behaviour otherwise, and add tests.  
Check: `"C:\Users\ramna\AppData\Local\Programs\Python\Python312\python.exe" "C:\Users\ramna\OneDrive\Desktop\Projects\agentbox-experiment-20261129-180937\check_sell.py"`, 3 runs per variant.

| variant | passed | 95% CI | Duration (s) (median) | Tool calls (median) | Failed tool calls (median) | Lines added (median) | Files changed (median) |
|---|---|---|---|---|---|---|---|
| sonnet | 3/3 | 44%-100% | 17.5 | 7 | 0 | 22 | 2 |
| haiku | 3/3 | 44%-100% | 15.4 | 6 | 0 | 27 | 2 |

| comparison | pass/fail (Fisher exact p) | Duration (s) (permutation p) | Tool calls (permutation p) | Failed tool calls (permutation p) | Lines added (permutation p) | Files changed (permutation p) |
|---|---|---|---|---|---|---|
| sonnet vs haiku | 1.000 | 0.600 | 1.000 | 1.000 | 0.100 | 1.000 |

Small samples: a p-value above 0.05 means *no evidence of a difference*, not *no difference*. With 3 runs per variant only large effects can show up.
