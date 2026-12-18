# AI Tokens Tracker: spec, plan, tracker

Status: Phases 1 to 7 are done and merged (Phase 5, the MCP server, was dropped by the user). Phase 8 (release as a standalone open source repo) is in progress: repo split, demo data, LICENSE, README and screenshots are done and committed. Not yet done by the user: choose the remote, set the real clone URL in the README, and run `tests/test_serve.py` (needs sockets). This file was written when the tracker lived in a `tracker/` folder of another repo, so older sections say `tracker/src` where the folder is now `src`.

## Intent and why
People tune their AI coding agent setup (skills, plugins, MCP servers, CLAUDE.md, model, effort) without numbers. This tool is "Splunk for agent logs": it turns local agent transcripts into clean, queryable data (tokens, time, tool calls, MCP calls, skill use) so the user can compare setups themselves. The tool reports facts. It never judges a setup.

## Goals
- Import Claude Code transcripts into one local SQLite file, incrementally and cheaply on every run.
- Per project, session, model, and day: wall time, active time, agent time, input / output / cache read / cache write tokens, tool calls, MCP calls (server, tool), skill uses, subagent runs.
- One command opens a local browser dashboard of saved queries with dropdown variables. Raw SQL box as an extra.
- AI agents can read the same data: CLI returning JSON plus a short schema doc.
- Keep the data after Claude Code deletes old transcripts.

## Non-goals (v1)
- Other agents (Codex, Gemini). Later, via a "write a row" command.
- Dollar amounts of any kind: no price tables, no cost computation, no Claude Code cost estimate. Numbers only (tokens, time, counts).
- An MCP server (dropped by the user). Agents use the JSON CLI.
- Storing prompt text, model replies, tool output, or Bash commands.
- Charts beyond simple bars, auth, multi-user, remote access, hooks, background daemons.

## Anti-goals (must never happen)
- Never recommend, rank, or score setups, and never label a setup "better".
- Never send data off the machine: no network calls, no CDN assets; the server binds to 127.0.0.1 only.
- Never require a non-stdlib dependency.
- Never edit Claude Code settings, hooks, or transcripts. The tracker only reads `~/.claude`.
- Never delete DB rows because a transcript disappeared.

## Constraints
- Python 3.11+ stdlib only (`sqlite3`, `json`, `tomllib`, `http.server`, `argparse`). macOS system Python is 3.9, which has no `tomllib`, so 3.11+ is required (user confirmed) and older versions exit with a clear message.
- Public repo. No personal paths, project names, or internal service names in sources, tests, docs, or screenshots; public domains only. (Until Phase 8 it lived in a `tracker/` folder of the `claude-code-setup` repo.)
- Test fixtures are synthetic transcripts built in code with generic text. Never copy real transcript lines.
- Sanity checks against real logs print aggregates only (counts, totals, ratios, public model names). Never names, paths, or text.
- Repo test style: standalone scripts, `python3 -I tracker/tests/test_x.py`, print `ok` / `FAIL` per case, exit 1 on failure. Paths overridden by env vars so tests never touch real state (same pattern as `CLAUDE_ATTN_DIR`).
- Schema changes after Phase 1 must be additive (`ALTER TABLE ADD COLUMN`, new tables, `PRAGMA user_version`). A "drop and rebuild" migration would lose data whose transcripts were already pruned.

## Approaches considered
| | Approach | Verdict |
|---|---|---|
| A | Python stdlib, SQLite storage, SQL as the query language, canned panels on top | **Chosen.** Zero install, one file DB, SQL is known to users and agents, window functions available (SQLite 3.25+). |
| B | Custom Splunk-style pipe language over the DB | Rejected: large to build and test, weaker than SQL, agents already write SQL. |
| C | DuckDB or Grafana over raw JSONL | Rejected: heavy deps and services, breaks "one simple command", rescans 2.4 GB of JSONL per query, and loses data when transcripts are pruned. |

## Decisions
**Made by the user:** approach A; canned dashboards with variables as the main path, raw SQL as an extra, dashboards in a user-editable config file; v1 reads Claude Code only; agent access via JSON CLI plus schema doc, no MCP server; Python 3.11+; store file paths and first word of Bash commands; capture raw setup facts from Phase 1; project = launch directory with worktrees folded in; no dollar amounts or cost estimates; work types as user-editable TOML rules, re-runnable, rough is fine; setup snapshots later; first deliverable is a small prototype; code lives in `tracker/` inside `claude-code-setup`.

**Calls made by me (marked [mine], each can be overruled):**
- [mine] DB at `~/.claude/tracker/tracker.db` (env `TRACKER_DB`). Source dir `~/.claude/projects` (env `TRACKER_SOURCE`).
- [mine] Every command (`report`, `serve`, `query`) runs an incremental import first. No hooks, no daemon.
- [mine] Store no text content. Do store: file paths of file tools (Read, Edit, Write, NotebookEdit), the first word of Bash commands (`pytest`, `git`), and setup facts from attachments (skill names, MCP tool names, CLAUDE.md path plus content hash). Reason: transcripts are pruned after about 30 days, so anything not captured now can never be classified later (work types, setup snapshots).
- [mine] Capture setup facts raw in Phase 1 (one small table), interpret them in Phase 3.
- [mine] Project = the session's launch directory, with worktree folders folded into their repo root.
- [mine] Time is computed at query time from stored timestamps so the idle cutoff is a dashboard variable (default 300 s).
- [mine] Dashboards and work types both in TOML. The plan moves into `tracker/PLAN.md` at the start of Phase 1 and is the live tracker from then on.
- [mine] No install script. README gives an alias: `alias tracker='python3 <repo>/tracker/src/tracker.py'`.

## Verified facts and risks (recon of real logs, structure only)
Corpus on the dev machine: 1,272 `.jsonl` files, 2.4 GB, about 210k lines, 0 malformed. 326 main session files, 928 subagent files, 18 non-transcript `.jsonl` files. Line types seen: assistant, user, attachment, system, last-prompt, mode, permission-mode, queue-operation, file-history-snapshot, file-history-delta, tools-used, pr-link, cost-state, fork-context-ref, ai-title, continued-in, agent-name, and others. Parser must ignore unknown types.

**1. Streaming duplicates (fact).** Claude Code writes one line per content block. All lines of one API response share `message.id` and `requestId`. 79,744 assistant lines hold only 40,312 distinct ids, so summing per line overcounts tokens about 2x. In 28,474 multi-line groups, usage was identical on every line and there was exactly one `requestId` per id.
Rule: one `messages` row per `message.id`; on conflict keep `MAX()` of each usage field (correct even if an older version wrote partial usage). Tool calls are collected from every line, keyed by `tool_use.id`. Skip `message.model == "<synthetic>"` (local error and interrupt lines, zero usage).
Check: deduped totals (main plus subagent files) vs the session's own `cost-state` line: output-token ratio median 1.00, p10 0.96 over 301 sessions. Main file only: p10 0.54, so subagent files must be included.

**2. Subagents (fact).** Sidechain turns live in separate files: `<project-dir>/<sessionId>/subagents/agent-<agentId>.jsonl`, and workflow agents under `<sessionId>/subagents/workflows/<wf-id>/agent-<agentId>.jsonl`. Every line has `sessionId` equal to the parent session, `isSidechain: true`, and `agentId` equal to the file name. A sibling `agent-<agentId>.meta.json` has `agentType`, `model`, `effort`, `toolUseId`, `spawnDepth`, `finished`; `toolUseId` is the parent's `Agent` tool_use id (400 of 400 sampled resolved). No sidechain lines were found inside main files, but the parser accepts them (older versions).
Fork subagents copy parent history: 68 message ids appear in both a main and a subagent file. Rule: import a main file before its subagent files and `INSERT OR IGNORE` on `message.id`, so the copy is ignored.
Import only `<dir>/<uuid>.jsonl` and `<dir>/<uuid>/subagents/**/agent-*.jsonl`. Everything else is skipped (plugin-written logs in plugin subfolders, workflow `journal.jsonl`, memory files, `tool-results/` dirs).

**3. Time (fact plus proposal).** Lines carry `timestamp`; most have no duration. Available but partial: `system` lines with `subtype: turn_duration` and `durationMs` (only 175 of 325 sessions), assistant `thinkingDurationMs` and `toolInputStreamMs`, `toolUseResult.durationMs` on some tools, and `cost-state` (`totalDuration`, `totalAPIDuration`, `totalToolDuration`). `cost-state.totalDuration` is process lifetime (median 1.12x, p90 20x the transcript span), so it is not work time. Timestamps are not strictly ordered (about 1.2% of lines step back more than 1 s), so always sort.
Rules (main and subagent timestamps merged per session, sorted):
- `wall_s` = last minus first timestamp.
- `active_s` = sum of gaps between consecutive timestamps where gap <= idle cutoff (default 300 s).
- `agent_s` = same sum, but only gaps inside a turn (from a human prompt to the last line before the next human prompt).
- Human prompt = user line with `origin.kind == "human"`; for lines without `origin`, a non-meta user line whose content has no `tool_result` block. (`origin.kind` `peer` and `task-notification` are not human.)
Risk: a single tool run longer than the cutoff is dropped from active time. Cross-check: `turn_duration` sum / gap-active at 300 s has median 0.36, consistent with active time also including human think time.

**4. Skill and plugin context cost (fact).** No per-skill token counts exist. Context cost is visible only inside `input_tokens` / cache counts. What is visible: attachment lines `skill_listing` (`names`, `skillCount`, `content`, written once at session start, median about 34k chars of JSON), `instructions` (`files[]` with `path` and `content`: the CLAUDE.md files), `deferred_tools_delta` (`addedNames`, including MCP tools), `mcp_instructions_delta`, `agent_listing_delta`, `invoked_skills`. A rough proxy is chars / 4, flagged as an estimate.
Also present: assistant fields `attributionSkill`, `attributionPlugin`, `attributionMcpServer`, `attributionMcpTool`, `attributionAgent`, Claude Code's own attribution of a request. They do not mean "this line called it" (only 1,518 of 6,653 MCP-attributed lines contain that server's tool_use). Store them raw. 39 sessions had `attributionSkill` with no `Skill` tool call: skills also start from slash commands (user lines starting `<command-name>`), so skill use = `Skill` tool calls plus slash commands, kept apart by a `via` column.
MCP names are `mcp__<server>__<tool>`; 3 of 4,536 had no tool part. Rule: split on `__`, part 2 is the server, the rest joined is the tool (may be empty). Subagent tool is `Agent` (accept `Task` too, older name).

**5. Project mapping (fact plus rule).** The directory name is the launch cwd with every non-alphanumeric character replaced by `-` (325 of 325 matched). It is lossy, so never decode it; use `cwd` from the lines. 266 of 325 sessions stay in one cwd; 58 later move into subdirectories of the launch dir; 1 leaves it. No worktree paths were seen locally.
Rule: `project` = first `cwd` of the main file, with a `/.claude/worktrees/<name>` or `/.worktrees/<name>` component and everything after it removed. Each message also keeps its own `cwd` and `gitBranch`. Display name is the last path component. Sessions with no `cwd` (metadata-only files) get `project = NULL` and are left out of reports.

**6. Retention (fact).** No `cleanupPeriodDays` in user settings, so Claude Code's default applies (30 days, cleanup at startup, per Claude Code docs). Observed: 0 transcripts older than 60 days, 31 between 30 and 60. So history is already gone past about a month, and the DB is the only long-term record.
Rules: rows are never deleted when a file vanishes (`files.missing = 1`). README tells users to run any tracker command at least weekly, and that raising `cleanupPeriodDays` keeps raw transcripts longer (the tracker never sets it). Risk (unverified): per the docs, `0` disables transcripts entirely; README warns against it.

**Other risks.** Transcript format changes between Claude Code versions (store `version` per message; count skipped lines in the import summary). `cost-state` across a resumed session not checked (unverified, no resumed sample found). A full first import parses about 2.4 GB of JSON; expect minutes; if over 5 minutes, add a substring prefilter on line type before `json.loads`.

## Data model (SQLite, WAL, `busy_timeout` 5000)
- `files(path PK, session_id, agent_id, size, mtime, offset, missing DEFAULT 0, imported_at)`. Incremental read: seek to `offset`, read to EOF, process only up to the last `\n`, store the new offset. If `size < offset`, delete that file's rows and re-read from 0.
- `sessions(session_id PK, project, first_cwd, encoded_dir, started_at, ended_at, version, entrypoint, n_prompts)`. The `cost-state` lines are not imported (they carry dollars); only the manual sanity check in 1.9 reads them.
- `messages(message_id PK, src, session_id, agent_id, is_sidechain, ts, request_id, model, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, cache_write_5m, cache_write_1h, web_search, web_fetch, service_tier, speed, effort, cwd, git_branch, version, attr_skill, attr_plugin, attr_mcp_server, attr_agent)`. Dedupe rule above.
- `tool_calls(tool_use_id PK, src, message_id, session_id, agent_id, ts, name, kind, mcp_server, mcp_tool, skill, subagent_type, file_path, bash_head, result_ts, is_error)`. `kind` in `builtin | mcp | skill | agent`. `result_ts` and `is_error` set from the matching `tool_result` block.
- `skill_uses(src, session_id, agent_id, ts, skill, via)`. `via` in `tool | slash`.
- `agents(agent_id PK, session_id, parent_tool_use_id, agent_type, model, effort, spawn_depth)` from `meta.json`.
- `activity(src, session_id, agent_id, ts, kind)`. One row per timestamped user / assistant / attachment / system line; `kind` in `prompt | other`. Drives all time math.
- `context_items(src, session_id, ts, kind, name, sha1, chars)`. Raw setup facts: one row per skill name, MCP tool name, agent type, and instructions file (path, content hash, length). No content.
- `src` = file path, so a rewritten file can be cleared. Total input = `input + cache_read + cache_write`; reports show all four.

## Architecture and layout
```
claude-code-setup/
  install.sh, uninstall.sh, src/, tests/   untouched (notification tool)
  README.md                                one added section linking to tracker/README.md
  tracker/
    PLAN.md          this document, the live tracker
    README.md        usage, privacy (what is and is not stored), retention advice
    src/
      tracker.py     CLI: import | report | serve | query | classify | schema
      ingest.py      file discovery, incremental read, line parsing, row writes
      schema.sql     tables and indexes
      queries.py     time SQL (window functions over activity) and report queries
      serve.py       Phase 2: local HTTP server and JSON API
      index.html     Phase 2: single static page, vanilla JS, no external assets
      dashboards.toml  Phase 2: shipped dashboards and variables
      work_types.toml  Phase 3: shipped work type rules
      activities.toml  Phase 5b: shipped activity taxonomy and per-step rules
      steps.py       Phase 5b: step classifier, token labels, step_work writes
      schema_v3.sql  Phase 5b: step_work, work_activities, step_tokens
      SCHEMA.md      Phase 4: schema doc for agents
    tests/
      fixtures.py    builds synthetic transcript trees in a temp dir
      test_ingest.py, test_report.py, test_serve.py, test_classify.py, test_query.py, test_steps.py
      sanity_real.py, sanity_steps.py manual checks on real logs, aggregates only
      test_ui.py (no sockets, no browser), ui_demo.toml, sanity_ui.py (Phase 6)
      Explore 3D (Phase 6 extra): queries.explore3d_sql, serve.run_explore3d, the explore-3d page in index.html
```
The notification tool shares no code, no state, and no install step with `tracker/`. No hooks are added.

## Implementation plan and tracker
Each task ends with its check. Run tests from the repo root.

### Phase 1: prototype (import plus CLI report)
Skipped on purpose: dashboard, JSON output, work types, setup interpretation, installer, context-cost estimates.
- [x] 1.1 Move this plan to `tracker/PLAN.md`. Create `tracker/README.md` (stub: purpose, alias, privacy list, retention advice) and the `src/`, `tests/` folders. Add a short "Usage tracker" section to the root README. Check: a recursive grep of `tracker/` for the macOS home prefix finds nothing.
- [x] 1.2 `tests/fixtures.py`: function `build(root)` that writes a synthetic tree, generic text only. Contents: session A (launch dir `/work/demo`): one response streamed over 3 lines with the same id (thinking, text, tool_use Read); an MCP call `mcp__demo_server__search`; a malformed `mcp__solo`; a `Skill` call; a slash-command prompt; an `Agent` call plus `subagents/agent-x1.jsonl` and `agent-x1.meta.json` whose `toolUseId` matches, with one forked copy of a parent message id; a workflow agent under `subagents/workflows/wf_1/`; a `tool_result` with `is_error`; a `<synthetic>` line; one out-of-order timestamp; a 20-minute idle gap; a `turn_duration` line; two `cost-state` lines; `skill_listing`, `instructions`, `deferred_tools_delta` attachments; an unknown line type; a malformed JSON line; a prompt containing `FIXTURE-SECRET-TEXT`. Session B: launch dir `/work/demo/.claude/worktrees/feat`, later cwd in a subdir. Session C: metadata lines only. Non-transcripts: `<dir>/some-plugin/log.jsonl`, `subagents/workflows/wf_1/journal.jsonl`, `memory/MEMORY.md`. Expected numbers live in a dict next to the builder.
- [x] 1.3 `schema.sql` with the tables above, indexes on `session_id` and `ts`, `PRAGMA user_version = 1`.
- [x] 1.4 `ingest.py`: discovery (main files first, then their subagent files), incremental read, parsing rules from the facts section, one transaction per file, `meta.json` into `agents`. Returns counts (files new / grown / rewritten / missing, lines, skipped).
- [x] 1.5 `tests/test_ingest.py` cases, each against the fixture dict: streamed message counted once with all its tool calls; MCP server/tool split including the malformed name; skill uses via tool and via slash; subagent rows carry parent `session_id`, `agent_id`, and `agents.parent_tool_use_id`; forked copy counted once and attributed to the main file; non-transcripts ignored; `<synthetic>` excluded; unknown and malformed lines counted as skipped; `tool_result` sets `result_ts` and `is_error`; project for A is `/work/demo`, for B is `/work/demo` (worktree folded); C has no project; `FIXTURE-SECRET-TEXT` absent from `iterdump()` of the DB.
- [x] 1.6 Incremental cases in the same file: import half a file, append the rest, import again, totals equal a fresh full import; a partial last line is not consumed until completed, then counted once; a shrunk file is re-read without duplicates; a deleted file keeps its rows and gets `missing = 1`; a second import with no changes writes 0 rows.
- [x] 1.7 `queries.py`: time SQL (LAG over sorted `activity`, cutoff bound as `:idle`) giving `wall_s`, `active_s`, `agent_s` per session; report queries by project, session (latest 20), model, tool, MCP server/tool, skill, subagent type. Filters `--since 7d|30d|all`, `--project`, `--idle`.
- [x] 1.8 `tracker.py import` (with `--full`: re-read every surviving transcript from byte 0, idempotent, so fields added later backfill for sessions whose transcripts still exist) and `tracker.py report` (plain text tables; columns: sessions, prompts, active, agent, input, output, cache read, cache write, tool calls, MCP calls, skill uses). `tests/test_report.py`: time values for session A match hand-computed numbers in the fixture dict (with idle 300 and 1800); every section prints; Python below 3.11 exits with a clear message.
- [x] 1.9 `tests/sanity_real.py`: imports real `~/.claude/projects` into a temp DB, prints only: file and row counts, token totals per kind, per-model token totals, deduped vs `cost-state` output ratio quantiles, first-import seconds, second-import seconds and new rows. Pass: ratio median >= 0.99 and p10 >= 0.95, second import writes 0 rows in under 5 s. Record the numbers here.
  - Result (real logs, 1,274 files, about 212k lines, re-run after the review fixes): first import 161 s (earlier runs 95 to 130 s; under the 5 minute limit, so no substring prefilter). Deduped output tokens vs `cost-state` over 308 sessions: median 0.998, p10 0.956, p90 1.000 (field `outputTokens`). Skipped lines: 0 once `atis-latch` is ignored (it was the whole 3.6% before).
  - "No new rows" is judged on the third import, because live sessions keep appending during the first import and the second import settles them (second: 0.2 s, 9 rows, 2 grown files; third: 0.1 s, 0 rows). PASS.
