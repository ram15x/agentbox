# Real-session benchmark

Measures AgentBox's line provenance on real Claude Code sessions, against ground truth AgentBox does not compute.

- `run.py` makes a fresh practice repo per scenario, installs AgentBox's hook plus `truth_hook.py`, runs `claude -p` (and `--continue` for follow-up prompts), and makes outside edits between prompts where a scenario says so (a person, a formatter).
- `truth_hook.py` commits the whole work tree into a shadow repo (`.git-truth`) after every tool call and before every prompt. `git blame` over that history says which call last changed each line.
- `score.py` compares, per session and per added line, AgentBox's answer (from its end-of-session snapshot) with the blame.
- `fake_claude.py` stands in for Claude Code in CI, to test the harness itself.

Run it (uses your Claude Code login and usage; about 15 to 30 minutes):
```
python bench/realbench/run.py            # results in ../agentbox-realbench/results.md
```
Limits: one model, one practice codebase, 12 scenarios; git blame is itself an algorithm and can disagree on ambiguous moves (counted separately as `truth_base`); parallel tool calls that land in one shadow commit cannot be told apart.
