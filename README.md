# Usage tracker

Turns your local Claude Code transcripts into one SQLite file, so you can compare setups (skills, plugins, MCP servers, CLAUDE.md, model, effort) with numbers. It reports facts only: tokens, time, and counts of tool calls, MCP calls, skill uses, and subagent runs. It never ranks or recommends a setup, and it has no dollar amounts.

Requires Python 3.11 or newer. Standard library only, no network.

## Use

```bash
alias tracker='python3 <path-to-this-repo>/tracker/src/tracker.py'
tracker report                       # import new lines, then print tables
tracker report --since 7d --project myapp --idle 600
tracker serve                        # import, then open the dashboard at 127.0.0.1:8799 (--port, --no-open)
tracker import --full                # re-read every surviving transcript from the start
tracker query --list                 # JSON: every dashboard panel and the variables it uses
tracker query --sql "SELECT ..."     # one read-only SELECT, JSON array of objects on stdout (errors: {"error": ...}, exit 1)
tracker query --panel "Skills/Loaded vs used" --var project=myapp --var since=30
tracker schema                       # print the schema doc for agents (src/SCHEMA.md)
tracker classify                     # re-run work type classification on every turn (import already does new or changed ones)
```

`query` details: the first run on a new database imports every transcript, which can take a few minutes on a large history (one line on stderr says so before and after; stdout stays JSON). After that the import is a second or less. `--no-import` skips it for speed, but needs a database, so run `tracker import` once first (otherwise you get a JSON error saying so). A repeated `--var name=value` keeps the last one. `since` is whole days (`7` or `7d`) or `all`, `idle` is whole seconds. Mistakes in the arguments fail before any import. Panel ids are `Dashboard/Panel title` as printed by `--list`.

Agent tip: tell your agent to run `tracker schema`, then `tracker query` (add `--no-import` for speed). `query` imports new lines first, prints only JSON on stdout, uses the same read-only rules as the dashboard (one SELECT, 5,000 rows, 30 s), and takes `{filter}` and `{sessions}` placeholders and `--var` values like the dashboard does.

Your own dashboards go in `~/.claude/tracker/dashboards.toml` (env `TRACKER_DASHBOARDS`); a dashboard with the same name as a shipped one replaces it. Format: see the comments in `src/dashboards.toml`.

Work types (plan writing, test writing, ...) come from rules in `src/work_types.toml`: first matching rule wins, else `other`. Your own list in `~/.claude/tracker/work_types.toml` (env `TRACKER_WORK_TYPES`) replaces it; a changed file reclassifies old turns on the next run. Each session also gets a setup snapshot (skills, MCP servers, instruction files, model, effort, version) shown on the Setups dashboard with raw medians only (input per prompt includes cache reads and writes). The Skills panel counts a slash command only if the session's skill listing names it, so built-ins like `/clear` are not skills; a session with no skill listing hides its slash commands there (the raw rows stay in the database). Work type globs without a `/` match only the file name.

Every command imports new transcript lines first, so there is no daemon and no hook. The database is `~/.claude/tracker/tracker.db` (override with `TRACKER_DB`); transcripts are read from `~/.claude/projects` (override with `TRACKER_SOURCE`). The tracker only reads `~/.claude`.

## Dashboard

`tracker serve` opens a local page (127.0.0.1 only, no network). The sidebar has these pages:

- Overview: agent time, active time, tokens, sessions, and prompts for the period, each next to the previous period of the same length, plus time and tokens per day and shares by work type, project, main model, skill, MCP server, and tool.
- Work: how time and tokens split across activities (from the step classifier), and subagent runs.
- Projects, Models, Tools and skills, Setups: one share or table per question, as raw numbers.
- Sessions: the latest 200 sessions. A session id (or its row) opens a drawer on the right with that session's totals, turns, and tools. Esc, Close, or Back closes it.
- Compare: two filter rows, A and B (period, project, model, setup), run through the same panels. It shows both numbers and "Difference is B minus A", with no judgment. A starts as the period before B.
- Reference: what every column, filter and option means, with the pages each is shown on. Hovering any column header shows the same definition.
- Explore 3D: see below.
- SQL: one read-only SELECT or WITH statement (5,000 rows, 30 s), with example buttons and the schema guide from `src/SCHEMA.md`. The last query is kept for the browser session only.

