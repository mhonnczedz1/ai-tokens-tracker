# ai_agent_tracker: spec, plan, tracker

Status: Phases 1 to 4 done and committed. Phase 5 (MCP server) was dropped by the user. Remaining: merge the branches.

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
- Lives in a self-contained `tracker/` folder of the public `claude-code-setup` repo. That repo's rules apply: no personal paths, project names, or internal service names in sources, tests, or docs; public domains only.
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
      SCHEMA.md      Phase 4: schema doc for agents
    tests/
      fixtures.py    builds synthetic transcript trees in a temp dir
      test_ingest.py, test_report.py, test_serve.py, test_classify.py, test_query.py
      sanity_real.py manual check on real logs, aggregates only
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
