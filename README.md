# AgentBox

A local flight recorder and auditor for coding-agent sessions. Built and measured on **Claude Code**; adapters for Codex CLI, Gemini CLI and Cursor exist but have not been tried on real sessions (see the table below). It answers two questions about what an agent did:

1. **Which prompt and which tool call wrote each line of the final diff?** (line-level provenance)
2. **Did the change do what was asked?** (per-requirement verdicts from PR Intent Audit, a separate project of mine, called through an adapter)

Everything stays on your machine: SQLite in `~/.agentbox`, no network, standard library only.

![AgentBox session report: requirements linked to the prompt and tool call that wrote each line](docs/report.png)

**The session report** is one offline HTML file. The flight trace shows every tool call over time, coloured by prompt and sized by duration, with failed calls in orange. The diff tags every added line with the call that wrote it; lines no recorded call explains are hatched. Each requirement links to the calls and lines that delivered it. Hovering a call shows **what the agent said right before it** (from the agent's transcript, redacted and cached). A **time slider** replays how the final change was built, call by call. Hover anything to highlight what it connects to, click to pin, Esc to clear.

![AgentBox dashboard: every recorded session on an activity strip, with a running session highlighted](docs/dashboard.png)

**The dashboard** (`agentbox serve`) lists every recorded session on an activity strip and a searchable list. While an agent is working, its row and its report update by themselves.

Try both without Claude Code: `python tools/demo.py --fleet demo-store` then `AGENTBOX_HOME=demo-store agentbox serve` (scripted demo sessions, not real agent runs), or `python tools/demo.py demo.html` for a single report.

## Quick start
```
pip install -e .
agentbox install-hooks --project path/to/repo   # Claude Code; add --agent codex|gemini|cursor for the others
                                                # your other hooks stay, the old file is backed up
agentbox doctor --project path/to/repo          # checks git, the store, and that the installed hook really records
# work with Claude Code in that repo, then:
agentbox serve                                  # dashboard at http://127.0.0.1:8765
```
| Command | What it does |
|---|---|
| `install-hooks` / `uninstall-hooks` | Add or remove only AgentBox's hooks (`--agent claude/codex/gemini/cursor`, `--project DIR` or `--user` for every repo). Re-installing never duplicates. `--http` (Claude Code): send events to a running `agentbox serve` instead of starting a process per event. |
| `doctor` | Checks Python, git, the store, every agent's installed hooks (runs or pings them and times them), and the intent-audit setup. |
| `serve` | Local dashboard, live while a session runs. Binds to 127.0.0.1. |
| `export --out DIR` | The dashboard and every report as static HTML files. |
| `sessions`, `show`, `provenance` | Terminal views. `provenance --json` for scripts. |
| `report SESSION [--audit]` | One session's report (`last` = newest). `--audit` runs the intent check first. |
| `audit SESSION` / `check --repo --base --ask` | Intent audit of a session, or of any repo state against a list of requirements. |
| `experiment run SPEC.json` | Run one task many times per variant (model, flags, prompt wording, even a different agent), judge each run with a check command, and compare with statistics. |
| `payloads` | Raw (redacted) hook events, for checking what the agent sends. |
| `purge SESSION \| --older-than DAYS \| --all --yes` | Delete recordings permanently. |

Intent audit setup: set `AGENTBOX_PR_AUDIT` to a pr-intent-audit checkout and `AGENTBOX_PR_AUDIT_PYTHON` to its virtualenv's Python; API keys are read from that project's `.env`. The dashboard never runs the audit, because the audit sends code to an LLM provider; it stays an explicit command.

## Experiment mode
Did a prompt change, a model switch or another agent make things better or worse? `agentbox experiment run examples/experiment.json` runs the same task N times per variant, each in a fresh clone recorded by AgentBox, then runs your check (for example the test suite). The result page shows every run as a dot, pass rates with Wilson 95% intervals, Fisher's exact test for pass/fail and a permutation test for duration, tool calls, failed calls and lines changed, with a plain-language verdict and a link to every run's session report. Agent outputs vary run to run, so a single run proves little; the page says so when the sample is too small to tell variants apart. The statistics are checked against SciPy in the tests.

## What is actually shown (and what is not)
| Claim | Evidence | Strength |
|---|---|---|
| Hook payload fields are read correctly | real Claude Code 2.1.332 sessions captured (`docs/RAW_PAYLOADS.md`) | real, n=3 sessions |
| Provenance is accurate on real sessions | 12 real Claude Code sessions, ground truth from git blame over per-call shadow commits (`bench/realbench`): v0.2 77% of lines, v0.3 **148/148 lines, 12/12 sessions**; v0.6.1 on an open-source repo **96/96 lines, 5/5 sessions** | real, but one model (Claude Code), two codebases, small n (below) |
| Provenance holds up in hard cases | 900 simulated sessions with known answers (`docs/EVIDENCE.md`) | simulation I wrote |
| Provenance works on real payloads | 3 real sessions: all 25 agent-written lines attributed; 24 hand-edited settings lines correctly flagged as not written by the agent | plumbing check, not an accuracy rate |
| Intent audit integration works | 1 real run with a real LLM judge: 4/4 requirement verdicts correct, incl. a planted missing one | n=1 |
| No events lost when hooks fire in parallel | measured: 120 hook processes at once, 120/120 stored (before the fix: 3 of 80 lost); CI runs 30 at once | measured + regression test |
| Old reports do not change when the repo changes later | end-of-session snapshots; test edits the repo after a session and checks the report | tested in CI |
| The collector never breaks the agent, and says when it failed | bad input, unwritable store, import failure: exit 0, no output; failures are logged and shown by `doctor` | tested in CI |
| Works with Codex CLI, Gemini CLI and Cursor | adapters written from each tool's hook documentation; tested with payloads in the documented shape, including attribution of their edit tools through state snapshots | **not yet verified with real sessions of those agents** |
| Works on Windows and Linux | CI on both, Python 3.10 and 3.12; about 30 live Claude Code sessions recorded end to end on Windows (benchmarks and smoke tests) | real |

Hook overhead per tool call with HTTP hooks (`install-hooks --http`, Claude Code): **3.1 ms** on Linux (7.9 ms with a state snapshot). With command hooks: **144 ms on Windows** (owner's laptop, Python 3.12, measured by `agentbox doctor`, including the shell it starts from), **38 ms on Linux** (container, Python 3.13; Python start-up alone is 17 ms). A session's first event also reads git: 251 ms on Windows. Since v0.3, Bash and other file-changing calls also take a state snapshot (one `git diff`; Linux 63 ms instead of 38 ms; off with `AGENTBOX_STATE_SNAPSHOTS=0`). Most of the Windows cost is starting Python itself. `agentbox doctor` measures it on your machine.

## Real-session accuracy
`bench/realbench` runs 12 Claude Code sessions (`claude -p`) on fresh practice repos: new methods, renames across files, a new module, a `sed` edit, a heredoc, docstrings, a revert, boilerplate, multi-file changes, a refactor, and a person's edit and a formatter run between prompts. A separate hook commits the whole repo into a shadow git history after every tool call and before every prompt; `git blame` over that history is the ground truth.

| | lines correct | sessions fully correct |
|---|---|---|
| v0.2 (run 1) | 123/159 = 77% (95% CI 70-83%) | 8/12 |
| v0.3 (run 2) | 148/148 = 100% (95% CI 97.5-100%) | 12/12 (95% CI 76-100%) |
| v0.6.0, open-source repo (run 3) | 88/113 = 78% (95% CI 69-85%) | 4/5 |
| v0.6.1, open-source repo (run 4) | 96/96 = 100% (95% CI 96-100%) | 5/5 (95% CI 57-100%) |

Runs 3 and 4 use five scenarios on a real open-source codebase (pallets/itsdangerous 2.2.0): parallel edits, a subagent, a feature with tests, a script-driven edit and a five-step session with a person's edit. Run 3 found a bug the practice repos could not: on Windows the hook decoded its input with cp1252 instead of UTF-8, so any Edit on a file containing non-ASCII text was silently dropped (one session scored 12 of 37 lines). Fixed in v0.6.1 with a regression test; run 4 is the same five scenarios after the fix. Both runs are in `bench/realbench/results/`.

Run 1 got every Edit and Write line right (103/103) but missed 36 of 52 lines Claude wrote through Bash: it edits files with `sed -i` and `python - <<EOF` scripts, whose hook payload carries the command, not the resulting text. AgentBox never named a wrong call; it reported those lines as unexplained. v0.3 records the repo state after every call that can change files invisibly and before every prompt, and credits the call with what changed. Run 2: Edit 67/67, Write 39/39, Bash 38/38, and the 4 lines a person or formatter changed between prompts correctly not credited to the agent.

Read this carefully: for Bash lines v0.3 now works the way the ground truth does (compare states after the call), so run 2 shows the recording works, not that an independent method agrees; Edit and Write lines are still attributed from patches, independently of the truth. It is one model (Claude Code with Sonnet), 17 sessions across two codebases, all on Windows; five of them exercise subagents and parallel edits, but there is one session each, so a rarer failure could still be hiding. Results: `bench/realbench/results/`. Reproduce: `python bench/realbench/run.py`.

## Architecture
Adapters turn each agent's hook payloads into one event shape; the collector redacts and stores them in SQLite and records repo-state snapshots where a payload cannot say what changed; provenance replays patches and states onto a per-line ownership map. Diagrams, data model, the recording sequence and security notes: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## How provenance works
**v2** (`src/agentbox/replay.py`, used everywhere): start from each file at the session's base commit, replay every recorded Edit/Write patch (Claude Code's `structuredPatch`), every recorded repo state after a Bash or other file-changing call (falling back to parsing `cat > f` / `cat >> f` heredocs), and every state before a prompt (owned by nobody) in order, tagging each inserted line with the call that inserted it, then align the replayed state with the file as it was when the agent stopped. Lines that do not align (sed, formatters, human edits, lost events) are reported as **unattributed**, and the report shows that rate.
**v1** (`src/agentbox/provenance.py`, baseline): give each added line to the latest call that inserted identical text.

Benchmark (`bench/planted.py`, 100 simulated sessions per category, seed 7; share of added lines attributed correctly):

| category | v1 | v2 |
|---|---|---|
| unique edits | 100% | 100% |
| repeated identical lines | 88% | 100% |
| heredoc writes and appends | 58% | 100% |
| invisible changes (sed, formatter, human) | 94% | 99.9% |
| mixed | 84% | 98% |
| heavy repeats + human edits | 84% | 96% |
| events out of order | 92% | 99% |
| 15% of events lost | 73% | 96% |

The simulator and v2 were written by the same person, so friendly categories score well partly by construction; the adversarial rows are the informative ones. Session-level numbers, Wilson CIs and known failure modes: `docs/EVIDENCE.md`. Reproduce: `python bench/planted.py --n 100 --seed 7`.

Real use found what the simulator had missed, four times: agents write files with Bash heredocs (including appends, sometimes inside a command that "fails"), Windows can name one folder two ways (`RUNNER~1` vs `runneradmin`), and a Windows hook that read its input as cp1252 silently dropped events containing non-ASCII text. All are handled and tested now. More real sessions will likely find more.

## Privacy
- Regex redaction runs before anything is stored (API keys, tokens, private keys, `*_KEY=` assignments, JSON secret fields). It is best-effort, **not a guarantee**.
- The collector prints nothing (on some hook events stdout would be added to the model's context) and always exits 0.
- `serve` listens on 127.0.0.1, answers GET only, rejects requests addressed to any other host name (DNS-rebinding guard) and sends a strict Content-Security-Policy. Session content is rendered as text, never as markup.
- `purge` deletes recordings for good.

## Prior art
Recording Claude Code sessions is a crowded space (Panopticon, Gryph, Aftcast, agent-strace and more; see `docs/PRIOR_ART.md`). AgentBox's angle is narrower: line-level provenance measured against known answers, plus requirement-level intent verdicts linked to the calls that delivered them. The capture itself is not novel.

## Layout
`src/agentbox/` collector, store, redaction, snapshots, provenance v1/v2, audit adapter, report and dashboard, local server, CLI · `bench/` planted-edit benchmark and results · `tools/` hook shim, demo generator, Day-1 payload capture and replay · `docs/` evidence, raw payload notes, prior art · `DECISIONS.md` how the plan changed and why.

## Not built
Real sessions recorded from Codex CLI, Gemini CLI and Cursor: their adapters follow each tool's documentation and are covered by tests, but have never seen a real payload (none of them was installed on the test machine). Real-session numbers on larger codebases and on other models.

The experiment mode ran once for real (Claude Code, Sonnet vs Haiku, 3 runs each, one small task): both passed 3/3, so it shows no difference, which is all 3 runs could show. See `bench/realbench/results/experiment_sonnet_vs_haiku.md`.

## Licence
MIT, see [LICENSE](LICENSE).
