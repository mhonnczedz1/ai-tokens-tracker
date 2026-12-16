-- Phase 3, additive only. Applied on top of schema.sql, or alone to a version 1 database.
-- Everything here is derived data: it can be dropped and recomputed from the Phase 1 tables.
CREATE TABLE IF NOT EXISTS session_setup (
  session_id TEXT PRIMARY KEY, setup_id TEXT, skills_hash TEXT, mcp_hash TEXT, instructions_hash TEXT,
  model TEXT, effort TEXT, version TEXT, n_skills INTEGER, n_mcp INTEGER, n_instructions INTEGER,
  wm REAL  -- watermark: MAX(files.imported_at) of the session when this row was derived
);
CREATE TABLE IF NOT EXISTS turn_work (
  session_id TEXT, turn_start REAL, work_type TEXT, rules_hash TEXT, wm REAL, PRIMARY KEY (session_id, turn_start)
);

-- Setup items per session: skill names, MCP server names, instruction files (path plus short content hash).
CREATE VIEW IF NOT EXISTS setup_items AS
  SELECT DISTINCT session_id, 'skill' AS kind, name AS item FROM context_items WHERE kind = 'skill' AND name IS NOT NULL
  UNION
  SELECT DISTINCT session_id, 'mcp', CASE WHEN instr(substr(name, 6), '__') > 0
      THEN substr(name, 6, instr(substr(name, 6), '__') - 1) ELSE substr(name, 6) END
    FROM context_items WHERE kind = 'tool' AND substr(name, 1, 5) = 'mcp__'
  UNION
  SELECT DISTINCT session_id, 'instructions', name || ' ' || substr(sha1, 1, 8)
    FROM context_items WHERE kind = 'instructions' AND name IS NOT NULL;

-- Slash commands count as skill uses only when the session's skill listing names them (Skill tool calls always count).
CREATE VIEW IF NOT EXISTS skill_uses_shown AS
  SELECT * FROM skill_uses su WHERE via = 'tool' OR EXISTS (
    SELECT 1 FROM context_items c WHERE c.session_id = su.session_id AND c.kind = 'skill' AND c.name = su.skill);

-- Per project (sessions with prompts only), each session whose setup differs from the project's previous session, with the items that differ.
CREATE VIEW IF NOT EXISTS setup_changes AS
  WITH o AS (SELECT s.project, s.session_id, s.started_at, ss.setup_id, ss.model, ss.effort, ss.version,
      LAG(s.session_id) OVER w AS prev_session, LAG(ss.setup_id) OVER w AS prev_setup,
      LAG(ss.model) OVER w AS prev_model, LAG(ss.effort) OVER w AS prev_effort, LAG(ss.version) OVER w AS prev_version
    FROM sessions s JOIN session_setup ss USING (session_id) WHERE s.project IS NOT NULL AND s.n_prompts > 0
    WINDOW w AS (PARTITION BY s.project ORDER BY s.started_at, s.session_id))
  SELECT project, session_id, prev_session, started_at, prev_setup, setup_id,
    (SELECT group_concat(kind || ': ' || item, ', ') FROM (
       SELECT kind, item FROM setup_items WHERE session_id = o.session_id
       EXCEPT SELECT kind, item FROM setup_items WHERE session_id = o.prev_session)) AS added,
    (SELECT group_concat(kind || ': ' || item, ', ') FROM (
       SELECT kind, item FROM setup_items WHERE session_id = o.prev_session
       EXCEPT SELECT kind, item FROM setup_items WHERE session_id = o.session_id)) AS removed,
    trim((CASE WHEN model IS NOT prev_model THEN 'model ' ELSE '' END)
      || (CASE WHEN effort IS NOT prev_effort THEN 'effort ' ELSE '' END)
      || (CASE WHEN version IS NOT prev_version THEN 'version' ELSE '' END)) AS also_changed
  FROM o WHERE prev_setup IS NOT NULL AND setup_id != prev_setup;

PRAGMA user_version = 2;
