# Raw hook payloads (Day 1 gate)

Status: **not captured yet.** This file is filled from a real session in `../agentbox-scratch`; nothing below the line is a guess.

## How the capture is done
1. `agentbox-scratch/.claude/settings.json` (project level only) registers `tools/capture_payload.py` for 13 events.
2. Start Claude Code inside `agentbox-scratch`, paste the prompt in `agentbox-scratch/PROMPT.md`, let it finish, exit.
3. `python tools\summarize_captures.py --examples` in this folder prints events seen, field names per event and one shortened example each.
4. Fields, shapes and surprises are written here, plus `capture_ms` (hook overhead) and the recorded-versus-transcript completeness check.

## Questions the capture has to answer
- Do the hooks fire at all in this setup? Which of the 13 events appeared?
- `tool_response` shape for Edit, Read, Bash failure (`PostToolUseFailure`), and whether Edit carries a diff or line numbers.
- Is `tool_use_id` present on both Pre and Post so they can be joined? Is there a `prompt_id` on every event?
- What does `SessionStart` give (model, source)? What does `Stop` give? Does `SessionEnd` fire on `/exit` and on closing the window?
- Do parallel tool calls produce interleaved events? Median and max hook time in ms.
