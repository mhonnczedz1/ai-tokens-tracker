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
python3 -I tracker/tests/sanity_dashboard.py   # manual: dashboard Overview totals vs report totals on real transcripts
python3 -I tracker/tests/sanity_real.py   # manual: imports your real transcripts into a temp DB, prints totals only
```

Plan and progress: [PLAN.md](PLAN.md).
