# AI Tokens Tracker

See where your Claude Code tokens and time go, on your own machine.

> **Works with Claude Code only, for now.** The tracker reads the transcript files that Claude Code writes to `~/.claude/projects`, and it depends on their exact format. It does not read Cursor, Codex, Gemini CLI, Copilot, or any other tool, and it cannot be pointed at them. Supporting another tool means writing a new importer. See [Why it is tied to Claude Code](#why-it-is-tied-to-claude-code).

![Overview page: totals, tokens per day, token mix, models and projects](docs/screenshots/overview.png)

It turns your local transcripts into one SQLite file and opens a dashboard on `127.0.0.1`. You can then compare setups (skills, MCP servers, instruction files, model, effort) with numbers instead of impressions. It reports facts only: tokens, time, and counts of tool calls, MCP calls, skill uses and subagent runs. It never ranks a setup, and it has no dollar amounts.

- **Local and private.** Standard library Python, no network, no account, no telemetry. It stores no prompt text, no replies and no file contents (see [What is stored](#what-is-stored)).
- **No daemon, no hooks.** Every command first imports the new transcript lines, then does its job.
- **Open data.** The database is a plain SQLite file. Run your own SQL, or let an agent do it through a JSON command line.

## Quick start

You need Python 3.11 or newer and some Claude Code history.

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
~/.claude/projects/**/*.jsonl   (Claude Code transcripts, read only)
            |
            |  import: new lines only, every command
            v
~/.claude/tracker/tracker.db    (SQLite: responses, tool calls, setup facts)
            |
            +--> tracker report    tables in the terminal
            +--> tracker serve     local dashboard (127.0.0.1)
            +--> tracker query     one read-only SELECT, JSON out (for agents)
```

1. **Import.** Claude Code records every response with its model, token counts and timestamps, plus the tools, skills and MCP calls it made. The importer reads only the lines added since the last run, folds git worktrees into their project, and keeps one row per response. Rows stay in the database after Claude Code deletes the transcript.
2. **Derive.** From those rows it works out time, step by step. A *step* is one response and its tool results. Each step gets an activity (reading, editing, testing, planning and so on) from rules in `src/activities.toml`, and each turn gets a work type from `src/work_types.toml`. Both are plain rule files you can edit. Each session also gets a *setup snapshot*: which skills and MCP tools were loaded, the instruction files, the model, the effort, and the Claude Code version.
3. **Show.** The dashboard is one HTML file and a small Python server. Every panel is a SQL query declared in `src/dashboards.toml`, so you can change a panel, or add your own page, by editing a text file.

### Three kinds of time

| Time | What it counts |
| --- | --- |
| Wall | First to last line of a session. |
| Active | Time with any activity, yours or the agent's. A pause longer than the **idle cutoff** (5 minutes by default) is left out. |
| Agent | Time the agent spent working on your prompts, with the same cutoff. |

The idle cutoff is in the filter bar under More. The Reference page in the dashboard defines every column and option.

## The dashboard

The sidebar groups the pages. The bar at the top stays in view and holds the period, project, model and idle cutoff. Every view is a link, so reloading, sharing and the Back button restore it.

**Overview** reads top to bottom: totals next to the previous period, then tokens (per day, by kind, by model, by project), then time and work, then what was loaded versus what was used.

**Explore 3D** picks any two of six dimensions (model, tool, skill, subagent, work group, work activity) and draws every pair as a bar. Height is tokens, colour is agent time. Drag to rotate, scroll to zoom, and use the buttons for the sides and top. The top view turns the chart into a heat map of where the time went.

| Angled view | Top view as a heat map |
| --- | --- |
| ![Explore 3D, angled](docs/screenshots/explore-3d-iso.png) | ![Explore 3D, top view](docs/screenshots/explore-3d-top.png) |

**Models** and **Projects** show tokens first, then a per-day chart and the detail table. **Work** splits time and tokens across activities.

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
- Per tool call: tool name, MCP server and tool, skill name, subagent type, the file path for Read, Edit, Write and NotebookEdit, and the first word plus an allowlisted subcommand of Bash commands (for example `git status`).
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

**Claude Code only.** This is the big one. There is no importer for any other agent, and no abstraction layer for adding one yet.

- **Transcripts expire.** Claude Code deletes old transcripts (30 days by default, `cleanupPeriodDays`). The tracker keeps what it already imported, so run any command at least weekly. Anything older than your transcripts at first run is gone. The tracker never changes your Claude Code settings.
- **No dollars.** It counts tokens, not money. There is no price table, and plan, subscription and cache discounts are not modeled.
- **Estimates and guesses.**
  - Activities and work types come from simple rules, so they are rough. Edit the rule files if yours differ.
  - Time is derived from timestamps and the idle cutoff, so it measures activity, not effort.
  - In Explore 3D, a step that used several tools is split evenly across them.
- **Depends on an unofficial format.** The transcript format is not a public API. A Claude Code update can change it and break or skew an import. Unknown line types are counted as skipped, not guessed.
- **A rewritten transcript can be missed.** A file rewritten to the same size or larger is treated as growth. Run `tracker import --full` if you suspect that.
- **Platforms and browsers.**
  - Developed and used on macOS only. It uses only the standard library and should work on Linux, but that is untested. Windows is untested.
  - The dashboard was checked in Chrome only, not Safari or Firefox.
  - The server tests (`tests/test_serve.py`) need local sockets and have been run only by the author.
- **Local, single user.** The dashboard binds to `127.0.0.1` and checks the Host and Origin headers. It has no login and is not meant to be exposed on a network.
- **Large histories are slower.** A first import of a very large history can take minutes, and the Overview takes a few seconds on hundreds of sessions.

## Why it is tied to Claude Code

The importer (`src/ingest.py`) knows the Claude Code transcript layout: one JSON line per event, response ids repeated across streamed lines, tool uses inside responses, subagent files under `<session>/subagents/`, and attachment lines that list the loaded skills and tools. The work classifier, the setup snapshots and the skill and MCP panels all assume those facts. The dashboard and the SQL layer sit on top of the SQLite schema (`src/SCHEMA.md`), so they would work for another tool whose importer filled the same tables. That importer does not exist yet. A pull request that adds one is welcome, but it is a real piece of work.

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
