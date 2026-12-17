-- Step-level classification, additive only. The ALTER TABLE columns (messages.thinking_tokens, tool_calls.bash_cmd)
-- are added by ingest.connect, because ADD COLUMN has no IF NOT EXISTS. Statements end with ";" at the end of a line.
-- Everything here is derived data except the two columns: step_work can be dropped and recomputed.
CREATE TABLE IF NOT EXISTS step_work (
  message_id TEXT PRIMARY KEY, session_id TEXT, agent_id TEXT, ts REAL, turn_start REAL,
  activity TEXT, basis TEXT, coarse INTEGER, input_activity TEXT, input_basis TEXT,
  label_input INTEGER, label_output INTEGER, label_reasoning INTEGER, label_cached INTEGER,
  est_tools INTEGER, rules_hash TEXT, wm REAL
);
CREATE INDEX IF NOT EXISTS step_work_turn ON step_work(session_id, turn_start, ts);
CREATE TABLE IF NOT EXISTS work_activities (id TEXT PRIMARY KEY, name TEXT, grp TEXT, grp_name TEXT);

-- Up to three rows per step: its own labels, its Input (to the activity that produced the results), the session-start estimate.
CREATE VIEW IF NOT EXISTS step_tokens AS
  SELECT session_id, ts, activity, basis, 0 AS label_input, label_output, label_reasoning, label_cached FROM step_work
  UNION ALL
  SELECT session_id, ts, input_activity, input_basis, label_input - est_tools, 0, 0, 0 FROM step_work
  UNION ALL
  SELECT session_id, ts, '5.1', 'estimate', est_tools, 0, 0, 0 FROM step_work WHERE est_tools > 0;
