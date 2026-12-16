CREATE TABLE IF NOT EXISTS files (
  path TEXT PRIMARY KEY, session_id TEXT, agent_id TEXT, size INTEGER, mtime REAL,
  offset INTEGER, missing INTEGER DEFAULT 0, imported_at REAL
);
CREATE TABLE IF NOT EXISTS sessions (
  session_id TEXT PRIMARY KEY, project TEXT, first_cwd TEXT, encoded_dir TEXT,
  started_at REAL, ended_at REAL, version TEXT, entrypoint TEXT, n_prompts INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS messages (
  message_id TEXT PRIMARY KEY, src TEXT, session_id TEXT, agent_id TEXT, is_sidechain INTEGER, ts REAL,
  request_id TEXT, model TEXT, input_tokens INTEGER, output_tokens INTEGER,
  cache_read_tokens INTEGER, cache_write_tokens INTEGER, cache_write_5m INTEGER, cache_write_1h INTEGER,
  web_search INTEGER, web_fetch INTEGER, service_tier TEXT, speed TEXT, effort TEXT,
  cwd TEXT, git_branch TEXT, version TEXT,
  attr_skill TEXT, attr_plugin TEXT, attr_mcp_server TEXT, attr_agent TEXT, attr_mcp_tool TEXT
);
CREATE TABLE IF NOT EXISTS tool_calls (
  tool_use_id TEXT PRIMARY KEY, src TEXT, message_id TEXT, session_id TEXT, agent_id TEXT, ts REAL,
  name TEXT, kind TEXT, mcp_server TEXT, mcp_tool TEXT, skill TEXT, subagent_type TEXT,
  file_path TEXT, bash_head TEXT, result_ts REAL, is_error INTEGER
);
CREATE TABLE IF NOT EXISTS skill_uses (src TEXT, session_id TEXT, agent_id TEXT, ts REAL, skill TEXT, via TEXT);
CREATE TABLE IF NOT EXISTS agents (
  agent_id TEXT PRIMARY KEY, session_id TEXT, parent_tool_use_id TEXT, agent_type TEXT,
  model TEXT, effort TEXT, spawn_depth INTEGER
);
CREATE TABLE IF NOT EXISTS activity (src TEXT, session_id TEXT, agent_id TEXT, ts REAL, kind TEXT);
CREATE TABLE IF NOT EXISTS context_items (src TEXT, session_id TEXT, ts REAL, kind TEXT, name TEXT, sha1 TEXT, chars INTEGER);

CREATE INDEX IF NOT EXISTS messages_session ON messages(session_id);
CREATE INDEX IF NOT EXISTS messages_ts ON messages(ts);
CREATE INDEX IF NOT EXISTS messages_src ON messages(src);
CREATE INDEX IF NOT EXISTS tool_calls_session ON tool_calls(session_id);
CREATE INDEX IF NOT EXISTS tool_calls_ts ON tool_calls(ts);
CREATE INDEX IF NOT EXISTS tool_calls_src ON tool_calls(src);
CREATE INDEX IF NOT EXISTS skill_uses_session ON skill_uses(session_id);
CREATE INDEX IF NOT EXISTS skill_uses_src ON skill_uses(src);
CREATE INDEX IF NOT EXISTS activity_session_ts ON activity(session_id, ts);
CREATE INDEX IF NOT EXISTS activity_src ON activity(src);
CREATE INDEX IF NOT EXISTS context_items_session ON context_items(session_id);
CREATE INDEX IF NOT EXISTS context_items_src ON context_items(src);
CREATE INDEX IF NOT EXISTS sessions_started ON sessions(started_at);
CREATE UNIQUE INDEX IF NOT EXISTS context_items_uniq ON context_items(session_id, kind, COALESCE(name, ''), COALESCE(sha1, ''));

PRAGMA user_version = 1;
