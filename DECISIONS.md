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
