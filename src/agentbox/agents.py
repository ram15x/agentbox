"""Adapters: turn each coding agent's hook payload into AgentBox's one event shape.

AgentBox's internal shape is Claude Code's (verified from real captures): `session_id`, `cwd`,
`hook_event_name` in {SessionStart, SessionEnd, UserPromptSubmit, PostToolUse, PostToolUseFailure,
Stop, SubagentStop}, `tool_name`, `tool_use_id`, `tool_input`, `tool_response`, `prompt`.
Every normalized event also carries `agent` and the agent's own event name in `native_event`.

Field names for Codex CLI, Gemini CLI and Cursor come from their hook documentation (2026-11);
they are read defensively and are not verified against captured payloads yet.
Edits whose payload has no patch (Codex apply_patch, Gemini write_file/replace, Cursor
afterFileEdit) are attributed through repo-state snapshots, which work for any agent.
"""

from __future__ import annotations

AGENTS = ("claude", "codex", "gemini", "cursor")

GEMINI_EVENTS = {
    "SessionStart": "SessionStart",
    "SessionEnd": "SessionEnd",
    "BeforeAgent": "UserPromptSubmit",
    "AfterTool": "PostToolUse",
    "AfterAgent": "Stop",
}
CURSOR_EVENTS = {
    "sessionStart": "SessionStart",
    "sessionEnd": "SessionEnd",
    "beforeSubmitPrompt": "UserPromptSubmit",
    "postToolUse": "PostToolUse",
    "postToolUseFailure": "PostToolUseFailure",
    "afterFileEdit": "PostToolUse",
    "afterShellExecution": "PostToolUse",
    "stop": "Stop",
    "subagentStop": "SubagentStop",
}

# tools that never change files, across agents (no repo-state snapshot needed after them)
READ_ONLY_TOOLS = {
    "Read",
    "Glob",
    "Grep",
    "LS",
    "WebFetch",
    "WebSearch",
    "TodoWrite",
    "TodoRead",
    "Task",
    "Agent",
    "ExitPlanMode",
    "NotebookRead",
    "BashOutput",
    "ToolSearch",  # Claude Code
    "read_file",
    "read_many_files",
    "list_directory",
    "glob",
    "search_file_content",
    "grep",
    "google_web_search",
    "web_fetch",
    "save_memory",
    "write_todos",  # Gemini CLI
    "Read File",
    "Grep Search",
    "Codebase Search",
    "List Directory",
    "File Search",
    "Web Search",  # Cursor (best effort)
}
# tools whose payload carries an exact patch (structuredPatch): no snapshot needed either
PATCHED_TOOLS = {"Edit", "Write", "MultiEdit"}


def detect(p: dict) -> str:
    ev = str(p.get("hook_event_name") or "")
    if "cursor_version" in p or "conversation_id" in p or ev in CURSOR_EVENTS:
        return "cursor"
    if ev in ("BeforeAgent", "AfterAgent", "AfterTool", "BeforeTool") or "mcp_context" in p:
        return "gemini"
    if "turn_id" in p or p.get("tool_name") == "apply_patch":
        return "codex"
    return "claude"


def normalize(p: dict, agent: str | None = None) -> dict:
    agent = agent if agent in AGENTS else detect(p)
    native = str(p.get("hook_event_name") or "")
    out = dict(p)
    out["agent"] = agent
    out["native_event"] = native
    if agent == "gemini":
        out["hook_event_name"] = GEMINI_EVENTS.get(native, native)
        tr = p.get("tool_response")
        if native == "AfterTool" and isinstance(tr, dict) and tr.get("error"):
            out["hook_event_name"] = "PostToolUseFailure"
            out["error"] = str(tr.get("error"))
    elif agent == "cursor":
        out["hook_event_name"] = CURSOR_EVENTS.get(native, native)
        out["session_id"] = p.get("conversation_id") or p.get("session_id")
        roots = p.get("workspace_roots") or []
        out["cwd"] = p.get("cwd") or (roots[0] if roots else "")
        if native == "afterFileEdit":
            out["tool_name"] = "afterFileEdit"
            out["tool_input"] = {"file_path": p.get("file_path"), "edits": p.get("edits")}
        elif native == "afterShellExecution":
            out["tool_name"] = "Shell"
            out["tool_input"] = {"command": p.get("command")}
        if "tool_output" in p and "tool_response" not in p:
            out["tool_response"] = p.get("tool_output")
    return out


def wants_state(event: str, tool) -> bool:
    """Record the repo state after this event? Before prompts (outside edits), and after any
    tool that may change files without describing the change exactly."""
    if event == "UserPromptSubmit":
        return True
    if event not in ("PostToolUse", "PostToolUseFailure"):
        return False
    t = str(tool or "")
    return t not in READ_ONLY_TOOLS and t not in PATCHED_TOOLS
