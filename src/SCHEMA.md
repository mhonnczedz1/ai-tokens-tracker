# Tracker data for agents

Run `tracker query --list`, then `tracker query --sql "SELECT ..."` or `tracker query --panel "Dashboard/Panel" --var name=value`.
Output is a JSON array of objects (errors: `{"error": ...}`, exit 1). Read-only, one SELECT, at most 5,000 rows.
Add `--no-import` to skip the import of new transcript lines. Facts only: tokens, time, counts. No cost, no ranking.

## Tables (ts and *_at are Unix seconds, UTC; tokens are counts)
- sessions: session_id, source (claude, gemini, antigravity), project, started_at, ended_at, version, n_prompts (human prompts).
- messages: one row per model response (message_id). session_id, agent_id (set for subagents), is_sidechain,
  ts, model, input_tokens (excludes cache reads and writes), output_tokens, thinking_tokens (part of output_tokens),
  cache_read_tokens, cache_write_tokens, effort, version. Total input = input + cache_read + cache_write.
- tool_calls: tool_use_id, message_id, session_id, ts, name, kind (builtin, mcp, skill, agent), mcp_server, mcp_tool,
  skill, subagent_type, file_path (file tools), bash_head (first word), bash_cmd (allowlisted subcommand), result_ts, is_error.
- skill_uses: session_id, ts, skill, via (tool or slash). Prefer the view skill_uses_shown.
- agents: agent_id, session_id, agent_type, model, effort, spawn_depth.
- activity: session_id, agent_id, ts, kind (prompt or other). The source of all time numbers.
- context_items: what a session listed at start: session_id, kind (skill, tool, instructions), name, sha1, chars.
- files: one row per transcript read (path, size, mtime, missing = 1 when deleted; rows are kept).

## Derived tables and views
- session_setup: one row per session. setup_id (same id = same skills, MCP servers, instruction files, model,
  effort, version), n_skills, n_mcp, n_instructions, model, effort, version.
- turn_work (legacy): one row per turn (a human prompt up to the next). session_id, turn_start, work_type (work_types.toml).
- step_work: one row per step (message_id). session_id, agent_id, ts, turn_start, activity, basis (rule/proxy/none), coarse,
  input_activity, input_basis, label_input (context growth), label_output (output minus reasoning), label_reasoning, label_cached, est_tools.
- work_activities(id, name, grp, grp_name): the 20 activities in 5 groups plus unclassified (from activities.toml).
- step_tokens(session_id, ts, activity, basis, label_input, label_output, label_reasoning, label_cached): attributed labels
  (output/reasoning/cached to step activity; input growth to prior step or 1.1; session-start listing estimate to 5.1).
- setup_items(session_id, kind skill/mcp/instructions, item): what each session had loaded.
- skill_uses_shown: skill_uses where via is tool, or slash and the skill is in the session's listing (built-ins like /clear drop out).
- setup_changes: per project, sessions whose setup differs from the previous one: added, removed, also_changed.

## Rules
- Dedupe: a streamed response is many transcript lines with one message_id; it is one messages row. Never sum
  tokens from anywhere else. Subagent rows (is_sidechain = 1, agent_id set) belong to the parent session_id and count in session totals.
- Fan-out: sum tokens from messages alone, or in a per-session subquery, before joining tool_calls, skill_uses or activity;
  joining first multiplies the sums. Use COUNT(DISTINCT ...) when joining for counts. `step_tokens` has up to three rows
  per step: sum it alone, never join `tool_calls` before summing; `label_*` columns are not raw `input_tokens` / `output_tokens`.
- Time is not stored. Active time = sum of gaps between consecutive activity.ts in a session, counting gaps up to the
  idle cutoff (default 300 s); wall time = last minus first; agent time = active time after the first prompt, excluding gaps that end in a prompt.
  Easiest: `{sessions}` (CTE s: prompts, wall_s, active_s, agent_s, i, o, cr, cw, calls, mcp, skills),
  `{filter}` (CTE f: filtered sessions, drops NULL projects), or `{steps}` (CTE st: activity, basis, agent_s per counted gap).
- Project: the session's launch directory, worktrees folded into their repo root; NULL means none.
  Panels show the last path component (two when ambiguous); sessions.project holds the full path.
- Variables (given with --var name=value, default all, work in --sql and --panel): source (claude, gemini, antigravity), project (path or last component),
  model, since (whole days such as 7, or all; 7d also works), start and end (local dates YYYY-MM-DD, both inclusive),
  session and setup (an id of letters, digits, and - _ . :), idle (whole seconds, default 300). In SQL they are named parameters such as `:project`.
  A repeated --var: the last wins. A panel that does not use a variable ignores it. Bad ids or values give an error naming the valid form.

## Example queries
Tokens by project:
```sql
SELECT s.project, SUM(m.input_tokens) AS input, SUM(m.output_tokens) AS output, SUM(m.cache_read_tokens) AS cache_read FROM messages m JOIN sessions s USING (session_id) GROUP BY s.project ORDER BY s.project
```
MCP and skill use by name:
```sql
SELECT 'mcp' AS kind, mcp_server || '/' || mcp_tool AS name, COUNT(*) AS calls FROM tool_calls WHERE kind = 'mcp' GROUP BY 2 UNION ALL SELECT 'skill', skill, COUNT(*) FROM skill_uses_shown GROUP BY skill ORDER BY 1, 2
```
Setup changes:
```sql
SELECT project, datetime(started_at, 'unixepoch') AS started, prev_setup, setup_id, added, removed, also_changed FROM setup_changes ORDER BY started_at
```
Tokens by activity group:
```sql
SELECT w.grp_name, SUM(t.label_input) AS input, SUM(t.label_output) AS output, SUM(COALESCE(t.label_reasoning, 0)) AS reasoning, SUM(t.label_cached) AS cached FROM step_tokens t JOIN work_activities w ON w.id = t.activity GROUP BY w.grp, w.grp_name ORDER BY w.grp
```
Loaded vs used (skills in a session's listing, and whether the session used them):
```sql
SELECT i.item AS skill, COUNT(DISTINCT i.session_id) AS sessions_loaded, COUNT(DISTINCT u.session_id) AS sessions_used FROM setup_items i LEFT JOIN skill_uses_shown u ON u.session_id = i.session_id AND u.skill = i.item WHERE i.kind = 'skill' GROUP BY i.item ORDER BY i.item
```
