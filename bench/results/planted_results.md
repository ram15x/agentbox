# Planted-edit benchmark

seed=7, scenarios per category=100, 3-8 actions each. Synthetic sessions with payload shapes copied from real captures; this measures the algorithms, not real-world agents. Line-level CIs treat lines as independent, which understates uncertainty (lines in one scenario are correlated); the scenario-level column is the honest one.

## unique_edits

| method | lines | correct | wrong call | missed | false claim | line acc (95% CI) | scenarios fully correct (95% CI) |
|---|---|---|---|---|---|---|---|
| v1_nopatch | 1210 | 776 | 434 | 0 | 0 | 0.641 (0.614-0.668) | 22/100 = 0.22 (0.15-0.31) |
| v1_patch | 1210 | 1210 | 0 | 0 | 0 | 1.000 (0.997-1.000) | 100/100 = 1.00 (0.96-1.00) |
| v2_nopatch | 1210 | 1210 | 0 | 0 | 0 | 1.000 (0.997-1.000) | 100/100 = 1.00 (0.96-1.00) |
| v2_replay | 1210 | 1210 | 0 | 0 | 0 | 1.000 (0.997-1.000) | 100/100 = 1.00 (0.96-1.00) |

## repeated_lines

| method | lines | correct | wrong call | missed | false claim | line acc (95% CI) | scenarios fully correct (95% CI) |
|---|---|---|---|---|---|---|---|
| v1_nopatch | 888 | 603 | 285 | 0 | 0 | 0.679 (0.648-0.709) | 21/100 = 0.21 (0.14-0.30) |
| v1_patch | 888 | 783 | 105 | 0 | 0 | 0.882 (0.859-0.901) | 46/100 = 0.46 (0.37-0.56) |
| v2_nopatch | 888 | 831 | 21 | 36 | 0 | 0.936 (0.918-0.950) | 76/100 = 0.76 (0.67-0.83) |
| v2_replay | 888 | 888 | 0 | 0 | 0 | 1.000 (0.996-1.000) | 100/100 = 1.00 (0.96-1.00) |

## reverts

| method | lines | correct | wrong call | missed | false claim | line acc (95% CI) | scenarios fully correct (95% CI) |
|---|---|---|---|---|---|---|---|
| v1_nopatch | 529 | 482 | 47 | 0 | 0 | 0.911 (0.884-0.933) | 69/100 = 0.69 (0.59-0.77) |
| v1_patch | 529 | 521 | 8 | 0 | 0 | 0.985 (0.970-0.992) | 93/100 = 0.93 (0.86-0.97) |
| v2_nopatch | 529 | 512 | 0 | 17 | 0 | 0.968 (0.949-0.980) | 94/100 = 0.94 (0.88-0.97) |
| v2_replay | 529 | 529 | 0 | 0 | 0 | 1.000 (0.993-1.000) | 100/100 = 1.00 (0.96-1.00) |

## heredoc_writes

| method | lines | correct | wrong call | missed | false claim | line acc (95% CI) | scenarios fully correct (95% CI) |
|---|---|---|---|---|---|---|---|
| v1_nopatch | 1186 | 674 | 512 | 0 | 0 | 0.568 (0.540-0.596) | 11/100 = 0.11 (0.06-0.19) |
| v1_patch | 1186 | 693 | 493 | 0 | 0 | 0.584 (0.556-0.612) | 14/100 = 0.14 (0.09-0.22) |
| v2_nopatch | 1186 | 1176 | 0 | 10 | 0 | 0.992 (0.985-0.995) | 96/100 = 0.96 (0.90-0.98) |
| v2_replay | 1186 | 1186 | 0 | 0 | 0 | 1.000 (0.997-1.000) | 100/100 = 1.00 (0.96-1.00) |

## invisible_changes