The filter bar is Period (last 7, 30, or 90 days, all time, or custom dates), Project, and Model. More holds the idle cutoff, which sets how long a pause still counts as time. A filter that a page does not use is disabled with a note. Every view is a link: the filters live in the URL after `#`, for example `#/overview?period=7&project=myapp`, so reloading, sharing, and the Back button restore it. Time terms (agent, active, wall) show their definition on hover and focus. Numbers are shortened in tiles and tables (hover for the exact value), and "Copy table" copies exact values.

Explore 3D picks any two of six dimensions (model, tool, skill, subagent, work group, work activity) and draws every pair as a bar. Height is total tokens (input, output, cache read, cache write) and color is agent time. A step that made several tool calls or used several skills is split evenly across them, so nothing is counted twice. Agent time here counts only pauses that belong to a step, so it can be a little lower than the Overview figure (time before the first step of a turn has no step to carry it). Drag to rotate, Shift or right drag to pan, scroll or pinch to zoom at the pointer (the + and - buttons zoom at the center), double-click or the 0 key to reset, and the Table button shows the exact numbers. The buttons over the upper right of the chart snap the camera to a side (Front, Right, Back, Left), the angled view (Iso), or straight down (Top), keeping your zoom and pan. Top turns the chart into a map: flat squares colored by time (on a square-root scale, so the quiet cells are not all the same pale shade), dashed outlines for cells with no data, and an outline around the square with the most time. Axis names show in full where there is room, hovering a name shows all of it, and in a side view the axis you cannot read from that angle is listed under the chart instead.

Panels come from `src/dashboards.toml`. Besides `title`, `kind`, and `sql`, a panel can set `width` (full, half, third), `help` (one line under the title), `hidden`, and for tiles `big` and `delta`, or for shares `pct`. A dashboard can set `page` to share a sidebar page with others. The kinds are table, bar, stat, trend, stacked, and share. Before and after, using the shares:

```toml
# before: a plain table
[[dashboards.panels]]
title = "By project"
kind = "table"
sql = """..."""

# after: a share with bars and percents, half width
[[dashboards.panels]]
title = "Share by project"
kind = "share"
width = "half"
help = "Agent time, active time, and tokens per project."
pct = ["agent_s", "active_s", "tokens"]
sql = """..."""
```

## What is stored

- Per response: model, token counts (input, output, thinking, cache read, cache write), timestamps, working directory, git branch, version.
- Per tool call: tool name, MCP server and tool, skill name, subagent type, file path for Read, Edit, Write, NotebookEdit, and the first word plus allowlisted subcommand of Bash commands (for example `git status`).
- Setup facts: skill names, tool names, listing sizes (character counts, no text), and for CLAUDE.md files the path, a content hash, and the length.
- Derived and re-derivable from the rows above (safe to delete, rebuilt on the next run): `session_setup` (one setup snapshot per session), `step_work` (one activity and token attribution per step), and `turn_work` (legacy per-turn work type).
- Never stored: prompt text, model replies, tool output, full Bash commands, file contents.

## Retention

Claude Code deletes old transcripts (30 days by default, see `cleanupPeriodDays` in its settings). Rows already imported are kept even after their transcript is gone, so run any tracker command at least weekly. Raising `cleanupPeriodDays` keeps raw transcripts longer; the tracker never changes it. Do not set it to 0, which disables transcripts entirely.

Known limit: a transcript rewritten to the same size or larger is treated as growth, not re-read; run `tracker import --full` if you suspect that.

## Tests

```bash
python3 -I tracker/tests/test_ingest.py
python3 -I tracker/tests/test_report.py
python3 -I tracker/tests/test_serve.py
python3 -I tracker/tests/test_classify.py
python3 -I tracker/tests/test_query.py
python3 -I tracker/tests/test_steps.py
python3 -I tracker/tests/test_ui.py      # no sockets or browser needed
python3 -I tracker/tests/sanity_dashboard.py   # manual: dashboard Overview totals vs report totals on real transcripts
python3 -I tracker/tests/sanity_ui.py     # manual: imports your real transcripts, runs the Overview and Work panels, prints invariants and seconds per panel only
python3 -I tracker/tests/sanity_real.py   # manual: imports your real transcripts into a temp DB, prints totals only
```

Plan and progress: [PLAN.md](PLAN.md).
