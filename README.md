# AI Tokens Tracker

See where your Claude Code, Gemini CLI, and Antigravity CLI tokens and time go, on your own machine.

> **Supported tools:** Claude Code (`~/.claude/projects`), Gemini CLI (`~/.gemini/tmp`), and Antigravity CLI (`~/.gemini/antigravity-cli`). Every discovered tool is imported into one SQLite database and can be filtered or grouped by `source`. See [How each tool differs](#how-each-tool-differs).

![Overview page: totals, tokens per day, token mix, models and projects](docs/screenshots/overview.png)

It turns your local transcripts into one SQLite file and opens a dashboard on `127.0.0.1`. You can then compare setups (skills, MCP servers, instruction files, model, effort) with numbers instead of impressions. It reports facts only: tokens, time, and counts of tool calls, MCP calls, skill uses and subagent runs. It never ranks a setup, and it has no dollar amounts.

- **Local and private.** Standard library Python, no network, no account, no telemetry. It stores no prompt text, no replies and no file contents (see [What is stored](#what-is-stored)).
- **No daemon, no hooks.** Every command first imports the new transcript lines, then does its job.
- **Open data.** The database is a plain SQLite file. Run your own SQL, or let an agent do it through a JSON command line.

## Quick start

You need Python 3.11 or newer and some Claude Code, Gemini CLI, or Antigravity CLI history.

```bash
git clone https://github.com/<you>/ai-tokens-tracker.git
cd ai-tokens-tracker
alias tracker='python3 "$PWD/src/tracker.py"'   # put this in your shell profile to keep it

tracker report      # import new lines, print tables in the terminal
tracker serve       # import, then open the dashboard at http://127.0.0.1:8799
```

The first run reads your whole history, which can take a few minutes if you have a lot. After that an import takes a second or less.

No Claude Code history yet, or you want to try it first? Generate fake data:

```bash
python3 tools/make_demo.py /tmp/demo-transcripts
TRACKER_SOURCE=/tmp/demo-transcripts TRACKER_DB=/tmp/demo.db python3 src/tracker.py serve
```

## How it works

```
~/.claude/projects/**/*.jsonl                 (Claude Code transcripts, read only)
~/.gemini/tmp/*/chats/session-*.json          (Gemini CLI chats, read only)
~/.gemini/antigravity-cli/brain/*/transcript  (Antigravity CLI logs, read only)
            |
            |  import: new events only, every command
            v
~/.claude/tracker/tracker.db    (SQLite: responses, tool calls, setup facts)
            |
            +--> tracker report    tables in the terminal (--source claude|gemini|antigravity|all)
            +--> tracker serve     local dashboard (127.0.0.1)
            +--> tracker query     one read-only SELECT, JSON out (for agents)
```

1. **Import.** Each tool records responses with model, token counts and timestamps, plus tool calls, skills and MCP uses. The importer reads only what changed since the last run (new JSONL lines for Claude Code and Antigravity CLI, rewritten session JSON files for Gemini CLI), folds git worktrees into their project, and keeps one row per response. Rows stay in the database after a transcript is deleted.
2. **Derive.** From those rows it works out time, step by step. A *step* is one response and its tool results. Each step gets an activity (reading, editing, testing, planning and so on) from rules in `src/activities.toml`, and each turn gets a work type from `src/work_types.toml`. Both are plain rule files you can edit. Each session also gets a *setup snapshot*: which skills and MCP tools were loaded, the instruction files, the model, the effort, and the tool version.
3. **Show.** The dashboard is one HTML file and a small Python server. Every panel is a SQL query declared in `src/dashboards.toml`, so you can change a panel, or add your own page, by editing a text file.

### Three kinds of time

| Time | What it counts |
| --- | --- |
| Wall | First to last line of a session. |
| Active | Time with any activity, yours or the agent's. A pause longer than the **idle cutoff** (5 minutes by default) is left out. |
| Agent | Time the agent spent working on your prompts, with the same cutoff. |

The idle cutoff is in the filter bar under More. The Reference page in the dashboard defines every column and option.

## The dashboard

The sidebar groups the pages. The bar at the top stays in view and holds the period, tool, project, model and idle cutoff. Every view is a link, so reloading, sharing and the Back button restore it.

**Overview** reads top to bottom: totals next to the previous period, then tokens (per day, by kind, by model, by project, by tool), then time and work, then what was loaded versus what was used.

**Explore 3D** picks any two of seven dimensions (model, source, tool, skill, subagent, work group, work activity) and draws every pair as a bar. Height is tokens, colour is agent time. Drag to rotate, scroll to zoom, and use the buttons for the sides and top. The top view turns the chart into a heat map of where the time went.

| Angled view | Top view as a heat map |
| --- | --- |
| ![Explore 3D, angled](docs/screenshots/explore-3d-iso.png) | ![Explore 3D, top view](docs/screenshots/explore-3d-top.png) |

**Models**, **Projects**, and **Sources** show tokens first, then a per-day chart and the detail table. **Work** splits time and tokens across activities.

![Models page](docs/screenshots/models.png)

**Tools and skills** shows what was loaded, what was used, and the share of loaded items that were used. **Setups** gives medians per setup (skills, MCP servers, instruction files, model, effort, version), the cost of a session start, and the instruction files.

![Setups page](docs/screenshots/setups.png)

**Sessions** lists sessions and opens a drawer with the totals, turns and tools of one. **Compare** runs two filter rows, A and B, through the same panels and shows B minus A, with no judgment.

![Compare page: two periods side by side](docs/screenshots/compare.png)

**Query** runs your own read-only SQL, and **Reference** lists every column and option. The page follows your system light or dark setting.

![Overview in light mode](docs/screenshots/overview-light.png)

(The screenshots use generated data from `tools/make_demo.py`, not real usage.)

## What is stored

- Per response: model, token counts (input, output, thinking, cache read, cache write), timestamps, working directory, git branch, version.
- Per tool call: tool name, MCP server and tool, skill name, subagent type, the file path for file tools (`Read`, `Edit`, `Write`, `NotebookEdit`, `read_file`, `read_many_files`, `write_file`, `edit_file`, `replace`), and the first word plus an allowlisted subcommand of shell commands (`Bash`, `run_command`, `run_shell_command`, for example `git status`).
- Setup facts: skill names, tool names, listing sizes (character counts, not text), and for instruction files the path, a content hash and the length.
- **Never stored:** prompt text, model replies, tool output, full Bash commands, file contents.

The database lives in `~/.claude/tracker/`. Delete it and the next run rebuilds it from whatever transcripts still exist. File paths and project names do land in the database and in the dashboard, so keep screenshots of your own data private.

## Use it from an agent

```bash
tracker schema                                   # the schema, written for an agent to read
tracker query --list                             # every dashboard panel and its variables
tracker query --panel "Skills/Loaded vs used" --var project=myapp --var since=30
tracker query --sql "SELECT model, COUNT(*) AS n FROM messages GROUP BY model"
```

`query` prints JSON only, allows one `SELECT`, returns at most 5,000 rows, and stops after 30 seconds. See [the reference](docs/reference.md) for every command and option.

## Current limitations

**Depends on local transcript formats.** There is still no importer for tools outside Claude Code, Gemini CLI, and Antigravity CLI (such as Cursor or Codex).

- **Transcripts expire.** Tools may prune old transcripts (Claude Code deletes them after 30 days by default, `cleanupPeriodDays`). The tracker keeps what it already imported, so run any command at least weekly. Anything older than your transcripts at first run is gone. The tracker never changes your tool settings.
- **No dollars.** It counts tokens, not money. There is no price table, and plan, subscription and cache discounts are not modeled.
- **Estimates and guesses.**
  - Activities and work types come from simple rules, so they are rough. Edit the rule files if yours differ.
  - Time is derived from timestamps and the idle cutoff, so it measures activity, not effort.
  - In Explore 3D, a step that used several tools is split evenly across them.
- **Depends on unofficial formats.** None of the transcript layouts are guaranteed public APIs. A tool update can change them and break or skew an import. Unknown line or event types are counted as skipped, not guessed.
- **A rewritten Claude Code transcript can be missed.** A Claude Code or Antigravity JSONL file rewritten to the same size or larger is treated as growth (Gemini CLI checks `(size, mtime)` and re-reads modified JSON files). Run `tracker import --full` if you suspect a rewrite.
- **Platforms and browsers.**
  - Developed and used on macOS only. It uses only the standard library and should work on Linux, but that is untested. Windows is untested.
  - The dashboard was checked in Chrome only, not Safari or Firefox.
  - The server tests (`tests/test_serve.py`) need local sockets and have been run only by the author.
- **Local, single user.** The dashboard binds to `127.0.0.1` and checks the Host and Origin headers. It has no login and is not meant to be exposed on a network.
- **Large histories are slower.** A first import of a very large history can take minutes, and the Overview takes a few seconds on hundreds of sessions.

## How each tool differs

`src/ingest.py` maps each tool's transcripts into the shared SQLite schema (`src/SCHEMA.md`), tagging every session with `source` (`claude`, `gemini`, or `antigravity`):

- **Claude Code (`~/.claude/projects`, `TRACKER_CLAUDE_SOURCE`):** JSONL transcripts with streamed response chunks, subagent files under `<session>/subagents/`, and session-start attachment listings for loaded skills, tools, and `CLAUDE.md` files.
- **Gemini CLI (`~/.gemini/tmp`, `TRACKER_GEMINI_SOURCE`):** Per-session JSON files under `<project>/chats/session-*.json` mapped via `.project_root` or `~/.gemini/projects.json`. `tokens.input` includes `cached`, while `tokens.output` excludes `thoughts`, so the importer normalizes them to match Claude Code (`input_tokens = max(0, input - cached) + tool`, `output_tokens = output + thoughts`).
- **Antigravity CLI (`~/.gemini/antigravity-cli`, `TRACKER_ANTIGRAVITY_SOURCE`):** `brain/<session_id>/.system_generated/logs/transcript.jsonl` logs mapped via `cache/conversation_metadata.json` (`WorkspaceURIs`). `PLANNER_RESPONSE` and `CHECKPOINT` events carry token counts; `thinking` is recorded as prose rather than a separate token count, so `thinking_tokens` is `NULL`. Tool responses arrive as `GENERIC` events paired in order with prior tool calls.

Gemini CLI and Antigravity CLI logs do not include session-start loaded skill/tool listings, so Setup "loaded vs used" panels only cover sessions that record context listings. Pointing `TRACKER_SOURCE` to a single folder still works for isolated test or demo runs and auto-detects the tool layout.

## Customize

Panels, pages, work types and activities are plain files. Your own copies go in `~/.claude/tracker/` and replace the shipped ones of the same name: `dashboards.toml`, `work_types.toml`. The comments in `src/dashboards.toml` describe the panel format. Details are in [docs/reference.md](docs/reference.md).

## Tests

```bash
python3 -I tests/test_ui.py       # page logic and layout rules, no browser or sockets
python3 -I tests/test_ingest.py
python3 -I tests/test_query.py
python3 -I tests/test_steps.py
python3 -I tests/test_classify.py
python3 -I tests/test_report.py
python3 -I tests/test_demo.py
python3 -I tests/test_serve.py    # needs local sockets
```

The test data is built in code from generic text. The `sanity_*.py` scripts run against your real transcripts and print totals only.

The design notes and the full history of decisions are in [PLAN.md](PLAN.md).

## License

[MIT](LICENSE).