| method | lines | correct | wrong call | missed | false claim | line acc (95% CI) | scenarios fully correct (95% CI) |
|---|---|---|---|---|---|---|---|
| v1_nopatch | 939 | 839 | 30 | 0 | 70 | 0.894 (0.872-0.912) | 42/100 = 0.42 (0.33-0.52) |
| v1_patch | 939 | 881 | 8 | 0 | 50 | 0.938 (0.921-0.952) | 62/100 = 0.62 (0.52-0.71) |
| v2_nopatch | 939 | 894 | 0 | 44 | 1 | 0.952 (0.936-0.964) | 74/100 = 0.74 (0.65-0.82) |
| v2_replay | 939 | 938 | 0 | 0 | 1 | 0.999 (0.994-1.000) | 99/100 = 0.99 (0.95-1.00) |

## mixed

| method | lines | correct | wrong call | missed | false claim | line acc (95% CI) | scenarios fully correct (95% CI) |
|---|---|---|---|---|---|---|---|
| v1_nopatch | 919 | 669 | 137 | 0 | 113 | 0.728 (0.698-0.756) | 29/100 = 0.29 (0.21-0.39) |
| v1_patch | 919 | 767 | 80 | 0 | 72 | 0.835 (0.809-0.857) | 49/100 = 0.49 (0.39-0.59) |
| v2_nopatch | 919 | 839 | 5 | 19 | 56 | 0.913 (0.893-0.929) | 64/100 = 0.64 (0.54-0.73) |
| v2_replay | 919 | 901 | 0 | 0 | 18 | 0.980 (0.969-0.988) | 91/100 = 0.91 (0.84-0.95) |

## heavy_repeats_human

| method | lines | correct | wrong call | missed | false claim | line acc (95% CI) | scenarios fully correct (95% CI) |
|---|---|---|---|---|---|---|---|
| v1_nopatch | 864 | 613 | 155 | 0 | 96 | 0.709 (0.678-0.739) | 22/100 = 0.22 (0.15-0.31) |
| v1_patch | 864 | 728 | 79 | 0 | 57 | 0.843 (0.817-0.865) | 40/100 = 0.40 (0.31-0.50) |
| v2_nopatch | 864 | 736 | 11 | 77 | 40 | 0.852 (0.827-0.874) | 47/100 = 0.47 (0.38-0.57) |
| v2_replay | 864 | 829 | 0 | 33 | 2 | 0.959 (0.944-0.971) | 88/100 = 0.88 (0.80-0.93) |

## events_out_of_order

| method | lines | correct | wrong call | missed | false claim | line acc (95% CI) | scenarios fully correct (95% CI) |
|---|---|---|---|---|---|---|---|
| v1_nopatch | 1057 | 804 | 253 | 0 | 0 | 0.761 (0.734-0.785) | 24/100 = 0.24 (0.17-0.33) |
| v1_patch | 1057 | 969 | 88 | 0 | 0 | 0.917 (0.899-0.932) | 48/100 = 0.48 (0.38-0.58) |
| v2_nopatch | 1057 | 989 | 15 | 53 | 0 | 0.936 (0.919-0.949) | 68/100 = 0.68 (0.58-0.76) |
| v2_replay | 1057 | 1044 | 5 | 8 | 0 | 0.988 (0.979-0.993) | 94/100 = 0.94 (0.88-0.97) |

## events_lost_15pct

| method | lines | correct | wrong call | missed | false claim | line acc (95% CI) | scenarios fully correct (95% CI) |
|---|---|---|---|---|---|---|---|
| v1_nopatch | 1150 | 706 | 350 | 0 | 94 | 0.614 (0.585-0.642) | 13/100 = 0.13 (0.08-0.21) |
| v1_patch | 1150 | 836 | 237 | 0 | 77 | 0.727 (0.700-0.752) | 26/100 = 0.26 (0.18-0.35) |
| v2_nopatch | 1150 | 1021 | 22 | 49 | 58 | 0.888 (0.868-0.905) | 57/100 = 0.57 (0.47-0.66) |
| v2_replay | 1150 | 1106 | 0 | 7 | 37 | 0.962 (0.949-0.971) | 81/100 = 0.81 (0.72-0.87) |

Skipped lines (owner unknown/base due to alignment disagreement): {"v1_patch": 119, "v1_nopatch": 119, "v2_replay": 119, "v2_nopatch": 119}
