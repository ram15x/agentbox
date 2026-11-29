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

---
## Capture 1 (2026-11-29, `claude -p`, Claude Code 2.1.332, n=1 session, 8 events)
Seen: SessionStart, UserPromptSubmit, PreToolUse x2, PostToolUse x1, PostToolUseFailure x1, Stop, SessionEnd. Hooks DO fire in `-p` mode.
- Common: session_id, transcript_path, cwd; `prompt_id` on every event except SessionStart (use it to group a turn).
- UserPromptSubmit has `prompt`. Tool events have `tool_use_id` (joins Pre/Post). PostToolUse adds `tool_response` and `duration_ms`.
- Bash tool_response: stdout, stderr, interrupted, isImage, noOutputExpected.
- PostToolUseFailure has `error` (string), `is_interrupt`, `duration_ms`; NO tool_response.
- SessionEnd has `reason` ("other" in -p mode). Stop has last_assistant_message, background_tasks, session_crons.
- SURPRISE: the agent wrote slug.py and test_slug.py with ONE Bash heredoc (`cat > slug.py <<'EOF'`), no Edit/Write tool. That call ended as PostToolUseFailure because a deliberate `ls does-not-exist` in the same command exited 2, although the files were written. Edit-only provenance would have attributed 0%.
- Still unknown: Edit / Write / MultiEdit tool_response shape (not exercised), parallel tool call interleaving, SessionEnd on window close, hook overhead including Python start-up (the 0.79 ms figure is in-script time only).

## Capture 2 (Edit / Write / parallel Read, same day)
- Edit tool_response: filePath, oldString, newString, originalFile, structuredPatch, userModified, replaceAll. `structuredPatch` = [{oldStart, oldLines, newStart, newLines, lines:[' ctx','-old','+new']}]. Exact hunks, so new_string context lines no longer inflate attribution.
- Write tool_response: type ("create"), filePath, content, structuredPatch ([] for create), originalFile (None for create), userModified.
- Read tool_response: type, file{filePath, content, numLines, startLine, totalLines}. Read events are large; redaction/size cap matters.
- Hook in-script time median ~0.7 ms (capture script only; Python start-up not included).
- Replay of both real sessions through provenance (`tools/validate_capture.py`): 11/11 added lines attributed, and each matches what the sessions did (Bash heredoc in turn 1, Edit overrode one line in turn 2, Write created notes.txt). n=2 sessions, tiny repo: this proves the plumbing, NOT an accuracy rate.
