# AgentBox architecture

AgentBox records what a coding agent does in a git repository and answers, per line of the final diff, *which prompt and which tool call wrote it*, plus *whether the request was met*. Everything runs on the developer's machine.

## Components

```mermaid
flowchart LR
  subgraph Agents["Coding agents (hooks)"]
    CC[Claude Code]
    CX[Codex CLI]
    GM[Gemini CLI]
    CU[Cursor]
  end
  CC -- "command hook\n(process per event)" --> COL
  CC -. "HTTP hook\n(POST /hook/claude)" .-> SRV
  CX -- command hook --> COL
  GM -- command hook --> COL
  CU -- command hook --> COL

  subgraph AB["AgentBox (local)"]
    COL["collector\nnormalize -> redact -> store"]
    SRV["serve\nHTTP: hooks in, dashboard out"]
    SRV --> COL
    ST[("SQLite store\n~/.agentbox/agentbox.db")]
    COL --> ST
    GIT["git\n(diff vs session base)"]
    COL -- "state snapshots" --> GIT
    V["views\nsession -> provenance"]
    ST --> V
    GIT --> V
    R["report + dashboard\n(single-file HTML)"]
    V --> R
    SRV --> R
    AU["audit adapter\n(subprocess)"]
    V --> AU
  end
  AU --> PIA["PR Intent Audit\n(separate project, LLM judge)"]
  R --> BR["Browser"]
```

| Module | Responsibility |
|---|---|
| `agents.py` | Adapters: Claude Code, Codex CLI, Gemini CLI and Cursor payloads into one event shape (`hook_event_name`, `session_id`, `cwd`, `tool_name`, `tool_input`, `tool_response`, `prompt`, plus `agent`, `native_event`). Decides which events need a repo-state snapshot. |
| `collector.py` | The hook entry point. Normalize, redact, store; take snapshots; never print, always exit 0. |
| `server.py` | `agentbox serve`: local HTTP server. `POST /hook/<agent>` records events in-process (no process start per event); `GET` serves the dashboard, reports and a change stamp for live updates. |
| `store.py` | SQLite with WAL, 5 s lock wait, schema versioned with in-place upgrades (v1 to v4 tested). |
| `snapshot.py` | Compressed snapshot of `git diff <base>` plus the changed files' text. |
| `replay.py` | Provenance v2: replays patches and states onto a per-line ownership map. |
| `provenance.py` | Event loading, turns, provenance v1 (baseline). |
| `views.py` | One place that turns a session into what the CLI, report and dashboard show. |
| `report.py`, `*_template.html` | Data model and single-file HTML (no external assets, content rendered as text only). |
| `hooks.py` | Install and remove AgentBox's entries in each agent's settings file, leaving other hooks alone. |
| `audit.py` | Runs PR Intent Audit in a subprocess with its own interpreter, so AgentBox stays dependency-free. |

## Data model

```mermaid
erDiagram
  sessions ||--o{ events : has
  sessions ||--o{ snapshots : has
  sessions ||--o{ audits : has
  events ||--o| snapshots : "state after"
  sessions { text session_id PK  text agent  text repo_root  text head_start  real start_ts  real end_ts  int dirty_start  int start_known }
  events { int id PK  text session_id  text event  text tool_name  text tool_use_id  text agent_id  text raw "normalized, redacted payload" }
  snapshots { int id PK  text session_id  int event_id  text kind "tool | prompt | stop"  text base  blob data "zlib(diff + files)"  text digest }
  audits { int id PK  text session_id  text base  text ask  text result "JSON verdicts" }
```

Raw (normalized, redacted) payloads are the source of truth; everything else is derived when a report is built, so improving the algorithm improves old recordings too.

## Recording a session

```mermaid
sequenceDiagram
  participant A as Agent
  participant H as Hook (command or HTTP)
  participant C as collector
  participant G as git
  participant S as SQLite
  A->>H: SessionStart
  H->>C: payload
  C->>G: rev-parse (root, HEAD, branch), status
  C->>S: session row (base = HEAD), event
  A->>H: UserPromptSubmit
  C->>G: diff base (state before the prompt)
  C->>S: event + snapshot(kind=prompt) if the state changed
  A->>H: PostToolUse Edit (structuredPatch)
  C->>S: event (the patch is enough)
  A->>H: PostToolUse Bash / apply_patch / write_file ...
  C->>G: diff base (state after the call)
  C->>S: event + snapshot(kind=tool) if the state changed
  A->>H: Stop
  C->>G: diff base
  C->>S: event + snapshot(kind=stop), end time
```

Writes happen in `BEGIN IMMEDIATE` transactions with retries; git runs outside the write lock; the first event of a session creates the session row with `INSERT OR IGNORE`, so parallel hooks cannot lose events (measured: 120 concurrent hooks, 0 lost).

## Provenance (v2)

1. Start from every changed file's text at the session's base commit; every line owned by nobody.
2. Walk the events in order:
   - **Edit / Write with `structuredPatch`**: apply the hunks; inserted lines are owned by that call. If the file drifted (an invisible change happened), the hunk is merged loosely instead of dropped.
   - **A state snapshot after a call** (Bash, Codex `apply_patch`, Gemini `write_file`/`replace`, Cursor `afterFileEdit`, MCP tools, unknown tools): diff the replayed text against the recorded state; lines that differ are owned by that call.
   - **A state snapshot before a prompt**: lines that changed since the last recorded state are owned by nobody (a person, a formatter, another tool).
   - **Bash with a heredoc and no snapshot** (older recordings): parse `cat > f <<EOF` / `cat >> f <<EOF`.
3. Align the replayed state with the file as it was at the end of the session (the Stop snapshot) using a line diff; aligned lines keep their owner, the rest are **unattributed**.

The report shows the unattributed rate instead of hiding it.

## Two ways to deliver hook events

| | Command hook (default) | HTTP hook (`install-hooks --http`, Claude Code only) |
|---|---|---|
| Per event | starts Python, imports AgentBox, writes, exits | POST to the running `agentbox serve` |
| Measured cost (Linux) | 38 ms per tool call, 63 ms with a state snapshot | 3.1 ms, 7.9 ms |
| Measured cost (Windows laptop) | 144 ms per tool call | (to measure) |
| If AgentBox is not running | still records | events are lost; Claude Code shows a non-blocking error |
| Failure behaviour | always exit 0, prints nothing | always `204`, never blocks the agent |

## Security and privacy

- Local only. The server binds to 127.0.0.1, checks the `Host` header (DNS rebinding), sends a strict Content-Security-Policy and `X-Frame-Options: DENY`, and serves reports whose session content is rendered as text, never markup.
- `POST /hook/*` requires the `X-AgentBox` header. A web page cannot send a custom header cross-origin without a CORS preflight, and the server answers no preflight, so sites in the browser cannot inject events.
- Redaction (regex, best effort) runs before anything is stored. `purge` deletes recordings.
- The intent audit is the only part that sends code anywhere (to the LLM provider configured in PR Intent Audit). It never runs automatically and never from the server.

## Known limits

- Payload formats for Codex CLI, Gemini CLI and Cursor come from their documentation; only Claude Code's are verified from captures.
- A Bash command that writes files *and* runs a formatter in one call is attributed as one change to that call.
- Parallel tool calls that finish before either hook records state are attributed together to the first hook that snapshots.
- Cursor can also run Claude Code's hooks ("third-party hooks"); installing AgentBox for both in one repo may record a session twice.