- [x] 1.10 Phase review and commit (code, tests, this tracker). Check staged files: no DB, no logs, no real transcript data.

Review fixes (applied before 1.10): human-prompt fallback excludes compact summaries, `<local-command`, `[Request interrupted`, `<bash-` lines; `bash_head` skips `NAME=value`, `sudo`, `env`, uses the basename, NULL if it still has `=`; `user_version` is set last in `schema.sql`; each line is handled in a savepoint so odd shapes count as skipped (per-type counts printed by `import`); tool_use blocks without `id` are skipped; copied attachments in forked subagent files do not duplicate `context_items` (unique index); `atis-latch` is ignored; `messages.effort` reads `effort` or `perTurnEffort`; `messages.attr_mcp_tool` added; `agents` is filled from `meta.json` whenever it has no row; a same-size rewrite is not detected (documented limit).

### Phase 2: dashboard with variables and shipped queries
Skipped on purpose: charts beyond CSS bars, saved user edits from the UI, CSV export, auth.
- [x] 2.1 `dashboards.toml`: `[vars.*]` with `label`, `default`, and either `options = [...]` or `options_sql` (project, model, since, idle). `[[dashboards]]` with `name` and `[[dashboards.panels]]` (`title`, `kind = "table" | "bar" | "stat"`, `sql`). Variables are SQL named parameters; "all" binds NULL, queries use `(:project IS NULL OR project = :project)`. Shipped dashboards: Overview (stat totals, tokens per day), Projects, Sessions, Models, Tools and MCP, Skills, Subagents. A user file `~/.claude/tracker/dashboards.toml` is loaded after the shipped one; same dashboard name replaces it.
- [x] 2.2 `serve.py`: `ThreadingHTTPServer` on `127.0.0.1`, `--port` default 8799. Routes: `/` (index.html), `GET /api/dashboards`, `GET /api/panel?d=&p=&<vars>`, `POST /api/sql`. All queries on a read-only connection (`file:...?mode=ro`, `PRAGMA query_only=ON`), single statement, 5,000-row cap, errors returned as JSON. `tracker serve` imports first, then opens the browser with `webbrowser`.
- [x] 2.3 `index.html`: dashboard tabs, one dropdown per variable used, panels rendered as tables, stat tiles, or CSS width bars; collapsed "SQL" box with a results table. No external URLs (test greps for `http` outside `127.0.0.1`).
- [x] 2.4 `tests/test_serve.py`: server on port 0 in a thread over the fixture DB; every shipped panel runs with vars at "all" and at a specific value; `/api/sql` returns rows for a SELECT and an error for `DELETE`, `ATTACH`, and two statements; server address is `127.0.0.1`.
- [x] 2.5 Manual check on real data: open the dashboard, confirm Overview totals equal `tracker report` totals. Phase review and commit.

Review fixes (applied before 2.5): POST needs `Content-Type: application/json` (415), any foreign `Origin` is refused (403), body size 0 to 1,000,000 (413); string and blob length limit of 10 MB on the read-only connection; conversion errors return JSON; `dashboards.toml` entries are validated with messages naming the dashboard, panel, or var, a bad user entry is skipped and listed in `errors` (shown as a banner), and the shipped dashboards stay; the page no longer assumes a dashboard exists and fetch failures show an error; the Overview Totals panel obeys the Model dropdown (sessions that used that model), and a test checks every panel uses every variable its dashboard shows (except `:idle`); day and start times are local time; CSP and `nosniff` headers; default port is 8799, and a busy port prints one line and exits 1.

### Phase 3: setup snapshots and work types
Skipped on purpose: scanning `~/.claude` settings or plugin folders (transcripts already carry what was loaded, retroactively), diffs beyond added / removed names, any scoring.
- [x] 3.1 Setup snapshot per session from `context_items` plus `messages`: sorted skill names, MCP server names (from `mcp__*` tool names), agent types, instructions file hashes, main model, effort, version. Store `session_setup(session_id, setup_id, skills_hash, mcp_hash, instructions_hash, model, effort, version)` where `setup_id` is a short hash of all parts. `setup_changes` view: per project, consecutive sessions whose `setup_id` differs, with items added and removed.
- [x] 3.2 Dashboard "Setups": per project and setup, sessions, prompts, and medians of tokens per prompt and active time per prompt. Raw numbers only, no ranking or colors.
- [x] 3.3 `work_types.toml` default list, first match wins, else `other`. Rule fields: `tools`, `paths` (globs on `file_path`), `skills`, `bash` (on `bash_head`). Defaults: plan writing (edits to `*plan*.md`, `*spec*.md`, or a plan-named skill), test writing (edits to test paths), code writing (edits to other code files), docs (edits to `*.md`), review (review-named skills), shell and ops (Bash only), research (read and search tools only, no edits). User file `~/.claude/tracker/work_types.toml` replaces the default.
- [x] 3.4 `tracker classify`: classify each turn (prompt to next prompt) into `turn_work(session_id, turn_start, work_type)`, delete-then-insert so it re-runs on all old data. `import` calls it for new turns. Dashboard "Work types": time and tokens per work type.
- [x] 3.5 `tests/test_classify.py`: fixture turns land in the expected types; a changed rule file reclassifies old turns; unknown rule keys give a clear error. Phase review and commit. (Tests written; the phase review and the commit are left to the user.)

Choices made in Phase 3:
- Schema version 2 is `schema_v2.sql`, applied alone to a version 1 database and after `schema.sql` on a new one. It only adds tables (`session_setup`, `turn_work`) and views (`setup_items`, `skill_uses_shown`, `setup_changes`). `session_setup` also keeps item counts so the dashboard can show them.
- Setup items per session are the union over all listings in the session (resumed or compacted sessions list again), because `context_items` keeps each distinct item once. On the real data 6 of 328 sessions had more than one skill listing. Instruction files count by path plus a short content hash, so an edited CLAUDE.md is a changed setup. MCP servers come from `mcp__<server>__<tool>` names in `deferred_tools_delta`.
- Agent types are left out of the snapshot: only usage is recorded (`agents`), not what was available, and usage would make every session a new setup. Model and effort are the most common values on main-conversation messages. Version is part of the setup id as the plan says; model, effort, and version changes show in `setup_changes.also_changed` with empty added and removed lists.
- Import recomputes `session_setup` and `turn_work` for sessions whose files were read in that run, plus any session without rows. `turn_work` keeps a hash of the rules; a changed rule file reclassifies every turn on the next command, so `tracker classify` is only needed to force it.
- Rule fields: `tools`, `only_tools` (all calls in the turn are in the list), `paths` (edits only: Edit, Write, NotebookEdit), `skills`, `bash`. All listed fields must match; a repeated name gives an OR. A bad rule file stops the command with a message naming the rule, after the import has been saved, and leaves old classifications alone.
- Skills: raw `skill_uses` rows are kept. The view `skill_uses_shown` keeps Skill tool calls and only those slash commands named in the session's skill listing. The Skills panel, `report`, and the Overview skill count all use it. On the real data none of 112 slash commands matched a listing (all were built-ins), so skill uses went from 247 to 135.
- `median()` is a SQL aggregate registered on the read-only connection, so panels and `/api/sql` can use it.

Review fixes (applied after the first Phase 3 build): schema scripts are idempotent (`IF NOT EXISTS`) and run as one `BEGIN IMMEDIATE ... COMMIT` per upgrade, so concurrent starters and half-done migrations are safe; derived rows carry a per-session watermark (`wm` = latest `files.imported_at`) and any session whose watermark differs is rederived, replacing the "imported this run" window (a crash between import and classify, or a bad rules file fixed later, catches up); the rules hash includes a `VERSION` constant in `classify.py`; Work types has an "(outside turns)" row so its columns add up to Overview (sessions with no human prompt, responses before the first prompt); default rules gained `MCP calls` and `shell and ops` is now "Bash used" placed after `research`; globs without `/` match file names only; `setup_changes` ignores sessions with no prompts; Setups column renamed `median_input_incl_cache_per_prompt`; a rules error prints the import counts and says the import was saved.

### Phase 4: agent access
Skipped on purpose: MCP server (dropped), writes from agents.
- [x] 4.1 `tracker query --sql "<SELECT>"` and `tracker query --panel <dashboard>/<panel> --var project=x`: JSON array of objects on stdout, errors as `{"error": ...}` with exit 1. Same read-only rules as `/api/sql`, and it must call `queries.add_functions` (the `median` aggregate) on its connection like `serve.query` does. `tracker query --list` lists panels and variables.
- [x] 4.2 `SCHEMA.md` (under 80 lines): tables, columns with units, dedupe and time rules, project rule, five example queries. `tracker schema` prints it.
- [x] 4.3 `tests/test_query.py`: JSON parses, panel results equal `/api/panel` results, writes rejected, every example query in `SCHEMA.md` runs on the fixture DB. Phase review and commit. (Tests written; the phase review and the commit are left to the user.)

Choices made in Phase 4:
- `tracker query` reuses `serve.query` (read-only connection, authorizer, row and time limits, `median`). `serve.py` gained `find_panel` and `run_sql` so the CLI and `/api/panel` share one path; `src/cli_query.py` only parses arguments and prints JSON. `--sql` also expands `{filter}` and `{sessions}` and binds every variable, which `/api/sql` does not; the read-only rules are the same.
- Stdout is JSON only: import counts are not printed, a work type rules error becomes a stderr warning and the query still runs. `--list` and `--no-import` skip the import. `--list` returns `{panel, kind, vars}` per panel. A result cut at 5,000 rows warns on stderr.
- `SCHEMA.md` lives in `src/` and its example queries are the five fenced `sql` blocks, which the test runs.
- Extra panels: "Loaded vs used" on Skills (sessions loaded and used per listed skill) and on Tools and MCP (per MCP server: sessions loaded, sessions used, calls; servers, not tools, because tools come from a listing delta), and "Usage per setup" on Setups (skills and MCP servers used per setup, with calls and sessions). The first two use only project and since, like the other panels on their dashboards; the setup panel also honours model. Skill uses outside a session's listing do not appear in "Loaded vs used".
- `test_serve.py` and `sanity_dashboard.py` need local sockets; where they are blocked, every shipped panel is run through `serve.run_panel` instead (also done in `test_query.py`).

Review fixes (Phase 4):
- Migrations wait for the lock: `ingest.connect` uses a 30 s timeout and busy timeout, and retries the switch to WAL, which could fail with "database is locked" even with a busy handler. The thread test now uses 8 starters over 8 rounds and checks the tables exist.
- `since` and `idle` are validated in `serve.bind`, so `/api/panel` and `tracker query` agree: `since` is `all` or whole days (`7d` accepted), `idle` is whole seconds.
- `tracker query` always prints JSON (bytes as hex, nan and inf as null), validates the mode, `--var`, and panel id before the import, resolves panel ids against every dashboard name (slashes allowed), prints first-import progress on stderr, and turns a failed import or a missing database under `--no-import` into a JSON error.
- "Loaded vs used" joins used to loaded per session and name, so used never exceeds loaded; uses of unlisted items are excluded there and still show in Skill uses and MCP calls.
- `SCHEMA.md` states input excludes cache, the fan-out rule, subagent rows, `{filter}` dropping NULL projects, and the variable forms; two example tests assert real values.

### Phase 5b: Step-level classification

Status: Done and committed. This phase was approved with the user decisions listed under Decisions, and it comes before any UI phase; it is self-contained so the UI branch can merge later. Task ids CL-x.y are stable.


#### Intent and why
The tracker labels each turn (a human prompt up to the next one) with one of 9 rough work types. A turn mixes reading, editing, testing, and git, so one label per turn hides where time and tokens went. The user wants a finer, fixed taxonomy (5 groups, 20 activities) and the reasoning tokens the logs already carry. This phase labels each model response (a step), splits its tokens into four labels, and gives time and tokens per activity and group. Facts only, labeled with how they were derived (rule, proxy, estimate).

#### Goals
- Every step gets exactly one activity (a leaf); its group is derived from the id.
- Per activity and per group: steps, agent time, and the four token labels Input, Output, Reasoning, Cached.
- Sums are exact: labels add up to the message totals, and group time adds up to agent time.
- Each number says how it was derived: `basis` rule, proxy, estimate, or none, plus a `coarse` flag for steps imported before the new facts existed.
- Rules are user-editable TOML, re-runnable over old data, like work types today.

#### Non-goals
- Splitting one step across several activities (parallel calls get one activity by priority).
- Reading message text to classify (questions, plans, intent). No text is stored or scanned except the fixed checks named below.
- A per-step UI view, a stored turn-level table, or changes to `tracker report`.
- Migrating or deleting the 9 work types: `turn_work` keeps working as legacy.

#### Anti-goals (inherited from tracker/PLAN.md)
- No ranking, scoring, "better" or "worse", no good/bad framing. Panels order by taxonomy id, by day, or by volume.
- No network, no non-stdlib dependency, no writes to `~/.claude`, no deleted rows when transcripts vanish, no dollar amounts.
- Never store prompt text, replies, tool output, file contents, or full Bash commands.

#### Constraints
- Python 3.11+ stdlib only. Schema changes additive (new tables, new columns, `PRAGMA user_version` 3), atomic and race-safe like the existing migrations.
- Public repo: no personal paths, names, or internal service names; synthetic fixtures; real-data checks print aggregates only; no em dashes or en dashes anywhere; plain ASCII.
- Tests are standalone scripts (`python3 -I tracker/tests/test_x.py`, ok or FAIL per case, exit 1 on failure), no sockets, no browser. Executed by Sonnet at medium effort, one reviewer per task.
- Backward compatible: every existing panel id keeps working in `tracker query --panel` and `/api/panel` with the same columns; `/api/sql`, `tracker report`, and user `work_types.toml` / `dashboards.toml` files keep working.

#### Decisions
**Made by the user:** the taxonomy below with these exact names and definitions; the four token labels; the direction proposed in the four points below ("Yes please").

**Calls made by me ([mine], each can be overruled):**
- [mine] The unit is the step: one assistant message (one `messages` row) plus its tool calls. One activity per step; the group is the id before the dot.
- [mine] Parallel tool calls: the step takes the activity of the earliest rule (file order) that any of its calls matches. Alternative not built: split time and tokens proportionally across calls.
- [mine] Token labels (refined after the investigation, see Token labels): Output = output minus thinking; Reasoning = thinking; Input = context growth since the same agent's previous step; Cached = cache reads plus cache writes that re-store context already sent. This deviates from the user's wording (cache writes under Cached) only for writes of genuinely new content, which become Input. Confirmed by the user (decision 1).
- [mine] Input is attributed to the previous step's activity (it ingests that step's tool results and output); the first step of a turn or of a subagent gives its Input to 1.1. Cached and Output stay with the step's own activity.
- [mine] Step time: each agent-time gap belongs to the latest step whose first line is at or before the gap's end (same turn). The user's "gap to the next step" wording would give a step's thinking time to the previous step; this rule gives it to the step itself. Totals are identical.
- [mine] New stored facts: `messages.thinking_tokens`, `tool_calls.bash_cmd` (first real command word plus a shipped allowlisted subcommand), and `context_items` rows of kind `listing` (listing attachment sizes, no content). Not stored: a Write create/update flag (a 96% accurate approximation from stored paths works for all history), an `asks_question` flag, an error kind.
- [mine] New shipped `activities.toml` (not an evolved `work_types.toml`); `work_types.toml` and `turn_work` stay as they are, still maintained, so old panels and old user files keep working. The "Work types" dashboard becomes hidden.
- [mine] Session-start overhead: an estimate only (listing chars / 4), labeled estimate everywhere.
- [mine] `Agent` launches go to 2.3 and MCP calls default to 1.4 (users add per-server rules above it): defaults confirmed by the user (decision 4).
**User decisions on the open questions (applied below):**
1. Input tokens are context growth only; re-cached context counts as Cached (the plan default).
2. Edits to documentation files that are not plans or specs (README, guides, other `.md`, `.mdx`, `.rst`, `.txt`) go to 5.4 Progress & Summary Reporting. This CHANGES the earlier default of 2.2. Plan, spec, ADR, design, roadmap, RFC, and todo-style files stay 2.2. Both path lists live in `activities.toml` (rules 3 and 6) and are tested on both sides of the boundary.
3. A text-only step in the middle of a turn is 2.1 Architecture & Trade-off Analysis; the last step of a turn (of its chain) is 5.4.
4. Defaults for the rest: `Agent` launches 2.3; 4.4 reaches only the step right after an error; all MCP calls 1.4.

#### Taxonomy
| Id | Activity | Definition | Basis |
|---|---|---|---|
| 1 | Discovery & Context | Gathering requirements, mapping the repository, ingesting reference material. | group |
| 1.1 | Prompt & Instruction Ingestion | reading the initial user prompt, rules files (e.g. CLAUDE.md), system instructions. | proxy (Input of first steps), rule (Read of rules files) |
| 1.2 | Codebase Searching | file trees, grep, find, symbol/AST searches and reading their results. | rule |
| 1.3 | Source File Reading | reading existing application files, configs, schemas to understand current behavior. | rule |
| 1.4 | External & Doc Lookup | fetching and reading API documentation, web search results, external specs. | rule |
| 1.5 | Requirement Clarification | asking the user questions to resolve ambiguities before planning or coding. | rule |
| 2 | Planning & Design | Architecting the solution, breaking down tasks, documenting the approach. | group |
| 2.1 | Architecture & Trade-off Analysis | evaluating libraries, data models, system design options. | proxy |
| 2.2 | Plan & Spec Writing | drafting or updating implementation plans (plan.md), ADRs, task checklists. | rule |
| 2.3 | Task Decomposition | breaking a broad feature or bug fix into ordered sub-tasks. | rule |
| 3 | Coding & Implementation | Writing production code, refactoring, managing dependencies. | group |
| 3.1 | New Code Creation | brand-new source files, modules, classes, boilerplate. | rule |
| 3.2 | Code Editing & Refactoring | targeted diffs, modifying existing functions, restructuring files. | rule |
| 3.3 | Config & Schema Authoring | environment configs, Dockerfiles, migrations, build scripts. | rule |
| 3.4 | Dependency Management | installing, updating, resolving packages (npm install, uv add, cargo add). | rule |
| 4 | Testing & Verification | Validating correctness, running quality checks, diagnosing failures. | group |
| 4.1 | Test Strategy & Case Design | identifying edge cases, mocks, coverage scenarios before writing tests. | proxy |
| 4.2 | Test Writing | unit, integration, end-to-end tests and fixtures. | rule |
| 4.3 | Test & Build Execution | running test suites, compilers, linters, type-checkers and reading output. | rule |
| 4.4 | Root-Cause Debugging | analyzing stack traces, error logs, diffs to isolate and fix failures. | proxy |
| 5 | Operations & Meta | Version control, environment maintenance, tool overhead, user reporting. | group |
| 5.1 | Tool & Skill Discovery | loading MCP server schemas, CLI tool definitions, agent skill manifests. | rule, estimate (session start) |
| 5.2 | Version Control (Git) | status/diffs, staging, commit messages, branches. | rule |
| 5.3 | Environment & Shell Ops | general shell commands, file moves/deletes, local server checks. | rule |
| 5.4 | Progress & Summary Reporting | status updates during long loops and final walkthroughs. | proxy (text-only steps), rule (report tools, docs edits) |
| unclassified | Unclassified | a step with tool calls that no rule matches. | none |

Token labels on every activity: **Input** (fresh prompt, file, or tool output tokens ingested during the activity), **Output** (new tokens generated for tool calls, code, plans, or replies), **Reasoning** (internal thinking tokens), **Cached** (reused prompt/context tokens read from or written to provider memory).

##### Rule table (shipped `activities.toml`, first match wins, order = priority for parallel calls)
"Edit tools" = Edit, Write, NotebookEdit. `bash` globs match `bash_cmd` (or `bash_head` for old rows). Globs as in `work_types.toml`: case-insensitive, a glob without `/` matches the file or tool name only.
| # | Activity | Condition on one call |
|---|---|---|
| 1 | 1.5 | tools AskUserQuestion |
| 2 | 2.2 | tools ExitPlanMode, EnterPlanMode |
| 3 | 2.2 | Edit tools, plan-like paths (decision 2): `*plan*.md`, `*spec*.md`, `*adr*.md`, `*/adr/*`, `*/decisions/*`, `*design*.md`, `*roadmap*.md`, `*todo*.md`, `*todo*.txt`, `*rfc*.md` |
| 4 | 4.2 | Edit tools, paths `*/tests/*`, `*/test/*`, `*/__tests__/*`, `test_*`, `*_test.*`, `*.test.*`, `*.spec.*`, `conftest.py`, `fixtures*` |
| 5 | 3.3 | Edit tools, paths `dockerfile*`, `*compose*.y*ml`, `*.toml`, `*.yaml`, `*.yml`, `*.json`, `*.ini`, `*.cfg`, `*.conf`, `.env*`, `makefile`, `*.mk`, `*/migrations/*`, `*.sql`, `*.tf`, `*.plist`, `.gitignore` |
| 6 | 5.4 | Edit tools, other documentation paths (decision 2): `*.md`, `*.mdx`, `*.rst`, `*.txt` |
| 7 | 3.1 | tools Write, write create |
| 8 | 3.2 | Edit tools |
| 9 | 3.4 | bash `npm install`, `npm i`, `npm ci`, `npm add`, `npm remove`, `npm uninstall`, `npm update`, same for yarn and pnpm, `uv add`, `uv remove`, `uv sync`, `uv lock`, `uv pip`, `pip* install`, `pip* uninstall`, `poetry add`, `poetry remove`, `poetry install`, `poetry update`, `poetry lock`, `cargo add`, `cargo remove`, `cargo update`, `go get`, `go mod`, `brew install`, `brew upgrade`, `brew uninstall`, `python* -m pip` |
| 10 | 4.3 | bash `pytest`, `npm test`, `npm run`, yarn and pnpm `test` and `run`, `npx tsc`, `npx jest`, `npx vitest`, `npx eslint`, `npx prettier`, `npx playwright`, `npx mocha`, `node --test`, `cargo build`, `cargo test`, `cargo check`, `cargo clippy`, `go build`, `go test`, `go vet`, `make`, `make *`, `tsc`, `mypy`, `ruff`, `eslint`, `jest`, `vitest`, `swift build`, `swift test`, `xcodebuild`, `python* -m pytest`, `python* -m unittest`, `python* -m mypy`, `python* -m ruff` |
| 11 | 5.2 | bash `git`, `git *`, `gh`, `gh *` |
| 12 | 1.2 | tools Grep, Glob, LS, LSP |
| 13 | 1.2 | bash `grep`, `rg`, `find`, `fd`, `ls`, `tree`, `ag`, `ack`, `wc` |
| 14 | 1.1 | tools Read, paths `CLAUDE.md`, `AGENTS.md`, `SKILL.md` |
| 15 | 1.3 | tools Read, NotebookRead |
| 16 | 1.3 | bash `cat`, `head`, `tail`, `less`, `sed`, `awk`, `jq`, `diff` |
| 17 | 1.4 | tools WebFetch, WebSearch, ReadMcpResourceTool, `mcp__*` |
| 18 | 5.1 | tools Skill, ToolSearch, ListMcpResourcesTool, ListAgents |
| 19 | 2.3 | tools TodoWrite, TaskCreate, TaskUpdate, TaskList, TaskGet, Agent, Task, Workflow |
| 20 | 5.4 | tools SendMessage, SubagentHandback, ReportFindings, StructuredOutput |
| 21 | 5.3 | tools Bash, Monitor, TaskStop, TaskOutput, BashOutput, KillShell, `Cron*` |

Write create or update [mine]: a Write call is `update` when the same `file_path` appears in an earlier call of the same session (Read without error, Edit, Write, NotebookEdit), else `create`. Measured agreement with the log's own flag: 1,111 of 1,159 (95.9%).

##### Proxies (fixed in code, applied after the rules, in this order)
- **4.4** (only the one step right after an error, decision 4) A step whose previous step in the same agent chain and turn had a failed Bash call (`is_error = 1`) whose own rule activity is not 1.2 or 1.3 (searches and reads exit non-zero on "no match"), when this step's rule activity is 1.2, 1.3, 3.1, 3.2, 4.3, or 5.3, or it is text-only and not the chain's last step in the turn. One step only.
- **4.1** A step whose rule activity is 1.3 with every Read path matching a `paths` glob of a rule whose activity is 4.2, when a later step of the same chain and turn has activity 4.2.
- **2.1 and 5.4** A text-only step (no tool calls), decision 3: 5.4 when it is the last step of its chain in the turn (the reply or final report), else 2.1 (reasoning in the middle of a turn). A discussion turn of one text-only reply is therefore 5.4.
- **1.1** Not a step activity by itself: it receives the Input of first steps and in-turn agent time that no step owns (see below).
- **unclassified** A step with tool calls that no rule matched (basis `none`).
Not attempted: 2.1 for the last step of a turn, 4.1 without a test read, 1.5 from reply text, debugging episodes longer than one step, test failures hidden by pipes (`pytest | tail` exits 0), mapping `Agent` by subagent type.

#### Token labels and attribution
Per step `k`, from its `messages` row: `in`, `out`, `cr` (cache read), `cw` (cache write), `think` (NULL when not captured). Chain = (session, agent_id or main). `P_k = in + cr + cw` (the whole prompt); `fresh_k = in + cw`.
- Reasoning = `min(think, out)`; NULL when `think` is NULL.
- Output = `out - COALESCE(Reasoning, 0)`.
- Input = `fresh_k` when the step starts its chain (no earlier step in the chain); otherwise `min(fresh_k, max(0, P_k - P_{k-1}))`, the context growth since the chain's previous step.
- Cached = `cr + fresh_k - Input`: replayed context, both read from cache and re-written after an expiry or a model switch.
- Input + Output + Reasoning + Cached = `in + out + cr + cw` for every step, exactly.

Attribution:
- Output, Reasoning, Cached, and time go to the step's own activity (the step that sent the request pays the replay).
- Input goes to `input_activity`: `1.1` (basis proxy) when the step starts its chain or is the first step of its chain in a new turn; otherwise the previous step's activity in the same chain (basis copied from it). Parallel results all belong to the one previous step, so there is nothing to split. Error results are results like any other.
- Session start: on the session's first main-chain step, `est_tools = min(Input, listing_chars // 4)` goes to 5.1 (basis estimate) and the rest of the Input to 1.1. `listing_chars` = sum of `context_items.chars` of kind `listing` with `ts` at or before the step.
- Edge cases: subagents are their own chains, so interleaved parallel subagents never cross-attribute; the parent step after an `Agent` call gets the report as Input attributed to the `Agent` step (2.3). Compaction shrinks the context, growth is negative, Input is 0 and the step's cache write counts as Cached (25 compactions in the corpus). Interrupted turns: the next step is a new turn, so the growth goes to 1.1. Steps before a session's first prompt form one pseudo-turn. Steps order by `(ts, message_id)` within a chain.
- What cannot be known: the system prompt and built-in tool schemas are not in transcripts and mostly arrive from a cross-session cache (Cached of the first step); whether a listing was served from cache or written; how much of a growth is the prompt vs. reminders. Hence "estimate".

Time: the gaps that make up today's `agent_s` (gap <= idle, after the first prompt, not ending at a prompt). Each gap belongs to the latest step (any chain) of the same turn whose `ts` is at or before the gap's end; a gap with no such step goes to 1.1 (basis proxy). Sum over activities = `agent_s`.

##### Worked example (fixture session `sessW`, idle 300; also the test data)
Lines (seconds after T0): 0 skill_listing attachment with exactly 4,000 JSON chars; 10 human prompt; 12 attachment; 20 step A `Read src/a.py`; 30 result; 40 step B `Bash "cd /work/w && pytest -q"`; 100 result, is_error; 110 step C `Edit src/a.py`; 115 result; 125 step D text-only; 800 human prompt; 810 step E text-only.
| Step | in | cr | cw | out | think | Activity | Input | to | Output | Reasoning | Cached | Time |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 3 | 10,000 | 5,000 | 200 | 80 | 1.3 rule | 5,003 | 1.1: 4,003, 5.1: 1,000 | 120 | 80 | 10,000 | 18 |
| B | 2 | 15,003 | 900 | 60 | 0 | 4.3 rule | 902 | 1.3 | 60 | 0 | 15,003 | 70 |
| C | 2 | 15,905 | 2,500 | 300 | 120 | 4.4 proxy | 2,502 | 4.3 | 180 | 120 | 15,905 | 15 |
| D | 1 | 18,407 | 400 | 90 | 30 | 5.4 proxy | 401 | 4.4 | 60 | 30 | 18,407 | 10 |
| E | 2 | 0 | 19,000 | 40 | 0 | 5.4 proxy | 194 | 1.1 | 40 | 0 | 18,808 | 10 |
D and E are the last text-only step of their turns, so both are 5.4 (decision 3; with the earlier default E would have been 2.1). E follows a 675 s pause: the cache expired, growth is 19,002 - 18,808 = 194, so 18,808 re-written tokens are Cached. Time: gap 10 to 12 (2 s) has no step and goes to 1.1.
Per activity: 1.1 Input 4,197, time 2. 5.1 Input 1,000 (estimate). 1.3 Input 902, Output 120, Reasoning 80, Cached 10,000, time 18. 4.3 Input 2,502, Output 60, Cached 15,003, time 70. 4.4 Input 401, Output 180, Reasoning 120, Cached 15,905, time 15. 5.4 Output 100, Reasoning 30, Cached 37,215, time 20.
Per group: 1: time 20, Input 5,099, Output 120, Reasoning 80, Cached 10,000. 4: time 85, Input 2,903, Output 240, Reasoning 120, Cached 30,908. 5: time 20, Input 1,000, Output 100, Reasoning 30, Cached 37,215.
Checks: Input 9,002 + Cached 78,123 = 87,125 = in 10 + cr 59,315 + cw 27,800. Output 460 + Reasoning 230 = out 690. Time 125 = `agent_s`. At idle 30 the 60 s gap drops: 4.3 time 10, total 65. Basis: rule 2 steps (88 s), proxy 3 steps (37 s incl. the 2 s gap). The 2.1 proxy is covered by a separate unit test (a text-only step before a tool step).

#### Data model changes (schema_v3, `user_version` 3)
- `messages.thinking_tokens INTEGER`: `usage.output_tokens_details.thinking_tokens`; NULL when absent or imported before v3. Dedupe on conflict: `COALESCE(MAX(thinking_tokens, excluded.thinking_tokens), thinking_tokens, excluded.thinking_tokens)` (SQLite's two-argument MAX returns NULL if either side is NULL).
- `tool_calls.bash_cmd TEXT`: split the command on `&&`, `||`, `;`, `|`, newline; skip segments whose first word is `cd`, `pushd`, `popd`, `export`, `source`, `.`, `set`, `unset`, `true`; in the first remaining segment take the word the way `bash_head` does (skip `NAME=value`, `sudo`, `env`; basename), then append the next word only if it is in `ingest.SUBCOMMANDS[head]` (for git, skip `-C x`, `-c x`, and lone flags first; for python and python3, `-m <module>` with module in pytest, unittest, pip, venv, mypy, ruff gives three words). If every segment is skipped, `bash_cmd = bash_head`. `SUBCOMMANDS` (shipped in code): git (status diff add commit log show branch checkout switch push pull fetch merge rebase stash reset restore rm mv tag worktree remote clone init blame cherry-pick revert), gh (pr issue run api repo release auth), npm yarn pnpm (install i ci add remove uninstall update test run exec), npx (tsc jest vitest eslint prettier playwright mocha), uv (add remove sync lock pip run venv tool init), pip pip3 (install uninstall), poetry (add remove install update lock run), cargo (add remove update build test check clippy fmt run install), go (get mod build test vet run install fmt), make (test build lint check all clean install), brew (install upgrade uninstall), docker (build run compose ps exec logs), swift (build test run), node (--test).
- `context_items` rows of kind `listing` (no schema change): one per `skill_listing`, `deferred_tools_delta`, `mcp_instructions_delta`, `agent_listing_delta` attachment; `name` = attachment type, `sha1` and `chars` of `json.dumps(attachment, sort_keys=True)`. The unique index dedupes forked copies.
- `step_work(message_id PK, session_id, agent_id, ts, turn_start, activity, basis, coarse, input_activity, input_basis, label_input, label_output, label_reasoning, label_cached, est_tools, rules_hash, wm)`. `basis` in rule, proxy, none; `input_basis` in rule, proxy, none; `coarse` = 1 when a Bash call has `bash_cmd IS NULL AND bash_head IS NOT NULL` (imported before v3). Index `step_work_turn ON step_work(session_id, turn_start, ts)`.
- `work_activities(id PK, name, grp, grp_name)`: rewritten from the rules file in every classify transaction, plus the `unclassified` row (grp `unclassified`).
- View `step_tokens(session_id, ts, activity, basis, label_input, label_output, label_reasoning, label_cached)`: per step one row with its own labels and `label_input = 0`, one row `(input_activity, input_basis, label_input - est_tools)`, and one row `('5.1', 'estimate', est_tools)` when `est_tools > 0`.
- Migration [mine]: `ingest.connect` keeps the v0/v1 to v2 step, then for `v < 3`: `BEGIN IMMEDIATE`, re-read `user_version`, and if still below 3 add each missing column (checked with `PRAGMA table_info`, since `ADD COLUMN` has no `IF NOT EXISTS`), run each statement of `schema_v3.sql` (all `IF NOT EXISTS`, split on `;` at line end, never `executescript`, which commits first), set `user_version = 3`, `COMMIT`; roll back on any error. Columns are appended last, so positional INSERTs in `ingest.py` gain the new value at the end.

#### Backfill and retention
- New facts exist only for lines read after the upgrade. `tracker import --full` re-reads every surviving transcript (about the last 30 days) and fills `thinking_tokens`, `bash_cmd`, and listing rows for them. Transcripts already pruned keep NULLs forever.
- Older steps still classify: Bash rules fall back to `bash_head` (mostly `cd`, so most old Bash steps land in 5.3), `coarse = 1`, Reasoning is NULL (Output holds all output), and the session-start estimate is 0 (all first-step Input to 1.1). The coverage panel shows these counts.
- `tracker import` prints one line when surviving transcripts would gain from it: "N transcripts were read before reasoning tokens and Bash subcommands were captured; run `tracker import --full` once" (count of distinct `files.path` with `missing = 0` that have a coarse Bash call).
- `step_work` is derived: recomputed per session when its watermark (MAX `files.imported_at`) or the rules hash (rules plus `steps.VERSION`) changes, like `turn_work`.

#### Classifier algorithm (`src/steps.py`, new)
Per session, in one transaction per `classify` call:
1. Prompts: sorted `activity.ts` of kind `prompt`. Steps: `messages` rows ordered `(ts, message_id)`; chain = `agent_id` or main; `turn_start` = latest prompt ts at or before the step (NULL before the first prompt).
2. Calls per step from `tool_calls` (name, file_path, bash_cmd, bash_head, skill, is_error), plus the derived `write` value for Write calls.
3. Rule activity per call (first matching rule); step activity = the activity of the lowest rule index matched by any call; no match with calls gives `unclassified`.
4. Proxies in the order 4.4, 4.1, then 2.1 / 5.4 for steps still without an activity.
5. Labels and `input_activity` per chain in order; `est_tools` on the first main-chain step.
6. `DELETE FROM step_work WHERE session_id = ?`, insert the rows; rewrite `work_activities`.
API like `classify.py`: `load_rules(path=None)`, `rules_hash(cfg)`, `stale_sessions(conn, rhash)` (sessions with messages and no rows, another hash, or another watermark), `classify(conn, cfg, sessions=None)` returning the step count. Reuse `classify.hit` and `classify.RulesError`. `tracker.py` runs it after `classify.classify` in `import`, `report`, `serve`, `query`, and `classify` (which prints "classified N turns, M steps"), in its own try block so a bad file of one kind does not block the other; the message starts "activities:" and says the import was saved.

#### Rules file format and override
`src/activities.toml`; a user file (env `TRACKER_ACTIVITIES`, default `~/.claude/tracker/activities.toml`) replaces it entirely, like `work_types.toml`.
```toml
[groups]
"1" = "Discovery & Context"
[activities]
"1.1" = "Prompt & Instruction Ingestion"
[[rules]]
activity = "1.5"
tools = ["AskUserQuestion"]
```
- Rule keys: `activity` (required, an id in `[activities]`), `tools`, `paths`, `bash`, `skills` (non-empty lists of text globs), `write` (subset of create, update). All listed keys must match the same call. At least one condition.
- Activity ids match `[0-9]+\.[0-9]+`; the part before the dot must be in `[groups]`. The file must define 1.1, 2.1, 4.1, 4.4, 5.1, and 5.4 (used by proxies).
- Errors name the rule, for example `activity rule 7 (3.1): unknown key "extension" (allowed: ...)`. A bad file stops classification with that message after the import is saved, and existing `step_work` rows stay.
- The old `~/.claude/tracker/work_types.toml` is untouched and still drives the legacy `turn_work`; no warning, no migration.

#### Panels and SCHEMA.md changes
`queries.STEPS` and a `{steps}` placeholder in `serve.expand` (CTE `fm`: filtered sessions that used `:model`; CTE `st(session_id, activity, basis, agent_s)`: one row per counted gap):
```sql
fm AS (SELECT session_id FROM f WHERE (:model IS NULL OR EXISTS (SELECT 1 FROM messages x WHERE x.session_id = f.session_id AND x.model = :model))),
sg AS (SELECT session_id, ts, kind, ts - LAG(ts) OVER w AS gap, MAX(CASE WHEN kind = 'prompt' THEN ts END) OVER w AS turn_start
  FROM activity WHERE session_id IN (SELECT session_id FROM fm)
  WINDOW w AS (PARTITION BY session_id ORDER BY ts, rowid ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)),
so AS (SELECT session_id, gap, (SELECT sw.message_id FROM step_work sw WHERE sw.session_id = sg.session_id AND sw.turn_start = sg.turn_start
    AND sw.ts <= sg.ts ORDER BY sw.ts DESC, sw.message_id DESC LIMIT 1) AS owner
  FROM sg WHERE turn_start IS NOT NULL AND kind != 'prompt' AND gap <= :idle),
st AS (SELECT so.session_id, COALESCE(w.activity, '1.1') AS activity, COALESCE(w.basis, 'proxy') AS basis, so.gap AS agent_s
  FROM so LEFT JOIN step_work w ON w.message_id = so.owner)
```
New dashboard "Activities" (`page = "Work"`), all panels on `{steps}` (so they use project, period, and model), ordered by id, never by size:
- `Share by group` (share, half): grp_name, agent_s, tokens (all four labels), steps; `pct = ["agent_s", "tokens"]`.
- `Agent time per day by group` (stacked, half, long form): day_local (session start day), series = grp_name, value = agent_s.
- `Time and tokens by activity` (share, full): grp_name, activity (`id name`), steps, agent_s, label_input, label_output, label_reasoning, label_cached; `pct = ["agent_s"]`; help "Input is new context since the step before; Cached is replayed context; Reasoning is part of output."
- `Reasoning by group` (table, half): grp_name, label_reasoning, label_output, reasoning_share (reasoning / (reasoning + output)), steps_reasoning_unknown.
- `How steps were labeled` (table, half): basis (rule, proxy, estimate, none), steps, coarse_steps, agent_s, tokens. Help "Proxy and estimate rows are inferred, not observed."
- `Session start overhead (estimate)` (table, half): sessions, sessions_with_listing_sizes, first_step_input, est_rules_and_prompt (1.1), est_tool_and_skill_listings (5.1). Help "Estimate: listing characters / 4."
"Work types" dashboard: `hidden = true`; its panel ids and columns are unchanged.
SCHEMA.md (stays under 80 lines; still five examples): add `thinking_tokens` (part of output_tokens), `bash_cmd`, `step_work`, `work_activities`, `step_tokens`, the token-label rules in two lines, the `{steps}` placeholder, and fan-out warnings ("`step_tokens` has up to three rows per step: sum it alone, never join `tool_calls` before summing; `label_*` columns are not the raw `input_tokens` / `output_tokens`"); mark `turn_work` as legacy. Replace the "Work types" example with "Tokens by activity group" over `step_tokens` joined to `work_activities`. README "What is stored": add thinking token counts, the allowlisted Bash subcommand, and listing sizes.

#### UI plan follow-ups (this branch has no UI phase; apply these to the UI phase text when the UI branch is merged)
1. Order: Phase 5b (CL) runs after UI-1.7 and its commit, before UI-2.
2. Overview: the `Work types` share becomes `Work by group` (grp_name, agent_s, tokens). Active time is dropped from it: it includes the user's own time, which no step owns. UI-2.1 check: group agent sums equal `Totals.agent_s`, group token sums equal `Totals.tokens`.
3. Work page: dashboards "Activities" and "Subagents". CL-3 ships the Activities panels with their final kinds and widths. UI-2.3 shrinks to `page = "Work"` on Subagents, the reorder, and the checkpoint; the `active_s` column and the two new Work types panels are dropped.
4. Labels: the label rule maps `label_input`, `label_output`, `label_reasoning`, `label_cached` to Input, Output, Reasoning, Cached, with `TERMS` definitions (the user's wording plus "Input is new context since the step before"). Overview's details line shows "output (incl. reasoning)" so the two Outputs are not confused. Add `TERMS` entries for proxy and estimate.
5. Compare: the `Work types` panel becomes `Work groups` (grp_name, agent_s, tokens, with `:setup`). UI-4.1 check unchanged otherwise.
6. Sessions list: the "work types" column becomes "groups" (distinct group names with agent time, in id order). Drawer `Turns`: "work type" becomes "main group" (the group with the most agent time in the turn, ties to the lower id, blank at 0). New drawer panel `Activities` (share: activity, agent_s, tokens) on `:session` and `:idle`. UI-3.4 checks: its agent sum equals the session's agent_s.
7. Non-goal "New data: no change to DB tables" stays true for Phase 6; the new data comes from Phase 5b.

#### Verified facts and risks (real logs, structure only: 389 sessions, 42,595 steps)
- (a) Write: `toolUseResult.type` is `create` (1,051) or `update` (108) on 1,159 dict results of 1,275 Write calls (116 results have no dict, mostly errors). The path approximation agrees 95.9%, so no new column.
- (b) Bash: 21,921 calls. 97% contain `&&`, `;`, `|`, or a newline, and the first word is `cd` in 52%, so today's `bash_head` mostly says `cd`. After skipping `cd`-like segments, the commonest effective heads are python3, sed, grep, cat, ls (reading and searching happen through Bash). Allowlisted verbs: git status 268, npm run 236, git add 199, npx vitest 179, git diff 132, git fetch 127, node --test 84, npm ci 27, npm install 1; uv, cargo, pip installs 0.
- (c) Builtin tools: Bash 21,921, Read 14,773, Write 1,275, Agent 968, SubagentHandback 939, Edit 893, ToolSearch 501, SendMessage 452, Monitor 373, WebFetch 291, Skill 136, AskUserQuestion 93, ReadMcpResourceTool 93, TaskStop 64, lowercase bash 52, ListMcpResourcesTool 30, ListAgents 28. MCP: 4,565 calls over 101 tool names. Never seen here: Grep, Glob, LS, TodoWrite, TaskCreate, ExitPlanMode, EnterPlanMode, WebSearch, NotebookEdit (rules ship for them anyway). Plan mode, todos, and web search are therefore unobserved in this corpus.
- (d) `thinking_tokens` is on 83,325 of 83,378 assistant lines (all sessions). Per step it is never above and never equal to `output_tokens`; it is 0 on 37% of steps; it sums to 37.1% of output. So Reasoning is a subset of output. 38 steps have a thinking block with 0 thinking tokens.
- (e) Steps: 55% are subagent steps. Tool calls per step: none 10.6%, one 78.6%, two 7.7%, three or more 3.2%; parallel steps are 52% one tool name. Results 47,591, errors 2.7%. First main step of a turn: 41% text-only, else mostly Bash. Last main step of a turn: 98.7% text-only. Compactions: 25. Text-only main steps ending in "?": 21% (882 of 4,242), mostly offers like "want me to proceed", so `asks_question` is not worth storing.
- (f) Gap to the next step in the same chain and turn: p50 10.4 s, p90 47.7 s, p99 363 s; 1.3% over 300 s (0.6% on the merged session timeline), dropped from agent time as today.
- (g) Bash `is_error` is set on non-zero exit (524 of 712 Bash errors start "Exit code"; 74 tool validation errors, 18 user declined, 96 other). 44% of failed Bash calls are searches or reads, and only 2 were recognisable runners, because runs are piped (`| tail`). The 4.4 trigger excludes searches and reads; 1.8% of steps follow a failed Bash. Precision cannot be measured without labels; the user eyeballs it (CL-3.5).
- Tokens: input 94.7K, output 36.9M, cache read 6.51B, cache write 328M. Fresh `input_tokens` is 0.03% of input plus cache write. Only 37% of `input + cache_write` is context growth; the rest re-stores context after cache expiry (steps after a pause over 300 s hold 32.5% of it). This is why Input uses growth, not raw cache writes.
- Session start: 94% of first steps read from cache (system prompt and tools from other sessions); median first prompt 22.7K tokens; median listing plus instruction attachments about 2.3K tokens. The overhead estimate covers only the listings.
- Risks: docs edits (861) outnumber code edits (691), so the docs mapping (decision 2) moves a lot; MCP calls go to 1.4 though some servers are browsers or ticket tools; a cache hit across chains makes growth exceed fresh input (3.5% of steps, clamped); the `{steps}` correlated subquery speed is unmeasured (CL-3.4 measures it); old steps stay coarse forever.

#### Plan and tracker
Run commands from the repo root. "Tests pass" = `test_ingest`, `test_report`, `test_classify`, `test_query`, `test_steps` (new), and `test_ui` once the UI phase is merged. `test_serve.py` and `sanity_dashboard.py` need local sockets and run on the user's machine. Before every commit, check the staged files (no DB, logs, or real data).

##### CL-1: capture (schema v3, ingest)
Skipped on purpose: a Write flag column, error kinds, prompt lengths, python test-script detection, npm script names.
- [x] CL-1.1 `schema_v3.sql` and the v3 step in `ingest.connect` (see Data model). Check, in `test_classify.py` (updated from 2 to 3): a v1 and a v2 database upgrade in place with rows kept and the new columns NULL; a v2 database that already has `messages.thinking_tokens` (half-done) upgrades; 8 threads over 8 rounds on fresh, v1, and v2 databases all end at version 3 with `step_work`, `turn_work`, and `messages` present.
- [x] CL-1.2 `ingest.py`: `thinking_tokens` (28th value, the COALESCE-MAX conflict rule), `bash_cmd` with `SUBCOMMANDS`, listing rows. `fixtures.usage()` gains `think=None` (adds `output_tokens_details` when set). Check, in `test_ingest.py`: a streamed response whose lines carry 0 and 40 thinking tokens stores 40, one with the field on no line stores NULL; a `bash_cmd` case table: `cd /x && git status` gives `git status`, `git -C /x diff` gives `git diff`, `git frobnicate` gives `git`, `npm run build` gives `npm run`, `FOO=1 pytest -q` gives `pytest`, `python3 -m pytest -q` gives `python3 -m pytest`, `cd a; ./run.sh x` gives `run.sh`, `cd a` gives `cd`, `ls | grep x` gives `ls`, `git commit -m "FIXTURE-SECRET-TEXT"` gives `git commit`; listing rows have chars and no content; `FIXTURE-SECRET-TEXT` is absent from `iterdump()`; existing cases pass.
- [x] CL-1.3 The `--full` hint in `tracker.py import`. Check: in `test_steps.py`, after an import whose `bash_cmd` values were set back to NULL the hint prints with the file count; after `import --full` it does not.
- [x] CL-1.4 Phase review and commit (code, tests, this tracker).

##### CL-2: classifier
Skipped on purpose: proportional splits, subagent-type mapping, debugging episodes, text checks.
- [x] CL-2.1 `activities.toml` (taxonomy names exactly as above, the rule table in order, header comments like `work_types.toml`) and `steps.load_rules`. Check, in `test_steps.py`: the shipped file loads; a user file replaces it; errors name the rule for an unknown key, an unknown activity id, no conditions, `write = ["new"]`, a missing proxy id (2.1), a group not in `[groups]`, and an unparsable file.
- [x] CL-2.2 Call and step matching, priority, Write approximation. Check, in `test_steps.py`, a table of synthetic calls to expected activities covering every rule row at least once, plus: Read plus Edit in one step gives 3.2; Read plus AskUserQuestion gives 1.5; Write to a path read earlier gives 3.2, to a new path 3.1; Bash with `bash_cmd` NULL and `bash_head` `git` gives 5.2 with `coarse = 1`, with `bash_head` `cd` gives 5.3; an unknown tool gives `unclassified` with basis none; `Read CLAUDE.md` gives 1.1.
- [x] CL-2.3 Proxies, labels, attribution, estimate (pure functions over step lists). Check, in `test_steps.py`: the worked example's per-step table, exactly; a subagent chain's first step sends Input to 1.1 and two interleaved subagent chains do not cross-attribute; a shrinking prompt gives Input 0; `think` NULL gives Reasoning NULL and Output = output; a failed `grep` does not trigger 4.4; a test Read followed by a test Edit in the same turn gives 4.1; a text-only step before a tool step gives 2.1, the last text-only step of any turn gives 5.4 (decision 3); the docs boundary of decision 2 (plan-like files 2.2, other docs 5.4) on both sides.
- [x] CL-2.4 DB writes, `stale_sessions`, `work_activities`, wiring in `tracker.py` and `cli_query` import path. Check, in `test_steps.py` via subprocess: import fills `step_work` for every message; `classify` re-runs with identical rows and prints "classified N turns, M steps"; a changed user rules file reclassifies old steps; a bad file exits 1 naming the rule, says the import was saved, and leaves rows alone; a crash between ingest and classify catches up on the next import; `test_classify.py` passes unchanged except the version numbers.
- [x] CL-2.5 Phase review and commit.

##### CL-3: panels, docs, real data
Skipped on purpose: new chart kinds, a per-step table, caching, tuning the `{steps}` SQL unasked.
- [x] CL-3.1 `queries.STEPS` and `{steps}` in `serve.expand`. Check, in `test_steps.py` on the `sessW` fixture DB: `st` sums per activity equal the worked example at idle 300 and at idle 30; the total equals `{sessions}` `agent_s` for every fixture session.
- [x] CL-3.2 The Activities dashboard and `hidden = true` on Work types; update the dashboard name list and counts in `test_serve.py` (9 to 10, 10 to 11). Check, in `test_ui.py` and `test_steps.py`: no config errors; every panel uses every variable its dashboard shows except idle; on the fixture DB at defaults and at `model=demo-model-a`, activity token sums equal `Overview/Totals` input plus output plus cache read plus cache write, activity and group agent sums equal `Totals.agent_s`, the stacked per-day sums equal the share totals; the worked example's group rows and overhead row match by hand; `Work types/Time and tokens per work type` returns the same rows as before; `tracker query --list` lists old and new ids.
- [x] CL-3.3 SCHEMA.md, README "What is stored", the `dashboards.toml` header comment for `{steps}`. Check: `test_query.py` passes (five examples run, under 80 lines); no em dashes or en dashes under `tracker/`; a grep of `tracker/` for the macOS home prefix finds nothing.
- [x] CL-3.4 `tests/sanity_steps.py`: imports real transcripts into a temp DB (with `--full` semantics) and prints only: steps, share by basis (steps, agent time, tokens), coarse share, reasoning-known share, unclassified share, steps and shares per activity id, classify seconds, seconds per Activities panel. Pass: label sums equal message totals exactly; `st` total equals summed `agent_s` at idle 300; no panel errors. Record the numbers here (no names). Report, do not fix, an unclassified share over 2% or a panel over 10 s.
  - Result (real logs, 42,661 steps, classify 2.2 s): basis (steps): rule 88.8%, proxy 11.2%, none 0.0% (5 unclassified); coarse 0.0%; reasoning known 99.9%. Label sums equal message totals exactly (Input + Cached = 6,844,877,712; Output + Reasoning = 37,060,685). Time at idle 300: 695,504 s (equals `agent_s` exactly; rule 70.1%, proxy 29.9%, none 0.0%). Tokens by basis: rule 86.4%, proxy 13.5%, estimate 0.0% (2,881,147 in 374 sessions), none 0.0%. PASS.
- [x] CL-3.5 Human checkpoint. Run `python3 tracker/src/tracker.py import --full`, then `serve` (Work page) or `tracker query --panel "Activities/Time and tokens by activity"`. Look at: the group shares look plausible for your recent work; the How steps were labeled table; the overhead estimate. Eyeball proxies: `tracker query --sql "SELECT session_id, datetime(ts, 'unixepoch', 'localtime') AS at, activity FROM step_work WHERE activity IN ('4.4', '2.1', '4.1') ORDER BY random() LIMIT 15"`, then open each session (`claude --resume <id>` or its transcript) at that time and note how many look right per proxy. Revisit decisions 2 to 4 if a mapping looks wrong. Then the phase review and a commit.

##### Choices made in CL-1 and CL-2
- Files: `src/schema_v3.sql`, `src/activities.toml`, `src/steps.py` (rules, matching, proxies, labels, DB writes, `step_time`), `tests/test_steps.py`, `tests/sanity_steps.py` (the real-data check, scheduled as CL-3.4 but built with CL-2 so its numbers could be recorded). `ingest.py` gained `bash_cmd`, `SUBCOMMANDS`, the v3 step in `connect`, `thinking_tokens`, and listing rows; `tracker.py` runs `steps` after `classify` in its own try block.
- `step_time` (Python, over `step_work` and `activity`) stands in for the CL-3.1 SQL until the `{steps}` placeholder exists; tests and the sanity script use it. It follows the same gap rule as `agent_s`.
- The v3 migration runs as its own transaction after the v1/v2 script. A starter that waited on the lock while another finished v3 can briefly set the version back to 2 (that script ends with `user_version = 2`) and then redoes v3 idempotently; the 8-thread tests on fresh, v1, and v2 databases end at 3.
- `test_classify.py` builds its v1 and v2 databases by importing with today's code and dropping the newer columns, tables, and views, because the old schema can no longer receive today's inserts.
- Known limits (not fixed): `*plan*.md` also matches names like `airplane.md`; `requirements.txt` is a `.txt` file, so its edits are 5.4 (not 3.3); `bash_cmd` splits on operators even inside quotes (harmless: only allowlisted words are stored).
- Real-data run (CL-2 sanity, 389 sessions, 42,635 steps, aggregates only; see CL-3.4 for the formal record): rule 88.8% of steps, proxy 11.2%, none 0.0% (5 unclassified); labels equal message totals exactly; step time equals `agent_s` exactly (694,289 s at idle 300); proxy time share 29.9% (mostly 5.4 text-only steps); reasoning known on 99.9% of steps; 0 coarse steps on a fresh import.

#### User decisions (the former open questions)
1. Cache writes: growth split, new content is Input, re-stored context is Cached.
2. Docs edits that are not plans or specs: 5.4 Progress & Summary Reporting; plan-like files stay 2.2 (path lists in rules 3 and 6).
3. Text-only steps: 2.1 mid-turn, 5.4 as the last step of a turn.
4. Defaults kept: `Agent` launches 2.3, 4.4 only the step right after an error, all MCP calls 1.4.

### Phase 6: UI upgrade

Status: UI-1 to UI-5 and the Explore 3D page are built and checked on branch `tracker-ui` (uncommitted, held for the user). Final review done (medium effort, one reviewer): 8 findings, 3 fixed (NULL tool names breaking Explore 3D, all-digit or zero-padded session and setup ids bound as numbers, and a test for each); not applicable or left as is: a start date SQLite cannot convert (SQLite handles year 0001, so it does not reproduce), `queries.params()` not supplying `:model`, Explore 3D ignoring `:setup` (the page does not offer it), a literal "Other" label colliding with the fold bucket, the duplicated step CTEs in Explore 3D, the page-name lambda, and repeated `options_sql` queries per request. Still open: `test_serve.py` has not run since UI-2 (no sockets in the build sandbox). Plan approved by the user; this section is the live tracker for it. Open questions are resolved at the end of this document.

#### Intent and why
The dashboard works, but it is plain: tabs, raw tables, one bar chart, and 11 equal stat tiles. To learn what their agents did, users have to read SQL-style column names (`agent_s`, `cache_write`). The goal is that, a few seconds after opening the dashboard, a user can answer: how much time and how many tokens did my agents use, on what kind of work, in which projects and with which models, using which skills and MCP tools. From there they can dig in, or compare two periods or two setups. The dashboard reports facts only and never judges.

#### Goals
- Overview answers three questions at a glance, without clicking: (1) totals and trend: agent time, active time, tokens, sessions, and prompts for the period, a per-day trend, and the difference to the previous period of the same length; (2) work breakdown: share of time and tokens by work type, project, and model; (3) skills and MCP: which skills, MCP servers, and tools were used, how often, and how many errors.
- Pages with plain-language names in a left sidebar, one shared filter bar, and linkable views (state kept in the URL hash).
- Agent time and active time shown side by side with equal weight wherever time appears, each with a one-line definition. Wall time is secondary.
- Readable numbers (35.1M, 3h 12m), with exact values on hover and in "Copy table".
- A Compare page: two periods or two setups side by side, with raw numbers and plain differences.
- A Sessions page with a detail drawer for each session.
- SQL on its own page, with example queries and the schema guide.
- Panels stay config-driven in `dashboards.toml`, and existing files keep working.

#### Non-goals
- Saving dashboards or edits from the UI, drag-and-drop layout, theming, or a light/dark toggle (the page follows the system setting).
- CSV or image export ("Copy table" gives exact tab-separated text).
- Chart types beyond lines, stacked bars, and share bars (no pies, heatmaps, scatter plots, or maps).
- Per-message or per-file views, subagent trees, or search across sessions.
- New data: no change to DB tables and no new imported fields.
- A JS test runner, a bundler, or a build step.

#### Anti-goals (must never happen; same as the Anti-goals above, plus the UI rules)
- No ranking, scoring, "better" or "worse" labels, "efficient", or recommendations. No good/bad colors (no red or green on numbers), no arrows that imply a direction is good, no thresholds, no targets.
- No dollar amounts and no cost estimates.
- No network access: no CDN, web fonts, remote images, or remote scripts. The server binds to 127.0.0.1 only.
- No non-stdlib Python dependency and no JS library.
- No writes to the DB from the dashboard path.
- No weakening of the security in `serve.py`: Host and Origin checks, CSP, nosniff, read-only connection, authorizer, 5,000-row cap, 30 s timeout, and body size limit all stay.

#### Constraints
- Python 3.11+ stdlib only. Vanilla JS in the single file `src/index.html`. Charts are inline SVG drawn by JS. No external assets and no build step.
- Ordering is neutral: by volume (descending, then by name), by name, or by time.
- Public repo rules: no personal paths, project names, or internal service names in any file. Fixtures are synthetic. Real-data checks print aggregates only. No em dashes or en dashes in any file.
- Backward compatible:
  - Every existing `Dashboard/Panel` id keeps working in `tracker query --panel` and `/api/panel`, with the same columns. Columns may be added or reordered, never removed or renamed.
  - Existing user `dashboards.toml` files load and render unchanged.
  - `/api/sql` and `tracker report` output do not change.
- Text that comes from data or config is set with `textContent` or SVG text nodes, never `innerHTML`. User TOML `help` strings and project names are untrusted.
- Tests are standalone scripts (`python3 -I tracker/tests/test_x.py`, printing ok or FAIL per case, exit 1 on failure). The implementing agents cannot open ports, so every automated check runs without sockets or a browser. The user's machine can run the server.

#### Decisions
**Made by the user:**
- A major UI upgrade with no particular design direction: usable, easy to read, numbers easy to make sense of.
- Overview answers totals and trend, work breakdown, and skills and MCP use at a glance. Recent sessions are not on Overview.
- A side-by-side Compare page for two date ranges or two setups, with raw numbers and plain differences, never good/bad colors or labels.
- Agent time and active time shown equally everywhere time appears, labeled in plain language with a one-line explanation. Wall time is secondary.
- SQL lives on its own page.
- Headline "Tokens" is all four kinds added up (input, output, cache read, cache write), with the split shown beneath.
- The default period is Last 30 days.
- Session detail opens as a right-side drawer over the Sessions list, not as its own page.

**Calls made by me ([mine], each can be overruled):**
- [mine] Left sidebar pages: Overview, Work, Projects, Models, Tools and skills, Setups, Sessions, Compare, then user dashboards, then SQL below a divider.
- [mine] One shared filter bar: period, project, model, plus the idle cutoff under "More". It stays as the user moves between pages and is kept in the URL hash.
- [mine] Charts are inline SVG drawn by vanilla JS, with no chart library.
- [mine] Panels stay in `dashboards.toml`. New kinds `trend`, `stacked`, and `share`, plus optional display fields. An optional `page` field maps dashboards to sidebar pages, so existing panel ids keep working.
- [mine] Numbers are compact, with exact values on hover. One formatting table (below) is both the spec and the test data.
- [mine] Color only separates categories (chart series), using a colorblind-safe palette. Light and dark follow the system.
- [mine] Periods are local calendar days ("Last 7 days" = today and the 6 days before), set through two new variables, `start` and `end`. `since` stays for the CLI and for old dashboards. The default period is Last 30 days (confirmed by the user).
- [mine] Per-day charts put each session on the local day it started, so the daily values add up to the totals.
- [mine] The "time by model" breakdown uses each session's main model (`session_setup.model`). Exact tokens per model stay in the table on the Models page.
- [mine] The drawer is linkable: `#/sessions?session=<id>` opens it on load, and the browser Back button closes it.
- [mine] Old panels that a new panel replaces get `hidden = true`: they are no longer drawn but can still be queried. These are `Overview/Output tokens per day` and `Sessions/Latest 100 sessions`.
- [mine] Work happens on a new branch `tracker-ui`, created from `tracker-phase-4`. Changes stay uncommitted until a phase review.

#### Information architecture
For each page: the questions it answers, its panels (kind and width), and the filters it uses. A filter that a page does not use is shown disabled, with the note "not used on this page". When a page has several dashboards, each dashboard name is a section heading.

Shell (all pages):
```
+-----------------+---------------------------------------------------------------+
| > Overview      | Period [Last 30 days v] Project [all v] Model [all v] [More v] |
|   Work          | Dec 1 to Dec 30 (30 days)                        Reset         |
|   Projects      +---------------------------------------------------------------+
|   Models        | Page title (h1)                                                |
|   Tools and     | panels in a grid: full, half, or third width                   |
|   skills        |                                                                |
|   Setups        |                                                                |
|   Sessions      |                                                                |
|   Compare       |                                                                |
|   (user pages)  |                                                                |
|   ----- SQL     |                                                                |
+-----------------+---------------------------------------------------------------+
```

##### Overview (dashboard "Overview")
Questions: how much agent time, active time, tokens, sessions, and prompts this period; how that compares to the previous period and how it moved day by day; where it went (work type, project, model); which skills, MCP servers, and tools were used, how often, and with how many errors. Filters: period, project, model, idle.
- `Totals` (stat, full, `big = 5`, `delta = true`): large tiles for agent time, active time, tokens, sessions, and prompts. Each tile also shows "Previous 30 days: X" and the difference "+Y (+Z%)". A details line below the tiles lists input, output, cache read, cache write, tool calls, MCP calls, skill uses, and wall time. There is a link "Compare with previous period".
- `Time per day` (trend, half): agent time and active time as two lines. `Tokens per day` (stacked, half): input, output, cache read, cache write. The legend toggles each series and shows its total for the period.
- `Work types`, `Projects`, `Models` (share, third each): agent time, active time, and tokens, each with its percent of the total.
- `Skills` (uses, sessions), `MCP servers` (calls, errors, sessions), `Tools` (calls, errors) (share, third each). Every Overview panel uses `:model`, meaning "sessions that used that model", as Totals does today.
```
| Agent time | Active time | Tokens | Sessions | Prompts |  each with the previous period
| input 1.2M, output 3.4M, cache read 30.1M, cache write 2M, ... wall time 61h  |
| Time per day (2 lines)           | Tokens per day (stacked bars)              |
| Work types      | Projects       | Models (main model)                        |
| Skills          | MCP servers    | Tools                                      |
```

##### Work (dashboards "Work types" and "Subagents")
Questions: what kind of work took the time and tokens, how it moved day by day, and which subagents ran. Filters: period, project, model, idle (Subagents uses only period and project).
- `Share by work type` (share, half: agent time, active time, tokens, turns). `Agent time per day by work type` (stacked, half, long form). `Time and tokens per work type` (existing table, gains an `active_s` column). `By subagent type` (existing table).
```
| Share by work type (rows, bars)  | Agent time per day by work type (stacked) |
| Time and tokens per work type (table)                                        |
| By subagent type (table)                                                     |
```

##### Projects (dashboard "Projects") and Models (dashboard "Models")
Projects questions: which projects took the time and tokens, and how many sessions and prompts each had. Filters: period, project, idle. Panels: `Share by project` (share, full) and `By project` (existing table).
Models questions: which models were used, how many tokens each, and how much session time ran under each main model. Filters: period, project, model, idle. Panels: `Share by main model` (share, full, help line "Grouped by each session's main model") and `By model` (existing table, with exact tokens per model).
```
| Share by project / main model (rows: label, agent, active, tokens with bars)  |
| By project / By model (table)                                                |
```

##### Tools and skills (dashboards "Tools and MCP" and "Skills")
Questions: which tools, MCP servers, MCP tools, and skills were used, how often, with how many errors, and which loaded items were used at all. Filters: period, project.
- `MCP servers` (new share, half). `Tool calls (top 100)` (kind becomes share, half). `MCP calls` (kind becomes share, label "server / tool"). `Loaded vs used` (table, on both dashboards). `Skill uses` (kind becomes share, gains a `uses` column).
```
| MCP servers (share)           | Tool calls (share)                            |
| MCP calls (share)             | Loaded vs used (table)                        |
| Skill uses (share)            | Loaded vs used (table)                        |
```

##### Setups (dashboard "Setups")
Questions: which setups ran, when the setup changed and what changed, and what each setup used. Filters: period, project, model, idle. Panels: the three existing tables, each with a `help` line. No new charts.

##### Sessions, Compare, SQL
See the page specs below.

#### Panel kinds and dashboards.toml schema
Kinds in `serve.KINDS`: `table`, `bar`, `stat` (existing) and `trend`, `stacked`, `share` (new).

| Kind | SQL shape | Drawn as |
|---|---|---|
| table | any | table; click a header to sort; "Copy table" |
| bar | label, value | the share renderer, without percents |
| stat | one row | tiles: the first `big` columns large, the rest on a details line; `delta` adds the previous period |
| trend | `day_local`, then numeric series; or long form `day_local, series, value` | lines over days; missing days filled with 0; y axis starts at 0 |
| stacked | same as trend | stacked bars per day; past 8 series, the rest fold into "Other" |
| share | leading text columns (joined " / " as the label), then numeric columns | a table with bars inside the cells; `pct` columns show the value, a muted percent of the column total, and a 4 px bar under them; other columns show only the value; rows stay in SQL order; the first 8 rows show, then "Show all (N more)" |

Every chart kind (trend, stacked, share, bar) has a "Table" toggle that shows the same rows as a table with "Copy table".

New optional fields. All have defaults, and unknown fields are still ignored as today.

| Field | On | Values | Default |
|---|---|---|---|
| page | dashboard | sidebar page name | the dashboard name |
| hidden | dashboard or panel | true: not drawn, still queryable | false |
| width | panel | full, half, third | full |
| help | panel | one line of text shown under the title | none |
| big | stat panel | integer >= 1 | all columns |
| delta | stat panel | true or false | false |
| pct | share panel | list of column names | the first numeric column |

`bad_dashboard` validates these fields, and its messages name the dashboard and the panel, as today. A bad user entry is skipped and listed in `errors`. `describe` passes the fields to the page with defaults filled in. `options_sql` may return two columns: value and label.

Before (this keeps working unchanged after the phase):
```toml
[[dashboards]]
name = "Work types"
[[dashboards.panels]]
title = "Time and tokens per work type"
kind = "table"
sql = """..."""
```
After:
```toml
[[dashboards]]
name = "Work types"
page = "Work"            # sidebar page; Subagents also sets page = "Work"
[[dashboards.panels]]
title = "Share by work type"
kind = "share"
width = "half"
help = "Agent time, active time, and tokens per kind of work."
pct = ["agent_s", "active_s", "tokens"]
sql = """..."""
```

New variables in the shipped `dashboards.toml`. Each defaults to "all", which binds NULL.
- `start`, `end`: local dates `YYYY-MM-DD`, both inclusive. `queries.FILTER` adds `AND (:start IS NULL OR started_at >= CAST(strftime('%s', :start, 'utc') AS INTEGER)) AND (:end IS NULL OR started_at < CAST(strftime('%s', :end, '+1 day', 'utc') AS INTEGER))`. The CAST is required because SQLite sorts every number before every text value. `queries.params` binds both as None, so `tracker report` does not change. `serve.one_value` accepts "all" or a real date (`datetime.date.fromisoformat`); anything else raises a ValueError that names the expected form.
- `session`: a full session id. Used only by "Session detail", the hidden dashboard behind the Sessions drawer.
- `setup`: a setup id. Used only by "Compare". Its `options_sql` returns `setup_id` plus a label such as `ab12cd34, model, effort, 12 sessions, from 2026-11-02`.

The page handles `since`, `start`, `end`, `idle`, `session`, and `setup` itself. On a page whose panels use `:since` but not `:start` (an old user dashboard), the Period control stays enabled and the presets send `since` as whole days (7, 30, 90; All time sends "all"); Custom dates is disabled there with a note. On pages that use `:start`, `since` is always "all". Any other variable a page uses (for example in a user dashboard) gets a plain dropdown in the filter bar.

#### Filter bar and URL state
- Period: Last 7 days, Last 30 days (default), Last 90 days, All time, or Custom dates (two native date inputs). A preset of N days sets `start` = today minus (N - 1) and `end` = today, in local calendar days. Do day math with `new Date(y, m - 1, d + n)`, never by adding milliseconds. All time sends `start` and `end` as "all". `since` follows the rule in the line above (only old `:since` pages receive days).
- Project and Model: selects filled from the `/api/dashboards` options. Projects show their short names.
- More: a `<details>` popover, not a modal. It holds the idle cutoff (1, 5 (default), 15, or 30 minutes) and the line "Pauses longer than this are not counted in agent or active time."
- A summary line under the bar ("Dec 1 to Dec 30 (30 days)") and a Reset link that restores the defaults.
- Previous period (for `delta` on Overview): the same number of days, ending the day before `start`. All time has no previous period, and the tiles say "No previous period for All time".
- Hash format:
  - `#/<page-slug>?period=30&project=<value>&model=<value>&idle=300`. The slug is the page name, lowercased, with spaces turned into `-`.
  - Custom dates add `start=` and `end=`. An open Sessions drawer adds `session=`.
  - Compare uses `a.period`, `a.start`, `a.end`, `a.project`, `a.model`, `a.setup`, and the same keys with `b.`.
- History: a filter change replaces the hash (`history.replaceState`). A page change pushes a new entry, so Back moves between pages. `hashchange` re-renders. Unknown keys are ignored, and invalid values fall back to the defaults.

#### Number and time formatting rules
The formatters are one pure block in `index.html` between `/* format:begin */` and `/* format:end */`. The block has no DOM access and no `Intl` or `toLocaleString`, so it gives the same output in every JS engine. The cases below are also stored in `<script type="application/json" id="format-cases">` as `[rule, input, expected]` entries. A `title` attribute always carries the exact value.

| Rule | Applies to | Input | Shown | Hover |
|---|---|---|---|---|
| dur | columns ending in `_s` | 0, 45, 245, 2040, 11527, 400000 | 0s, 45s, 4m 5s, 34m, 3h 12m, 111h | `3h 12m 7s (11,527 s)` |
| num | other numbers | 987, 9876, 35104, 350400, 999950, 35104222, 1234567890 | 987, 9,876, 35.1K, 350K, 1M, 35.1M, 1.2B | exact, grouped: `35,104,222` |
| pct | share percent | 0, 0.004, 0.4237, 1 | 0%, <1%, 42%, 100% | one decimal: `42.4%` |
| diff | Compare and delta | +720 s, -45 s, 0, +1500000 | +12m, -45s, 0, +1.5M | exact, signed |
| chg | percent change | A=10 B=12; A=0 B=5; A=0 B=0 | +20%, n/a (A is 0), 0% | none |
| day | `day_local` | 2026-12-07 | Dec 7 | Mon 2026-12-07 |
| dt | columns ending in `_local` | 2026-12-07 14:05:09 | Dec 7 14:05 | the full value |
| id | `session_id`, `setup` | a full id | the first 8 characters (session_id opens its detail drawer) | the full id |
| null | any | null | blank in tables, 0 in tiles | none |
| label | column names | `agent_s`, `cache_read`, `mcp_calls` | Agent time, Cache read, MCP calls | none |

Rounding:
- Below 100 of a unit, show one decimal; at 100 or more, none. Drop a trailing ".0". A value that rounds up to 1000 moves to the next unit (999,950 shows as 1M).
- Durations: under 1 min, seconds; under 10 min, minutes and seconds; under 1 h, minutes; under 100 h, hours and minutes; otherwise hours.
- Negative values follow the same rules with a leading "-" (ASCII hyphen-minus).

Tables, tiles, and charts use these rules. The SQL page shows raw values. "Copy table" always copies exact raw values as tab-separated text.

Time terms live in one `TERMS` object in the JS. Every label, tooltip, and the key line under the Overview tiles uses it:
- Agent time: "Time the agent spent working on your prompts. Pauses longer than the idle cutoff are left out."
- Active time: "Time with any activity in the session, the agent's or yours (reading, typing). Pauses longer than the idle cutoff are left out."
- Wall time: "From the first to the last event of a session, pauses included."

Agent time and active time always appear as a pair, at the same size, agent first. Wall time appears only in details lines, tables, and Compare.

#### Visual system
Plain and familiar: the tool should get out of the way of the task.
- Type: the system UI sans for everything; `ui-monospace` only for SQL and ids. A fixed rem scale with a ratio of about 1.2, in px: 12 (axis labels, footnotes), 13 (tables, labels), 14 (body), 16 (panel titles), 20 (page title), 28 (large tile values). Tabular numerals on every number. Weights 400 and 600 only.
- Spacing: a 4 px base (4, 8, 12, 16, 24, 32). 24 between panels, 12 to 16 inside a panel, more space above a heading than below it.
- Color roles are CSS custom properties, with light and dark values switched by `prefers-color-scheme`:
  - `--bg`, `--surface` (panels), `--surface-2` (sidebar, table header), `--text`, `--text-muted`, `--border`.
  - `--accent`: only for the current page, the focus ring, the primary button, and selected controls.
  - `--state-error`: only for request and SQL errors, never for data.
  - `--series-1` to `--series-8`: a colorblind-safe categorical set (for example the Okabe-Ito order, without yellow on light backgrounds).
- Contrast: text and muted text at least 4.5:1 on their surfaces; series colors and the focus ring at least 3:1 against `--surface`. A test checks this from the CSS.
- Series colors (and non-color cues for lines: a dash pattern and marker shape per color index, so series are never told apart by color alone): fixed by name where known (agent time `--series-1`, active time `--series-2`, input, output, cache read, cache write `--series-3` to `--series-6`), otherwise assigned in order of first appearance. A name keeps the same color everywhere on a page. Share bars use one neutral color, because their rows are already labeled.
- Charts: the y axis starts at 0, with 3 to 5 light gridlines and formatted tick labels. X labels are thinned to fit. No 3D (except the Explore 3D page, see its section), gradients, shadows, or entrance animation. Lines are 2 px; bars have a 1 px gap. On hover or keyboard focus, a vertical guide and a tooltip list every series for that day (formatted, plus exact). The legend sits under the chart; clicking an item hides or shows that series (`aria-pressed`). Chart height is 220 px; width follows the panel.
- States:
  - Loading: a static skeleton block at the panel's height (no spinner, no shimmer).
  - Empty: a message that names the active filters, such as "No sessions match: Last 7 days, project demo. Try All time or another project."
  - Error: the error text, the line "This panel's SQL is in dashboards.toml", and a Retry button.
  - `/api/dashboards` errors show in a banner, as today.
- Keyboard and screen readers:
  - A skip link to the main content; the sidebar is a `<nav>` of real links; `<main>` has one `<h1>`; panels are `<section>` elements with headings in order.
  - Every control has a visible focus ring (2 px accent, 2 px offset).
  - Sortable headers are buttons with `aria-sort`.
  - Charts are focusable, with `role="img"` and an `aria-label` summary (series, days, totals). Arrow keys move the day guide. The Table toggle is the full alternative.
  - Loading and "Copy table" feedback go to one polite `aria-live` region.
  - Time terms show their definition on hover and on focus (a `data-help` tooltip) and through `aria-describedby`.
- Motion: hover and focus color changes take at most 150 ms, and there is no motion under `prefers-reduced-motion: reduce`.
- Layout:
  - Content is at most 1600 px wide.
  - At 1400 px and wider, `third` panels are one third wide. From 1100 to 1399 px, `third` and `half` panels are both half width. Under 1100 px, every panel is full width. Under 900 px, the sidebar becomes a top bar of wrapping links.
  - Tables scroll inside their panel, never the whole page. The layout must work at 200% zoom on a 1280 px screen.
- Left to the implementer: exact hex values (within the contrast test), sidebar width, the tick algorithm, tooltip placement, skeleton shapes, and empty-state hint wording (within the rules above). No icons: text labels only. (Phase 7 overrides this: the sidebar has icons, and the type sizes, spacing and card gap follow the Phase 7 design system. Where the two phases disagree, Phase 7 wins.)

#### Compare page spec
Question: how did two periods, or two setups, differ in time, tokens, and activity?
- Controls: two filter rows labeled A and B, each with period (same presets plus Custom dates), project, model, and setup ("all" or one setup). The idle cutoff is shared, under More. Defaults: B is the current filter bar, and A is the same filters for the previous period. On this page these rows replace the global filter bar.
- Dashboard "Compare". Its panels all use `:setup`, `:model`, and `{sessions}` or `{filter}`:
  - `Totals`: sessions, prompts, agent_s, active_s, wall_s, tokens, input, output, cache_read, cache_write, tool_calls, mcp_calls, skill_uses, subagent_runs.
  - `Per prompt`: total divided by prompts for agent time, active time, tokens, and output.
  - `Work types`: work_type, agent_s, active_s, tokens.
  - `Skills and MCP servers used`: name ("skill: x" or "mcp: y") and calls.
- Each panel runs twice (with the A variables and with the B variables). The panel kind is ignored here:
  - A one-row result becomes one row per metric: Metric, A, B, Difference (B minus A), Change (the `chg` rule).
  - A many-row result is joined on the label column (the union of both sides) and ordered by the A plus B total of the first numeric column, then by name. Each numeric column gets A, B, and B minus A. A label missing on one side shows 0 there.
- Neutral by design: differences use the same color and weight as other numbers, with an explicit sign. No arrows, no colors, and no words like up, down, better, or worse. A header line says "Difference is B minus A."
- Skipped: more than two sides, per-tool comparison, statistical tests, and charts on Compare.
```
| A: Period [Previous 30 days v] Project [all v] Model [all v] Setup [all v]   |
| B: Period [Last 30 days v]     Project [all v] Model [all v] Setup [all v]   |
| Difference is B minus A.                                                      |
| Metric      | A        | B        | Difference | Change                       |
| Agent time  | 21h 4m   | 24h 10m  | +3h 6m     | +15%                         |
| Work type   | A agent | B agent | Diff | A tokens | B tokens | Diff            |
```

#### Sessions page spec
- List: a new panel `Sessions` (table, full). Columns: session_id (a link), started_local, project, main model, prompts, agent_s, active_s, wall_s, tokens, output, tool_calls, mcp_calls, skill_uses, and work types (distinct names, comma separated). It shows the latest 200 sessions under the filters, newest first; clicking a header sorts. The old `Latest 100 sessions` panel stays, hidden.
- Detail drawer: clicking a row opens a right-side drawer over the list. The session_id cell is a real link-styled button, so the keyboard can open it; the whole row is also clickable with the mouse.
  - Markup and focus: the drawer has `role="dialog"`, `aria-modal="true"`, and `aria-labelledby` pointing at its heading ("Session ab12cd34, demo, Dec 7 14:05"). On open, focus moves into the drawer (its heading) and Tab stays inside it. On close, focus returns to the row's session_id link that opened it.
  - Closing: a Close button and the Esc key close it. Clicking the dimmed list area also closes it. The list stays visible behind the drawer and keeps its scroll position and sort.
  - Width: the smaller of 720 px and 100% of the screen; under 900 px it is full width.
  - URL: opening sets `#/sessions?session=<id>` (a new history entry), the same hash opens the drawer on load, and the browser Back button closes it. Close and Esc use Back when the drawer was opened in this visit, otherwise they replace the hash without `session`. A `session` value that matches no session shows the drawer with the message "No session with this id matches the filters."
  - Filters: changing a filter while the drawer is open keeps it open; the drawer ignores Period, Project, and Model and uses only `:session` and `:idle`.
  - Content: a hidden dashboard "Session detail", whose panels use only `:session` and `:idle` (no `{filter}`). All panels are full width inside the drawer:
    - `Summary` (stat, `big = 4`): agent time, active time, tokens, prompts. The details line has wall time, input, output, cache read, cache write, tool calls, MCP calls, skill uses, project, start time, main model, and setup.
    - `Turns` (table): turn start (local time), work type, agent_s, active_s, tokens, output, tool calls, errors, and tools (up to 5 distinct names). The agent time cell has a bar inside it.
    - `Tools used` (share): tool, calls, errors.
- Skipped: a separate detail page, a graphical turn timeline, the subagent tree, per-message rows, file paths, and prompt text (never stored).
```
| Sessions list (stays visible, keeps scroll)     | Session ab12cd34, demo, Dec 7 14:05   [Close] |
| session | started | project | agent | ...       | Agent time | Active time | Tokens | Prompts    |
| ab12cd34 | Dec 7 14:05 | demo | 12m | ...        | (details line)                                |
| ...                                             | Turns (table: start, type, agent [bar], ...)  |
|                                                 | Tools used (share)                            |
```

#### SQL page spec
- A monospace text area, a Run button (also Ctrl+Enter or Cmd+Enter), and the note "One read-only SELECT or WITH statement, up to 5,000 rows, 30 s". It posts to `/api/sql`, which does not change.
- Results: a table of raw values (not compacted), sortable, with "Copy table", the row count, and a note when the result was cut at 5,000 rows.
- Examples: buttons built from the fenced `sql` blocks in `SCHEMA.md`, each labeled with the line above its block. A click fills the text area.
- Schema guide: a collapsible section showing `SCHEMA.md` as preformatted text, fetched from a new `GET /api/schema`.
- The last query is kept in `sessionStorage`, not in the hash, because long SQL does not belong in a URL.
- Skipped: syntax highlighting, autocomplete, `{filter}` placeholders in the text area, saved queries.
```
| SQL                                                    Schema guide [show]   |
| Examples: [Tokens by project] [MCP and skill use] [Setup changes] ...        |
| [ text area                                                              ]   |
| [Run]  One read-only SELECT or WITH statement, up to 5,000 rows, 30 s        |
| results table (raw values)                                 [Copy table]      |
```

#### Backend changes
- `queries.py`: `FILTER` gains the `start` and `end` clauses; `params()` binds both as None.
- `serve.py`:
  - `KINDS` adds trend, stacked, and share.
  - `bad_dashboard` and `bad_var` validate the new fields.
  - `describe` passes the display fields and supports two-column `options_sql`.
  - `one_value` validates `start` and `end`.
  - New `GET /api/schema` returns `{"text": <SCHEMA.md>}` through the same handler, so the Host and Origin checks, headers, and error handling apply. No other endpoint changes.
- `dashboards.toml`: the new variables, the new and changed panels listed above, `page` fields, dashboards reordered by page (`load_config` keeps file order), and header comments that document the kinds and fields.
- Unchanged: `/api/panel`, `/api/sql`, `/api/dashboards` (fields are only added), `tracker query` (panel ids and JSON shape), `tracker report`, the CSP and every limit, and the read-only connection and authorizer.
- Performance: Overview sends about 10 panel requests, including the previous period, and each `{sessions}` query scans `activity`. UI-2.4 measures this on real data. No caching unless the user asks for it.

#### Plan and tracker
- Execution: Sonnet at medium effort, with one reviewer per task. Run commands from the repo root.
- "Tests pass" means `test_ui.py` plus the existing socket-free tests (`test_ingest`, `test_report`, `test_classify`, `test_query`). `test_serve.py` runs where sockets are allowed (the user's machine).
- When dashboards are added or reordered, update the name list and the dashboard counts (9 and 10) in `test_serve.py`.
- Human checkpoint command: `python3 tracker/src/tracker.py serve`.
- Before every commit, check the staged files: no DB, logs, screenshots, or real data.

New test files:
- `tracker/tests/test_ui.py`: no sockets and no browser. Covers the config schema, panel SQL on the fixtures, HTML sanity (including the drawer markup from UI-3), the format cases, and contrast.
- `tracker/tests/ui_demo.toml`: a user dashboards file with one panel of each kind, used by the tests and by the UI-1 checkpoint.
- `tracker/tests/sanity_ui.py`: a manual check. It imports real transcripts into a temp DB, runs every shipped panel through `serve.run_panel`, and prints only row counts, seconds per panel, and invariant results.

Tests set `TZ=UTC` (and call `time.tzset()`) before opening the DB. The fixture sessions start on 2026-01-01.

##### UI-1: shell, filters, formatters, chart primitives
Skipped on purpose: new shipped panels (UI-2 and later), Compare, the Sessions drawer, and SQL examples.
- [x] UI-1.1 Variables `start`, `end`, `session`, `setup` (see Backend changes). Check, in `test_ui.py` on the fixture DB: `start=end=2026-01-01` keeps every fixture session and `start=2026-01-02` gives 0; `start=2026-02-30` and `end=12/01/2026` raise a ValueError that names the form; `all` binds None. `test_report.py` and `test_query.py` pass unchanged.
- [x] UI-1.2 Kinds and fields in `serve.py` (`KINDS`, validation, `describe`, two-column `options_sql`). Check, in `test_ui.py`: the shipped config has no errors; a user file with `width = "huge"`, `big = 0`, `pct = "x"`, and `hidden = "yes"` is rejected with messages that name the dashboard and panel; an old-style user file (no new fields) loads and `describe` gives `page` = the dashboard name, `width` = full, `hidden` = false; `ui_demo.toml` loads with no errors and each of its panels runs through `serve.run_panel`.
- [x] UI-1.3 New `index.html` shell:
  - Sidebar built from `page`, with hidden dashboards left out and SQL last.
  - Filter bar and hash state, panel grid by `width`, `help` lines, and filters disabled with "not used on this page".
  - Renderers for the existing kinds: table (sort and "Copy table"), bar, and stat (with `big`).
  - The old SQL box moved, as is, to the SQL page.

  Check, in `test_ui.py`: no `https?://` URL other than 127.0.0.1 and localhost in `index.html` or `serve.py`; no `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write`, `eval`, `new Function`, `<link`, `<img`, or `src=`; the JS `RENDERERS` keys equal `serve.KINDS`; no em dashes or en dashes.
- [x] UI-1.4 Formatters: the format block, `format-cases`, `TERMS`, and a `#/selftest` route that runs the cases and prints ok or FAIL for each one. Check, in `test_ui.py`: the cases JSON parses, every rule in the formatting table has a case, and every example in that table is present. If `node` or `osascript -l JavaScript` exists, the format block runs on every case and all pass; otherwise the test prints "skip: no JS engine".
- [x] UI-1.5 Chart primitives: the trend, stacked, and share renderers (SVG built with `createElementNS`), legend toggles, tooltip, arrow keys, the Table toggle, series colors, and folding past 8 series. Check, in `test_ui.py`: the light and dark custom properties parse; text and muted text are at least 4.5:1, and series 1 to 8 and the focus ring at least 3:1 against `--surface`; `prefers-reduced-motion` is present.
- [x] UI-1.6 States: skeleton, empty (naming the filters), panel error with Retry, and the banner. Check: `test_ui.py` finds the empty-state and error strings, and the tests pass.
- [x] UI-1.7 Human checkpoint (driven in a browser: self-test 57 of 57 ok, filters and hash restore, Back, popover, dark mode all pass; found and fixed the line-chart legend icons stretching to chart size, with a `test_ui.py` check; hover tooltip values, Table toggle, Copy table, and Tab order were not checked). From the repo root, run `TRACKER_DASHBOARDS=tracker/tests/ui_demo.toml python3 tracker/src/tracker.py serve`. Look at:
  - The sidebar lists the shipped pages plus "UI demo", with SQL last.
  - Changing Period, Project, or Model changes the numbers and the URL hash, and reloading that URL restores them. Back returns to the previous page.
  - Every demo kind draws: lines, stacked bars with legend toggles, and share rows with percents and "Show all".
  - Hovering over a chart day shows exact values.
  - Tab reaches every control, with a visible focus ring.
  - Switching the system to dark mode switches the colors.
  - `#/selftest` shows all ok.
  - The Table toggle and Copy table work on a chart, a share, and a table. A filter a page does not use is disabled with a note.
  - The More popover holds the idle cutoff and closes with Esc.

  Then the phase review and a commit (code, tests, tracker).

Choices made in UI-1:
- Because `queries.FILTER` now reads `:start` and `:end`, every shipped dashboard lists `start` and `end` (and `since`) among its variables. The page owns those three plus `idle`, `project`, and `model`. `test_serve.py` expects the Overview variable set `{project, model, since, start, end, idle}`.
- `session` and `setup` are shipped variables, but no shipped panel uses them yet, so the filter bar only shows a plain dropdown for them on a user dashboard that does. `session` has the single option "all". `setup` uses the new two-column `options_sql`.
- The SVG namespace identifier (`http://www.w3.org/2000/svg`, never fetched) is the only URL left in `index.html`. The "no external URLs" checks in `test_ui.py` and `test_serve.py` allow exactly that string.
- Rules the plan left open: a duration drops zero parts ("5m", not "5m 0s"); numbers below 10,000 show grouped exact digits; the `diff` hover is the signed exact duration or number; `chg` shows one decimal only when the change is under 1%; bar panels scale to the largest value, share panels to the column total.
- Share bars use `--bar`, one neutral color. Series 8 is a near-black (light) or near-white (dark) so it differs from series 1 in lightness, which keeps it distinct under color-vision deficiency and "Other" (folded series) is a separate gray, `--series-other`.
- The Sessions drawer, the SQL examples, delta tiles, and the previous period are later phases. `delta` is validated and passed through `describe` but not drawn yet.
- Review fixes applied to UI-1 (before the human checkpoint):
  - Controls are built once per panel (Table toggle, Show all, legends), so keyboard focus stays; the chart and table views are cached, so legend choices and table sort survive a Table toggle.
  - Chart readout: arrow keys announce the day's values through the live region; Esc dismisses the tooltip; the tooltip can be hovered (it sits against the current day's edge); the aria-label points to the Table button.
  - Old `:since` panels: see the `since` rule in Filter bar and URL state. `test_ui.py` runs an old-style `:since` panel without `{filter}`.
  - Name lookups use `Map` (series colors, time terms); tests use series named `constructor`, `toString`, `hasOwnProperty`, `__proto__`.
  - The day axis is padded to the selected period (All time shows only days with data); lone and isolated points get markers.
  - Hash routing: slugs are URI-encoded, a bad escape never throws, built-in names (`sql`, `selftest`) are reserved and clashing page names get a numeric suffix; `page` is trimmed and page names that differ only by case are one page (server and page agree).
  - Date inputs: From must not follow To, both are required; invalid input shows a message with `aria-invalid`; the inputs are disabled where Period is. Idle must be one of the offered options.
  - Palette and lines: series 8 changed for color-vision safety; lines also differ by dash pattern and marker shape.
  - Table header help sits on the sort button (`data-help` and `aria-describedby`), with no focusable element inside the button.
  - Formatter edges: non-numbers give "n/a", no "-0" or "+0s", 9999.6 and 10000 both show 10K, a missing or zero baseline gives "n/a" for `chg`, garbage dates are returned as typed, and tick labels never repeat.
  - Safari and layout: details marker rule, More closes when focus leaves it, a reserved chart height (no shift after the skeleton), no bar stroke below 4 px per day, and the SQL page ignores stale results.
  - `serve.py`: a NULL label in a two-column `options_sql` falls back to the value (a NULL value is dropped); `end=9999-12-31` keeps every session; `describe` marks a panel `limited` when its SQL has a LIMIT.
  - Share percents on a LIMITed query are shares of the shown rows. Such panels (the Tool calls, MCP calls, and Skill uses shares in UI-2 and UI-3) show the note "Percentages are shares of the shown rows"; no extra SQL is added.
  - Tests: `index.html` has a second pure block (`state:begin` to `state:end`) covering hash round trips, period math across month, leap-year, and clock-change days (run under three time zones), series fill, single and all-zero series, and folding; `test_ui.py` runs it under `node` and prints "SKIP" when `node` is missing. It also scans for inline event attributes, `javascript:`, and `@import`.
- The JS renderers were smoke-run under `node` against a throwaway DOM stub (not part of the repo) because no browser could be opened; the format block runs on every case under `node` in `test_ui.py`.

##### UI-2: Overview and Work
Skipped on purpose: drill-down links from Overview rows, and per-day charts on other pages.
- [x] UI-2.1 (built; `test_serve.py` still needs a run outside this sandbox, which blocks binding a port) Overview panels (see Information architecture): `Totals` reordered with `tokens` and `wall_s` added, `big = 5`, `delta = true`; `Time per day` and `Tokens per day`; shares for work types, projects, main models, skills, MCP servers, and tools; `Output tokens per day` hidden; the two `test_serve.py` checks that read `rows[0][0]` changed to read `sessions` by name. Check, in `test_ui.py`, at the defaults and at `model=demo-model-a`:
  - The per-day agent and active sums equal `Totals`, and the per-day token sums equal `Totals.tokens`.
  - The project share sums equal `Totals`. The work type share sums, including the outside-turns remainder, equal the agent and active time in `Totals`.
  - Every panel uses every variable its dashboard shows, except idle (a socket-free copy of the `test_serve.py` rule).
- [x] UI-2.2 (built; checked in a browser on real data for Last 30 days, Last 7 days, and All time; `previousRange` has JS tests across month, leap-day, year-end and clock-change cases) Stat delta: a second request for the previous period; tile text "Previous 30 days: X" and "+Y (+Z%)" following the `diff` and `chg` rules, none for All time; the details line and the time key line under the tiles. Check: the tests pass, and the UI-2.5 checkpoint.
- [x] UI-2.3 (narrowed after decision 14: the Work page is Activities then Subagents; `Share by group` became a share and `Agent time per day by group` became stacked, with `agent_s` as its value column, in place of the work type panels below; Subagents moved onto the Work page and now honors the model filter; `grp_name` and `label_*` columns get readable headers; checked in a browser; the originally planned work type panels are not built) Work page: `page = "Work"` on Work types and Subagents, with the dashboards reordered by page; `active_s` added to `Time and tokens per work type` (the outside-turns row gets total active time minus the turn sum); `Share by work type`; `Agent time per day by work type` (long form, by turn start day). Check: in `test_ui.py`, the work type active and agent columns add up to `Overview/Totals`, and the stacked sums equal the share's agent total. `test_classify.py` passes.
- [x] UI-2.4 (result, real logs, 422 sessions, 3,258 prompts: every invariant from 2.1 and 2.3 holds at All time and for Last 30 days, with no panel errors; import and classify 23.7 s; seconds per panel all under 1; Overview in total 1.8 s at All time and 1.7 s for Last 30 days, Work page 2.7 s and 2.4 s; on the live server all Overview panels finish in about 2 s in parallel, about 4 s with the previous-period requests; the first browser load once took up to about 10 s, which did not reproduce and is probably a cold disk cache or the start-up import (unverified)) `sanity_ui.py` on real data, at the defaults and for Last 30 days. Pass: every invariant from 2.1 and 2.3 holds and no panel errors. Record the seconds per panel here (no names). If the Overview total is over 10 s, report it in the phase review; do not optimize unasked.
- [x] UI-2.5 (driven in a browser: Agent time and Active time tiles are the same size with hover definitions, previous-period lines show and disappear on All time, shares show percents, no red, green, or arrow, Work page charts and tables render; the tiles and both charts end at 793 px in a 900 px window, which is borderline once browser chrome is subtracted) Human checkpoint (`python3 tracker/src/tracker.py serve`). Look at:
  - The tiles and both charts fit without scrolling on a 1440 x 900 screen.
  - The agent time and active time tiles are the same size, and hovering over their labels shows the definitions.
  - The previous-period lines show, and disappear on All time.
  - The per-day bars look consistent with the tiles.
  - The work type, project, model, skill, MCP, and tool shares show percents.
  - There is no red, green, or arrow anywhere.
  - The charts and tables on the Work page.

  Then the phase review and a commit.

##### UI-3: Projects, Models, Tools and skills, Setups, Sessions
Skipped on purpose: per-project and per-model trend charts, and a setup diff view beyond the existing table.
- [x] UI-3.1 (built; share sums equal Overview/Totals at the defaults, project=/work/demo, and model=demo-model-a) `Share by project` and `Share by main model`. Check: in `test_ui.py`, the share sums equal `Overview/Totals` at the defaults and at `project=/work/demo`.
- [x] UI-3.2 (built; Tools and MCP and Skills share the page Tools and skills; panel ids unchanged) Tools and skills: `page` on both dashboards; the new `MCP servers` share; `Tool calls (top 100)`, `MCP calls`, and `Skill uses` (plus its `uses` column) become shares. Check: `test_query.py` passes unchanged (ids and values); in `test_ui.py`, the MCP servers calls equal the `MCP calls` total.
- [x] UI-3.3 (built; help lines on all three Setups panels, and `prev_setup` also uses the id format) Setups: `help` lines, widths, and the `id` format rule for `setup`. Check: the tests pass.
- [x] UI-3.4 (built; the drawer is wired through the `session` hash key. Notes: the session id cell opens the drawer on any table with a `session_id` column; a `session` or `setup` value must be an id of letters, digits, and - _ . : (checked in `serve.one_value`); the Turns panel is a share so its agent time cell has a bar) The Sessions list and the Session detail drawer (see Sessions page spec), with the `session` hash key, focus handling, and Back behavior. Check, in `test_ui.py`: the data checks are unchanged: at `session=sessA`, `Summary` tokens and times equal that session's `{sessions}` row, the `Turns` agent sum equals its agent_s, and the `Tools used` calls equal its tool calls; at `session=all` every detail panel returns 0 rows without an error; the detail panels use no variable other than `session` and `idle`. New: the drawer markup and JS in `index.html` contain `role="dialog"`, `aria-modal`, and `aria-labelledby`; a Close button; a key handler for Escape; code that returns focus to the opener; and a `hashchange` handler that closes the drawer when `session` leaves the hash.
- [x] UI-3.5 (driven in a browser: drawer opens on the right with focus on its heading, the list keeps its scroll, Esc and Close return focus to the opener, reload and Back behave, filters keep it open, an unknown id shows the message; header sort and long-name hover were not checked) Human checkpoint. Look at:
  - The shares and tables on each page.
  - MCP labels read "server / tool".
  - The Sessions list sorts when a header is clicked.
  - Clicking a row opens the drawer on the right, and focus moves into it. The list stays visible and keeps its scroll.
  - Esc and the Close button close the drawer, and focus returns to the row that opened it.
  - Reloading a `#/sessions?session=<id>` URL opens the drawer. The browser Back button closes it.
  - Changing a filter with the drawer open keeps it open.
  - The bars in the turn table.
  - A long project or tool name wraps or truncates, with the full text on hover.

  Then the phase review and a commit.

##### UI-4: Compare
Skipped on purpose: three or more sides, charts, and saved comparisons.
- [x] UI-4.1 (built; Compare/Totals equals Overview/Totals on the 13 shared columns at three settings and equals the sum over each of the 4 fixture setups; Per prompt equals totals divided by prompts) Compare dashboard panels with `:setup` (see Compare page spec), and the `setup` option labels. Check, in `test_ui.py`: at `setup=all`, `Compare/Totals` equals `Overview/Totals` on the shared columns; at the fixture setup id it equals the sum over that setup's sessions; `Per prompt` equals the totals divided by prompts.
- [x] UI-4.2 (built; B defaults to the filter bar and A to the period before it, both sides live in `a.` and `b.` hash keys, `joinCompare` has node tests, the Overview tiles link to it, and the banned words check passes) Compare page: the A and B filter rows in the hash, the defaults, the two renderers, the difference rules, and the Overview link "Compare with previous period". Check, in `test_ui.py`: the banned words (`better`, `worse`, `improve`, `regress`, `efficient`, `score`, `rank`) do not appear as whole words in the visible text of `index.html` or `dashboards.toml`, and the format cases cover `diff` and `chg`.
- [x] UI-4.3 (driven in a browser on real data: default previous-versus-current view, two setups with their own numbers, a label on one side shows 0 on the other, differences are signed with no color, reload restores both sides, All time says there is no previous period) Human checkpoint. Look at:
  - The default view shows the previous period against the current one.
  - Picking two setups shows their numbers.
  - A label present on only one side shows 0 on the other.
  - Differences read "B minus A", with signs and no color.
  - The URL restores both sides.

  Then the phase review and a commit.

##### UI-5: SQL page, polish, accessibility, docs
Skipped on purpose: screenshots in the docs, syntax highlighting, tuning for forced-colors mode, and print styles.
- [x] UI-5.1 (built; the SQL page has examples built from SCHEMA.md, a schema guide, a saved last query, a row count, and Ctrl or Cmd+Enter; `GET /api/schema` is covered in `test_serve.py`, which could not run in this sandbox, and the running server predated it, so the page was checked in the browser with the schema fetch stubbed) The SQL page (see SQL page spec) and `GET /api/schema`. Check: in `test_ui.py`, the schema helper returns exactly the text of `SCHEMA.md` and its five example blocks parse into buttons (a regex over the same text); `test_serve.py` gains `/api/schema` requests (a foreign Host gets 403, the own Host gets 200).
- [x] UI-5.2 (audited in a browser on every page: one h1, no heading jumps, one nav and one main, every control named, one polite live region, labeled chart images, no horizontal page scroll at 390 px and 640 px (200 percent zoom on 1280); the audit found the Explore 3D request bug below) Accessibility and polish pass against the Visual system list: landmarks, headings, focus, `aria-sort`, `aria-pressed`, `aria-live`, chart labels, zoom, and narrow widths. Check: `test_ui.py` finds the skip link, `<nav`, `<main`, `aria-sort`, `aria-live`, and `aria-describedby`; the rest is checked by hand in 5.4.
- [x] UI-5.3 (README dashboard section with pages, filter bar, linkable views, the panel fields, and a before and after example; SCHEMA.md variables (stays under 80 lines); `dashboards.toml` header comments; no em or en dashes and no home paths under `tracker/`) Docs: the README dashboard section (pages, filter bar, linkable views, the new panel fields with the "After" example); the header comments in `dashboards.toml`; the new variables (`start`, `end`, `session`, `setup`) in `SCHEMA.md`, which stays under 80 lines; this tracker. Check: `test_query.py` passes (the SCHEMA rules and examples), `test_ui.py` finds no em dashes or en dashes under `tracker/`, and a grep of `tracker/` for the macOS home prefix finds nothing.
- [x] UI-5.4 (driven in a browser: SQL example runs and Copy table puts exact values on the clipboard, Tab order, keyboard chart reading, no horizontal scroll at 640 px, top bar under 900 px, dark and light mode, `tracker query --list` still lists the old ids) Human checkpoint. Look at:
  - The SQL page runs an example, and "Copy table" pastes exact numbers into a spreadsheet.
  - The Tab order goes from the skip link through the sidebar, the filter bar, and the panels.
  - A chart works with the keyboard alone.
  - At 200% zoom on a 1280 px screen, the page has no horizontal scroll.
  - Under 900 px, the sidebar becomes a top bar.
  - Dark mode is readable.
  - `tracker query --list` still lists the old ids.

  Then the final review and a commit.

##### Final review of Phase 7 (fresh reviewer, whole branch)
- Fixed, each with a check: opening Compare's side A popover while A is "Previous period" prefilled broken dates (`openRange`, node tests); a panel whose SQL ends in a `--` comment broke the Reference column listing (test with such a panel); Enter in a custom date field now applies it and the validation message is announced (`role="alert"`); clearing a chip returns focus to its control; the Reference page says when a panel could not be listed; the Output and Reasoning definitions now say Output excludes reasoning; Instruction files averages each file once per session; the duplicate heading on Work is gone (the section is now called Labeling).
- Rulings: `details > summary` styling the schema guide as a button is intended (UR-1.2). Labels in Explore 3D may sit up to 64 px from their cell, sideways only, so they never move beside another row; the test was updated to say so. Panels on Projects and Models ignore `:model` as before.
- Deferred minors: the Compare grid has a fixed six columns, so extra variables from a user file would misalign it (not verified; checked at 390 wide with the shipped variables only); no browser test drives the popover, chips and Compare end to end (the pure helpers are tested, the rest was driven by hand).

#### Risks
- Overview speed: about 10 window-function queries per load. UI-2.4 measures it; a fix comes later only if the user asks.
- The JS has no automated tests beyond the format cases. The renderers stay small, and every phase ends with a human look.
- Day boundaries use the local time zone in SQL and in the browser. Both run on the same machine, so they agree.

### Explore 3D (added during Phase 6, written up after the fact)
Status: built and tested, uncommitted. It was not in the original Phase 6 spec and was built without a plan; this section is the spec, so later work follows the same rules as everything else. The page is still being edited, so the description below follows the code as of this audit.

#### Intent and why
The shipped panels show one dimension at a time. Explore 3D lets the user pick any two of six dimensions and see tokens and agent time for every pair at once (for example Work Group by Model), to spot where the volume sits. Facts only, no ranking.

#### Decisions
- [mine] Exception to the "No 3D" chart rule in Visual system: only this page may use 3D, drawn on a `<canvas>` with no library and no network. Every other chart stays 2D. Overrule if you want it dropped.
- [mine] Six dimensions (`queries.EXPLORE_DIMS`): model, tool (MCP shown as server/tool), skill, subagent, work group, work activity.
- [mine] Height = total tokens (input + output + cache read + cache write). Color = agent time, as a heat scale with a legend. A step that has several tool calls or skills is split evenly across them, so no tokens are counted twice.
- [mine] Per axis limit: top 8, 10, 12, or 20 by tokens, the rest folded into "Other".
- [mine] Agent time counts only gaps that have an owning step. Gaps before the first step of a turn are dropped here, while the Activities panels give them to 1.1. On the fixtures this is 141 s against 145 s in `Overview/Totals`.
- [mine] Filters used: project, model, period (as start and end dates), idle. State lives in the hash (`x`, `y`, `limit`).
- Open question (unverified): the page sends `since=all` and relies on `start` and `end` for the period. Check at the checkpoint that "Last 30 days" really narrows the chart.

#### Tasks
- [x] EX-1 Backend: `EXPLORE_DIMS`, `explore3d_sql`, `serve.run_explore3d` (limit 1 to 50, `ValueError` on bad input), `GET /api/explore3d`. Check: in `test_ui.py`, all 36 dimension pairs give the `Overview/Totals` token total, every pair gives the same agent time (above 0, at most `Overview/Totals`), limit 1 folds into "Other", bad input raises; in `test_serve.py`, the endpoint returns a grid and rejects a bad dimension.
- [x] EX-2 Page: sidebar entry before SQL; canvas with rotate (drag), pan (Shift or right drag, or the Pan toggle), zoom (wheel, + and -), Top view, Reset view; hover tooltip; arrow keys select cells and announce values; Table toggle with exact numbers; Swap X / Y.
- [x] EX-3 Test repair (this audit): `test_ui.py` now runs the step classifier, so the 3D checks see real work groups and agent time (before, `step_work` was empty and every check passed with zero time); the pair check compares against `Overview/Totals`; `run_explore3d` keeps cells that carry agent time even when their tokens round to 0 (it dropped up to 2.7 s on the tool pairs).
- [x] EX-4 (fixed; labels left of the floor centre run leftwards and the rest rightwards, with a 14 px offset, so the two edges no longer meet at the front corner; full names stay in the tooltip) Labels: axis labels overlap near the front corner and are cut off at the right edge (seen in a screenshot). Fix by thinning or angling the labels, or by showing the full name in the tooltip only. Check: `test_ui.py` still passes; the EX-6 look.
- [x] EX-5 (README paragraph on dimensions, height and color, the even split, and unowned time) Docs: a README paragraph on the page (dimensions, height and color meaning, even split, unowned time); add "Explore 3D" to the dashboard section. Check: `test_query.py` passes, no em or en dashes, no home paths under `tracker/`.
- [x] EX-6 (driven in a browser. The open question was real: the page sent `start=undefined&end=undefined` for every preset period, so the server answered 400 and the chart never drew. It now sends the real dates, with a regression check. Rotate, pan, zoom, Top view, Reset, and arrow keys were not re-checked in this pass) Human checkpoint (`python3 tracker/src/tracker.py serve`). Look at:
  - Work Group by Model draws, and the labels are readable at the default view.
  - Hover and arrow keys show tokens, time, and steps; Table matches the chart.
  - Changing Period or Project changes the chart (the open question above).
  - Dark mode is readable and the legend matches the colors.
  - Rotate, pan, zoom, Top view, and Reset work with mouse and keyboard.
- [x] EX-7 Camera: drag rotates (no turn limit); right, middle or Shift drag and the Drag toggle pan; wheel and trackpad pinch zoom toward the cursor (0.25x to 12x); touch: one finger rotates, two fingers pinch and pan; double-click resets; hint line under the chart. The zoom math (`zoomAt`) lives in the state block. (built; node tests for `zoomAt`; driven in a browser with real mouse events: wheel zoom, drag rotate, Shift drag pan, double-click, keys. Two-finger touch is built but untested on hardware. Also fixed while there: the hover tooltip covered the pointer and flickered, the axis numbers hid behind tall bars, and the chart now redraws on a theme change.)
- [x] EX-8 Top view as a map: near 90 degrees the cells draw as full flat squares colored by time, empty cells as dashed outlines, the cell with the most time outlined and named under the chart, other cells labeled with their time when they fit. Check: node tests for `topCell` and `inkFor`; browser look in light and dark.
- [x] EX-9 Color scale: a perceptual light-to-dark scale (reversed in dark mode) on a square-root of time, legend says so. Check: node tests for `heatT` and `heatRgb` (monotonic, ends differ, no NaN); legend matches the cells.
- [x] EX-10 (built and driven in a browser in both color schemes; the side views expose the label crowding noted in EX-11) View picker: Top, Front, Back, Left, Right and Iso buttons over the upper right of the chart; each sets only the angle (zoom and pan stay), the current one shows as pressed, the toolbar's Top view button moves into it. The angle table and `viewAt` live in the state block. Check: node tests (each view found at its own angle, full turns, near misses), browser run with real clicks in both color schemes.
- [x] EX-11 (built and driven in a browser: names show in full up to the free room beside the chart; hovering any label shows its full name; the front-corner pair is pushed apart sideways, never up or down, so a label never points at the wrong row; an edge-on axis in a side view lists its names under the chart instead; top-view column labels alternate over two lines; anything left out is counted in the note. Node tests for `fitLabel`, `nudgeLabel`, `edgeOn`) Labels: some were cut off with "..." and some touched.

  Then the phase review and a commit.

### Phase 7: UI reorganization
Status: built and reviewed on branch `tracker-ui-layout`. Waiting for the user to run `test_serve.py` after a restart, and to merge.

#### Intent and why
Pages read as flat grids with drifting sizes. Each page now leads with key figures, then what changed, then detail, with links between pages, on one design system. Tokens and "loaded and used" come first, time second. Phase 6 anti-goals stand: facts only, no "keep" or "remove" hints.

#### Decisions
- User: consistency system plus new page arrangement (palettes, fonts, chart look kept); sticky compact filter bar with one date-range control and an active-filter summary; grouped sidebar with icons, Explore 3D under Overview.
- [mine] Overrides of Phase 6:
  - sidebar icons (Phase 6 said "No icons")
  - type sizes: 20 dropped, 18 and 24 added
  - card gap: 16 instead of 24
- [mine] New optional panel fields, display only: `section` (text) and `link` (a page name).
- [mine] Columns ending in `_share` show as a percent.
- [mine] Overview switches to the step classification:
  - the new `Overview/Work groups` panel
  - `Overview/Work types` is hidden
- [mine] `Activities/Session start overhead (estimate)` is copied to Setups; the original is hidden.
- [mine] Existing panel ids stay. New panels add ids. Columns are only added.

#### Design system
| Token | Value | Use |
|---|---|---|
| `--sp-1` to `--sp-7` | 4, 8, 12, 16, 24, 32, 48 px | all padding, margin, gap |
| `--control-h` | 32px | buttons, selects, inputs, date fields, summaries, chips |
| `--control-px` / `--field-px` | 12 / 8 px | side padding: buttons / fields |
| `--radius-sm` / `--radius` | 6 / 8 px | controls, chips, tooltips / cards, popovers |
| `--gap-card` | 16px | grid gap; sections 32px apart |
| `--bar-h` | 56px | sticky bar, `scroll-margin-top` |

| Role | Token | px / weight |
|---|---|---|
| page title (h1) | `--fs-page` | 24 / 600 |
| section title (h2; 32 above, 12 below) | `--fs-section` | 18 / 600 |
| card title | `--fs-card` | 14 / 600 |
| body, page description (muted) | `--fs-body` | 14 / 400 |
| label: fields, tables, legend, tiles, buttons | `--fs-label` | 13 / 400 |
| small: help, notes, axis, sidebar headings (600, caps) | `--fs-small` | 12 / 400 |
| number (tiles) | `--fs-number` | 28 / 600 |

Card (`.panel`: surface, 1px border, `--radius`, padding 16, flex column, gap 12):
- Header: 32 high. Title plus one action slot (the Table toggle on chart kinds). The help line goes under the title.
- Body: grows. Tables in a card have no outer border (row dividers and sticky header only), which fixes the double border.
- Footer: only when it has content, pinned to the bottom. "Show all" and notes on the left; "Copy table" and "Open <page>" on the right.
- Stat: borderless cells with 1px dividers, one column per big tile (two under 560px, container query); with `delta`, every tile reserves the previous-period lines.

Buttons (13px, 32 high):
- default `.btn`: surface, `--control-border`
- primary: accent fill (Run, Apply)
- subtle: no border, muted text (Table, Copy table, Show all, Open, chips, Reset)
- icon: subtle, 32 x 32, with an `aria-label`
- `.seg`: joined buttons (Explore 3D views, drag mode)

States:
- hover: `--surface-2`
- focus ring: unchanged
- pressed: accent text and border (default); accent text on `--surface-2` (subtle); accent fill (`.seg`)
- disabled: muted text on `--surface-2`, never opacity

Fields: 32 high, padding 0 8, 6px radius, selects 160 to 240px; the date field's inner padding is removed. Bars use inline labels; popovers and SQL keep stacked ones. Exempt from the height rule (inline text): legend items, sort buttons, `.linklike`, `.term`.

Grid: 6 columns (full 6, half 3, third 2), today's breakpoints. Rows stretch, so cards in a row share a height. Legends use `minmax(176px, 1fr)` grid columns. Charts stay 220px.

Screenshot problems and their fixes:
- Filter bar baseline: the date fields are taller and sit under higher labels (`align-items: flex-end`). Fix: one control height and inline labels (UR-1.2, UR-2.4).
- Title outline: the focus rule (UR-1.5).
- Weak hierarchy: 24 / 18 / 14 type roles (UR-1.5).
- Double borders, uneven card heights, ragged legends, heavy Table button: card anatomy, the row rule, the legend grid, the subtle variant (UR-1.3, UR-1.4).
- Mixed control sizes: the shared control rule plus the audits (UR-1.2, UR-5.1).

#### Shell
- Sidebar order:
  - Overview
  - Explore 3D
  - USAGE: Models, Projects, Work
  - SETUP: Tools and skills, Setups
  - INVESTIGATE: Sessions, Compare
  - YOUR PAGES (only when the user has added pages)
  - QUERY: SQL
- Why: Usage answers where tokens go, ordered by how far each choice moves them; Setup answers what is loaded and used.
- Items: 32 high, 16px icon from one `ICONS` map of SVG paths (`aria-hidden`); each group is a list labeled by its heading; under 900px, today's top bar with headings visually hidden.
- Filter bar: one row, sticky, `--bg` background with a bottom border, below the drawer. Layout: `[Last 30 days, Nov 19 to Dec 18 v] Project [All v] Model [All v] [More v] ... [Project: demo x] Reset`.
  - Range control: a `details` popover like More (Esc and focus-out close it, focus returns) with presets (Last 7, 30, 90 days, All time) and Custom (From, To, Apply); same `period`, `start`, `end` keys.
  - Chips: one per non-default filter, x resets it; never the period.
  - Unused filters: disabled, note as tooltip plus screen-reader text.
  - Compare: same bar, rows A and B, `a.*` and `b.*` keys unchanged.
  - Wraps under 1100px; not sticky under 900px.
- Page header: the h1, then one muted line saying what the page answers (`PAGE_INFO`).
- Focus: navigation still moves focus to the h1. `h1[tabindex="-1"]:focus-visible { outline: none }` removes the stray outline; the global ring stays.
- Headings: `section` (or, on multi-dashboard pages, the dashboard name) draws an h2; cards are then h3, else h2. `link` adds "Open <page>" to the footer, keeping the filters.

#### Pages
**Overview** (where tokens and time went, what the setup loaded and used):
1. `Totals` (full, big 5, delta). Tiles: Tokens, Agent time, Active time, Sessions, Prompts. Footer: "Compare with previous period".
2. Section "Tokens":
   - `Tokens per day` and new `Token mix` (half each).
   - `Models` and `Projects` (half each). Both gain `tokens`, with percents on tokens and agent time.
3. Section "Time and work": `Time per day` and new `Work groups` (half each).
4. Section "Loaded and used":
   - New `Setup use` (stat) and new `Loaded but not used` (bar), half each.
   - `Skills`, `MCP servers`, `Tools` (third each).

Links: Models, Projects, Sessions, Work, Tools and skills.

| New panel | Columns | Reads |
|---|---|---|
| Overview/Token mix | kind, tokens | `{sessions}` |
| Overview/Work groups | grp_name, agent_s, tokens, steps | `Activities/Share by group` SQL |
| Overview/Setup use | skills_loaded, skills_used, mcp_servers_loaded, mcp_servers_used | setup_items, skill_uses_shown, tool_calls |
| Overview/Loaded but not used | item ("skill: x"), sessions_loaded | same |
| Models/Tokens per day by model | day_local, model, tokens | `{filter}`, messages |
| Projects/Tokens per day by project | day_local, project, tokens | `{sessions}`, no `:model` (its dashboard has none) |
| Setups/Instruction files | file, sessions_loaded, chars, est_tokens (chars / 4) | setup_items, context_items |

Each uses every variable its dashboard shows; "used" follows the Loaded vs used rule; per-day panels use the session start day.

Other pages:
- **Explore 3D**: which dimension pairs hold the tokens and time.
  - Toolbar: X, Y, Per axis, Swap, Table.
  - Stage: a segmented view picker. Footer: drag mode, zoom, reset, legend, hint.
- **Models**: `Share by main model` and `Tokens per day by model` (half each). `By model` (full) gains `cache_read_share`, which is cache read / (input + cache read + cache write).
- **Projects**: `Share by project` and `Tokens per day by project` (half each), then `By project` (full).
- **Work**:
  - Activities share and per-day chart (half each), then `Time and tokens by activity` (full).
  - Section "How steps were labeled": its two tables, half each.
  - `By subagent type` becomes a share and gains `tokens`.
- **Tools and skills**: `Loaded vs used` moves first in both dashboards and gains `used_share`.
- **Setups**: Medians, Changes, Usage (full each), then `Session start overhead (estimate)` and `Instruction files` (half each).
- **Compare**: `Totals` and `Per prompt` half each (Compare starts honoring `width`).
- **Sessions, SQL**: new tokens. SQL gets a query card with Run in the footer, a results card, and a collapsed schema guide.

Not possible with current data (checked in `ingest.py`): subagents loaded but unused, per-item context size. Skipped: row drill-down, new chart kinds.

#### Plan and tracker
- Execution: Sonnet 5.5 at medium effort, with one reviewer per task.
- "Tests pass" means `test_ui`, `test_ingest`, `test_report`, `test_classify`, `test_query`, and `test_steps`.
- Browser: Playwright on `http://127.0.0.1:8811` (demo data), 1440 x 900, light and dark. The server re-reads `index.html` and `dashboards.toml` per request (checked in `serve.py`); `serve.py` changes need a restart by the user.

Snippets for `browser_evaluate` (each must return `[]`):
- A, controls: `[...document.querySelectorAll('button,select,input,summary')].filter(e=>e.offsetParent&&!e.closest('.lg,th,.linklike,.term')).map(e=>(e.id||e.className||e.tagName)+':'+Math.round(e.getBoundingClientRect().height)).filter(s=>!s.endsWith(':32'))`
- B, rows: `Object.values([...document.querySelectorAll('#grid>.panel')].reduce((m,p)=>((m[p.offsetTop]??=[]).push(p.offsetHeight),m),{})).filter(h=>new Set(h).size>1)`
- C, bar: `[...document.querySelectorAll('.fbar-main :is(button,select,input,summary)')].filter(e=>e.offsetParent).map(e=>{const r=e.getBoundingClientRect();return r.top+'/'+r.height}).filter((v,i,a)=>v!==a[0])`
- D, headings: `[...document.querySelectorAll('main :is(h1,h2,h3)')].map(h=>+h.tagName[1]).filter((l,i,a)=>i&&l-a[i-1]>1)`

##### UR-1: tokens and shared components
- [x] UR-1.0 Setup:
  - The user commits or folds in EX-7 to EX-11.
  - Create the branch `tracker-ui-layout`.
  - Copy this section into `PLAN.md`.
  - Save the output of `tracker query --list` to `/tmp/ur-list-before.json`.

  Check: the dash and home-path tests pass.
- [x] UR-1.1 (tokens in `:root`; every size, padding, margin and gap uses them; the type check now allows 12, 13, 14, 18, 24, 28 and bans raw sizes; brand uses the section size) Add the tokens to `:root`; every font-size uses `--fs-*`. Check: "UR-1.1: type tokens on {12,13,14,16,18,24,28}, no raw font-size outside :root" replaces the scale check (reason: sizes are now tokens); "UR-1.1: padding, margin and gap values are 0 or on the scale" passes.
- [x] UR-1.2 (one shared rule for select, input, .btn and disclosure summaries; variants subtle, icon, primary, seg; browser snippet A returns [] on Overview, Work, Models, Explore 3D and SQL) One control rule at `--control-h`, with the variants, the states, and the date fix; delete `.e3d-views .btn` and the summary padding. Check: "UR-1.2: only the shared rule sets a control height"; snippet A on Overview, Explore 3D, and SQL.
- [x] UR-1.3 (card anatomy with `.ptitle`, `.pbody`, `.pv` and `.pfoot`; Table, Copy table and Show all are subtle buttons; tables lose their inner border; rows stretch; snippet B returns [] on Overview, Work and Models. Also: `el()` now skips null children) Card anatomy, footer, subtle Table, borderless tables, gap 16 with stretch. Check: snippet B on Work and Overview; the computed `.panel .wrap` border is 0; contrast tests pass.
- [x] UR-1.4 (borderless tiles with dividers and one column per big tile, two under 560px by container query; delta lines reserved only when a comparison exists; legend as a grid; browser: the five tiles share a top and a height) Stat cells, reserved delta lines, legend grid. Check: the Overview tiles share a top and a height; the Work legend lines up at 1440 and 1100 wide.
- [x] UR-1.5 (page 24, section 18, card 14; `h1[tabindex="-1"]:focus-visible` drops the outline; the focused title shows no outline after a click on Work) Heading roles, h1 focus rule, `scroll-margin-top`. Check: "UR-1.5: only tabindex -1 headings drop the outline" passes, and so does the ring test; after a click on Work, the focused h1 has outline `none`, and Tab shows a ring.
- [ ] UR-1.6 Human checkpoint. Look at:
  - bar controls: one height, one baseline
  - no double borders
  - a light Table button
  - even tiles
  - no outline on the title
  - dark mode

  Then the review and a commit.

##### UR-2: shell
- [x] UR-2.1 (`serve.py` validates `section` and `link` as non-empty text, naming dashboard and panel, and `describe` passes both on; old files load unchanged) `serve.py`: `section` and `link` in `bad_dashboard` and `describe`. Check: bad types are rejected, naming the dashboard and panel; old files load unchanged.
- [x] UR-2.2 (`navGroups`, `PAGE_INFO` and `ICONS`; node tests for order, your pages, missing pages and SQL last; every shipped page has an icon and a note; the browser order matches; under 900px the groups flow into the top bar) `navGroups(keys)` in the state block, plus `PAGE_INFO` and `ICONS`. Check: node tests (shipped order; unknown pages go to Your pages; missing pages are skipped; SQL is last; no empty heading); every icon exists; the browser order matches.
- [x] UR-2.3 (one `rangeControl` for the page bar and both Compare rows; presets plus a custom range with Apply; same `period`, `start`, `end` and `a.*`, `b.*` keys; Esc closes it and returns focus; browser: presets give the old hash keys) One range control for the bar and both Compare rows (replacing three copies). Check: the node hash tests pass unchanged; in the browser, presets and a custom range give the old keys, reload restores them, and Esc returns focus.
- [x] UR-2.4 (sticky bar with the period button, inline labels, More, a chip per changed filter and Reset; `activeFilters` in the state block with node tests; unused filters are disabled with a tooltip and screen reader text; browser: bar top is 0 at the page bottom, a chip clears only its own key, snippet C returns [] on five pages; snippet C now skips closed popovers) Sticky bar, chips, Reset, disabled-filter tooltips; `activeFilters` in the state block. Check: node tests (defaults give no chips; the period is never a chip); snippet C; the bar top is 0 at the page bottom; a chip clears only its own key.
- [x] UR-2.5 (a one-line note under each title; a `section` or dashboard name draws an h2 and the cards under it are h3, a card above the first section stays h2; `link` adds "Open <page>" to the footer with the filters kept; snippet D returns [] on all ten pages. No shipped panel uses `section` or `link` yet, that is UR-3 and UR-4) Page header, headings, Open links. Check: snippet D on every page; Open keeps the filters.
- [x] UR-2.6 (Compare bar on one grid with A and B rows lined up; Explore 3D toolbar is X, Y, Per axis, Swap, Table with the drag, zoom and reset buttons under the canvas; Compare honors `width` and Totals and Per prompt are half) Compare bar, Explore 3D toolbar, Compare `width`. Check: the `a.*` and `b.*` keys restore; snippets A and C.
- [ ] UR-2.7 Human checkpoint: the user restarts the server and runs `test_serve.py`. Look at: groups, icons, sticky bar, chips, Back, Compare. Then a commit.

##### UR-3: Overview
- [x] UR-3.1 (columns ending in `_share` show as a percent, with the exact value on hover; format cases added, the rule list gains `share`) `_share` rule. Check: the cases `["share", ["cache_read_share", 0.4237], "42%"]` and a hover of `"42.4%"`; the rule set check gains `share` (reason: a new rule).
- [x] UR-3.2 (Totals leads with Tokens, then Agent time, Active time, Sessions, Prompts; Overview Models and Projects gain `tokens`, with percents on tokens and agent time, ordered by tokens; their token columns sum to Totals.tokens at the defaults, with a model filter and at idle 1800; the old column-order check was updated because tokens now lead) Tile order; `tokens` on the Overview Models and Projects shares. Check: the UI-2.1 column order is updated (reason: tokens first); the share sums equal `Totals.tokens`.
- [x] UR-3.3 (new `Token mix` and `Work groups`; `Work types` is hidden but still queryable; sections Tokens, Time and work, Loaded and used; links to Sessions, Models, Projects, Work and Tools and skills; Token mix sums to Totals.tokens, Work groups equals Activities/Share by group at three settings; the Overview order check was updated, and every shipped link names a page) Token mix, Work groups, Work types hidden, sections, links. Check:
  - Token mix sums to `Totals.tokens`.
  - Work groups equals `Activities/Share by group` at the defaults, with the model filter, and at idle=1800.
  - The Overview order check is updated (same reason).
  - Every `link` names a page.
- [x] UR-3.4 (new `Setup use` stat and `Loaded but not used` bar; counts equal the two Loaded vs used tables, not-used rows are exactly those with no sessions used, a model that matches nothing gives zeros and no rows; new columns have definitions on the Reference page) Setup use, Loaded but not used. Check:
  - With no model filter, the counts equal the `Loaded vs used` rows: all of them, and those with sessions_used > 0.
  - Not-used rows are exactly the rows with sessions_used = 0.
  - A model that matches nothing gives zeros.
  - The variable rule passes.
- [x] UR-3.5 (`sanity_ui.py` gains the new invariants and passes on real data: 446 sessions, Overview 2.7 s, all panels 5.0 s, import and classify 22.5 s) `sanity_ui.py` gains the new invariants and runs on real data; record the seconds per panel. Overview over 10 s goes to the review.
- [ ] UR-3.6 Human checkpoint: tokens, then time, then loaded and used. Then a commit.

##### UR-4: other pages, in order of value
- [x] UR-4.1 (Models: share and a new `Tokens per day by model` side by side, then `By model` with `tokens` and `cache_read_share`, ordered by tokens; per-day sums equal By model tokens model by model at three settings; cache share is between 0 and 1) Models. Check: the per-day sums equal the `By model` tokens, with and without the model filter; the cache share is in [0, 1].
- [x] UR-4.2 (Loaded vs used first in both Tools and MCP and Skills, with `used_share` shown as a percent; `test_query.py` rows gained `used_share` because a column was added) Tools and skills. Check: the `test_query.py` rows gain `used_share` (reason: a column was added); used_share = used / loaded.
- [x] UR-4.3 (Setups: the overhead panel is copied in beside a new `Instruction files` panel, and the Activities original is hidden; both overhead panels return equal rows; est_tokens is chars over 4; `test_steps.py` passes unchanged) Setups. Check: both overhead panels return equal rows; `test_steps.py` passes unchanged; est_tokens = chars / 4.
- [x] UR-4.4 (Projects: share and `Tokens per day by project` side by side, then By project; per-day sums equal the share's tokens project by project) Projects. Check: the per-day sums equal the share's tokens; project names are short.
- [x] UR-4.5 (Work: the two labeling tables sit under a section, `By subagent type` is a share with tokens; each row's tokens are the four kinds added up; the model filter check still passes) Work. Check: on every row, tokens = input + output + cache read + cache write; the UI-2.3 model check passes.
- [x] UR-4.6 (SQL page is a Query card with Run in its footer and a Results card, with the schema guide collapsed above; the session drawer's tables wrap so the Turns table no longer clips its last column; the drawer opens, Escape closes it and focus returns to the opener; snippet A returns [] on both) Drawer and SQL. Check: the UI-3.4 tests pass; the drawer opens, Esc closes it, focus returns; a SQL example runs; snippet A.
- [ ] UR-4.7 Human checkpoint per page. Then a commit.
- [x] UR-4.8 (built early, at the user's request) Reference page: a `GLOSSARY` of about 70 column definitions in `index.html`, a Filters and options table (with the pages that use each filter), a Pages list, and a search box. `serve.panel_columns` plans every visible panel with `LIMIT 0`, and `GET /api/columns` fills the "Shown on" column. Every column header, tile label and share header now shows its definition on hover. Check: `test_ui.py` fails if a visible panel shows a column with no definition (so UR-3 and UR-4 must add definitions for each new column), or if a definition is for a column nobody shows; every filter variable is described; `test_serve.py` checks the endpoint (run by the user after a restart).

##### UR-5: audit and docs
- [x] UR-5.1 (`css_audit` in `test_ui.py` fails on any font-size, padding, margin, gap, height, min-height or max-height off the scale; 12 height exceptions are listed with a reason and a test fails on a stale one; it catches an injected 30px height, 5px padding, 15px font, 7px gap, 3px margin and a raw size in `font:`; the unused `.summary` rule was removed) CSS audit test: fails on any height, padding, margin, gap, or font-size off the scale. Exceptions, each with a reason: chart 220, canvas 520, sidebar 220, drawer 720, breakpoints, borders of 1 and 2px. Check: it passes, and it fails on a copy with an injected 30px.
- [x] UR-5.2 (snippets A to D on 12 pages at 1440 x 900 and 390 x 844, in dark and light, with `section` and `link` fed to the browser because the demo server is old: A, B and D were clean everywhere; C was clean on every single-row bar and flags Compare only because its two rows (A and B) sit at different tops by design; Reference overflowed the page by 188 px at 390 wide, fixed by letting the page column shrink (`minmax(0, 1fr)`), then no page overflowed at 390, 600 or 820) Snippets A to D on every page at 1440 x 900 and 390 x 844, light and dark; no horizontal scroll. Record the results.
- [x] UR-5.3 (README Dashboard section rewritten for the new pages, shell, sections and links; `dashboards.toml` header comments cover `section`, `link`, `_share` and the glossary rule; Phase 6 "No icons" now says Phase 7 overrides it; no dashes and no home paths) Docs: README Dashboard section, `dashboards.toml` comments, this plan's overrides. Check: `test_query.py` passes; no dashes; no home paths.
- [x] UR-5.4 (the final review by a fresh Sonnet 5.5 reviewer found no Critical defect and 12 findings; every panel id from before is still listed, and 8 are new. `test_serve.py` still has to be run by the user after a server restart.) Final checkpoint: `test_serve.py` (run by the user), and every id in `/tmp/ur-list-before.json` is still listed. Then the final review and a commit.

#### Risks
- Overview gains four requests, one of them `{steps}` (2.4 s on the Work page with real data). UR-3.5 measures it.
- The date field and container queries were checked only in Chrome. Safari is checked at UR-2.7 (unverified).

#### Resolved questions (user)
1. Commit the Explore 3D work before UR-1: yes, done (separate commit on `main`).
2. Replace `Overview/Work types` with `Work groups` on Overview: yes (hidden, not deleted).
3. Storing the subagent listing so "subagents loaded but unused" can be answered: later, not in this phase.

### Phase 8: release as open source

#### Intent and why
Make the tracker something a stranger can find, understand, try, and trust. The user's decisions: its own repo (history kept, scan found no personal data), MIT license, title "AI Tokens Tracker", a LICENSE and a demo data script, no CONTRIBUTING or SECURITY files. The README must say loudly that it works with Claude Code only for now.

#### Plan and tracker
- [x] OS-1 New repo folder `ai-tokens-tracker` from the `tracker/` history (filter-branch); old repo untouched, nothing pushed.
- [x] OS-2 `tools/make_demo.py`: seeded fake transcripts (4 projects, 3 models, MCP, skills, subagents, two setups); `tests/test_demo.py` checks determinism and import.
- [x] OS-3 LICENSE (MIT), `.gitignore`, paths in tests fixed for the new root.
- [x] OS-4 README rewritten (pitch, Claude Code only notice, quick start, how it works, pages, privacy, agent use, limitations, why it is tied to Claude Code, tests); the old README is now `docs/reference.md`.
- [x] OS-5 Screenshots in `docs/screenshots/`: overview, overview-light, explore-3d-iso, explore-3d-top, models, setups, compare. Taken in Chrome at 1440 wide from the demo data (the user started the demo server because this environment cannot bind ports).
- [x] OS-6 Final checks: socket-free suites pass; scan found personal info only in the LICENSE copyright line (intended); every README link and image resolves; committed. `test_serve.py` not run here.

#### Resolved questions (user)
Standalone repo; MIT; name "AI Tokens Tracker"; extras: LICENSE and demo data script, README only otherwise.

### Later, not planned in detail
- Other agents via `tracker add` (write one usage row: agent, session, model, tokens, timestamps).
- Context cost estimate (chars / 4 of listings and instructions) as an explicit "estimate" panel.

## Resolved questions
1. Python 3.11+ required: yes (user).
2. Store file paths and first word of Bash commands: yes (user).
3. Capture raw setup facts from Phase 1: yes (user).
4. Project = launch directory, worktrees folded into the repo root: yes (user).
5. Import timing: at the start of every command, no hooks. Hooks are not the logging backbone: Claude Code already writes the transcripts, and the tracker only reads them. Running any command at least weekly beats the 30 day cleanup. An opt-in SessionEnd hook is a possible later extra, not planned.
6. No dollar amounts and no Claude Code cost estimate. Numbers only (user).
7. UI upgrade, headline "Tokens": all four kinds added up (input, output, cache read, cache write), with the split shown beneath (user).
8. UI upgrade, default period: Last 30 days (user).
9. UI upgrade, per-day charts: by the local day a session started, so daily values add up to the totals (plan default stands).
10. UI upgrade, session detail: a right-side drawer over the Sessions list, linkable through `#/sessions?session=<id>` (user).
11. UI upgrade, numbers in tables: compact, with exact values on hover and in "Copy table" (plan default stands).
12. UI upgrade, replaced panels (`Overview/Output tokens per day`, `Sessions/Latest 100 sessions`): hidden, still queryable (plan default stands).
13. UI upgrade, base branch: `tracker-ui` from `tracker-phase-4` (plan default stands).
14. UI upgrade, the `Work types` dashboard stays hidden (user). The Work page keeps Activities and Subagents. UI-2.3 needs its scope revisited before it starts, because its panels were written for a visible `Work types` dashboard.
