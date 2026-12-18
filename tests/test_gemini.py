"""Tests for Gemini CLI, Antigravity CLI, and multi-source tracking."""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import classify
import fixtures
import ingest
import queries
import serve
import steps

check = fixtures.check
T0 = fixtures.T0
SECRET = "GEMINI-ANTIGRAVITY-SECRET-VALUE"


def _write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(data, f)


def build_gemini_tree(root, projects_json_dir=None):
    """Build synthetic Gemini CLI session files under root (<slug>/chats/session-*.json)."""
    slug_a = "gproj-alpha"
    os.makedirs(os.path.join(root, slug_a, "chats"), exist_ok=True)
    with open(os.path.join(root, slug_a, ".project_root"), "w") as f:
        f.write("/work/gapp")

    sess1 = {
        "sessionId": "gem-sess-1",
        "startTime": fixtures.iso(T0),
        "lastUpdated": fixtures.iso(T0 + 60),
        "kind": "main",
        "messages": [
            {"id": "u1", "timestamp": fixtures.iso(T0 + 5), "type": "user", "content": [{"text": "read config and fix bug " + SECRET}]},
            {
                "id": "g1",
                "timestamp": fixtures.iso(T0 + 15),
                "type": "gemini",
                "content": "reading files " + SECRET,
                "thoughts": [{"subject": "plan", "description": "secret thought " + SECRET}],
                "model": "gemini-2.5-pro",
                "tokens": {"input": 1000, "output": 50, "cached": 600, "thoughts": 20, "tool": 10, "total": 1080},
                "toolCalls": [
                    {
                        "id": "tc1",
                        "name": "read_file",
                        "args": {"file_path": "/work/gapp/src/app.py"},
                        "status": "success",
                        "timestamp": fixtures.iso(T0 + 18),
                        "resultDisplay": "file body " + SECRET,
                    },
                    {
                        "id": "tc2",
                        "name": "activate_skill",
                        "args": {"name": "py-style"},
                        "status": "success",
                        "timestamp": fixtures.iso(T0 + 20),
                    },
                ],
            },
            {
                "id": "g2",
                "timestamp": fixtures.iso(T0 + 30),
                "type": "gemini",
                "content": "writing new file",
                "model": "gemini-2.5-pro",
                "tokens": {"input": 500, "output": 40, "cached": 400, "thoughts": 0, "tool": 0, "total": 540},
                "toolCalls": [
                    {
                        "id": "tc3",
                        "name": "write_file",
                        "args": {"file_path": "/work/gapp/src/new_helper.py", "content": SECRET},
                        "status": "success",
                        "timestamp": fixtures.iso(T0 + 35),
                    },
                    {
                        "id": "tc4",
                        "name": "myserver__lookup",
                        "args": {"q": SECRET},
                        "status": "success",
                        "timestamp": fixtures.iso(T0 + 38),
                    },
                ],
            },
            {
                "id": "g3",
                "timestamp": fixtures.iso(T0 + 45),
                "type": "gemini",
                "content": "running pytest and fixing failed test",
                "model": "gemini-2.5-flash",
                "tokens": {"input": 300, "output": 30, "cached": 100, "thoughts": 5, "tool": 0, "total": 335},
                "toolCalls": [
                    {
                        "id": "tc5",
                        "name": "run_shell_command",
                        "args": {"command": "pytest -q " + SECRET},
                        "status": "error",
                        "timestamp": fixtures.iso(T0 + 48),
                    },
                    {
                        "id": "tc6",
                        "name": "mcp__docs__fetch",
                        "args": {"url": SECRET},
                        "status": "success",
                        "timestamp": fixtures.iso(T0 + 50),
                    },
                    {
                        "id": "tc7",
                        "name": "delegate_to_agent",
                        "args": {"agent_name": "codebase_investigator"},
                        "status": "success",
                        "timestamp": fixtures.iso(T0 + 52),
                    },
                ],
            },
            {
                "id": "g4",
                "timestamp": fixtures.iso(T0 + 55),
                "type": "gemini",
                "content": "updating previously read app.py",
                "model": "gemini-2.5-flash",
                "tokens": {"input": 200, "output": 25, "cached": 150, "thoughts": 0, "tool": 0, "total": 225},
                "toolCalls": [
                    {
                        "id": "tc8",
                        "name": "replace",
                        "args": {"file_path": "/work/gapp/src/app.py", "old_string": "a", "new_string": SECRET},
                        "status": "success",
                        "timestamp": fixtures.iso(T0 + 58),
                    }
                ],
            },
        ],
    }
    p1 = os.path.join(root, slug_a, "chats", "session-2026-01-01T10-00-gem1.json")
    _write_json(p1, sess1)

    # Second project mapped via projects.json (with worktree suffix folded)
    slug_b = "gproj-worktree"
    if projects_json_dir is not None:
        _write_json(os.path.join(projects_json_dir, "projects.json"), {
            "projects": {"/work/gapp/.worktrees/feat": slug_b}
        })
    else:
        os.makedirs(os.path.join(root, slug_b, "chats"), exist_ok=True)
        with open(os.path.join(root, slug_b, ".project_root"), "w") as f:
            f.write("/work/gapp/.worktrees/feat")
    sess2 = {
        "sessionId": "gem-sess-2",
        "startTime": fixtures.iso(T0 + 200),
        "lastUpdated": fixtures.iso(T0 + 220),
        "messages": [
            {"id": "u2", "timestamp": fixtures.iso(T0 + 200), "type": "user", "content": [{"text": "quick grep"}]},
            {
                "id": "g5",
                "timestamp": fixtures.iso(T0 + 210),
                "type": "gemini",
                "content": "done",
                "model": "gemini-2.5-flash",
                "tokens": {"input": 50, "output": 10, "cached": 0, "thoughts": 0, "tool": 0, "total": 60},
                "toolCalls": [],
            },
        ],
    }
    p2 = os.path.join(root, slug_b, "chats", "session-2026-01-01T10-03-gem2.json")
    _write_json(p2, sess2)
    return p1, p2, sess1


def build_antigravity_tree(root):
    """Build synthetic Antigravity CLI brain/cache files under root."""
    sid = "agy-sess-1"
    meta_path = os.path.join(root, "cache", "conversation_metadata.json")
    _write_json(meta_path, {
        "conversations": {
            sid: {
                "summary": {
                    "WorkspaceURIs": ["file:///work/agy%20app/.claude/worktrees/wt1"],
                }
            }
        }
    })

    events = [
        {
            "step_index": 0,
            "created_at": fixtures.iso(T0 + 1000),
            "type": "SYSTEM_MESSAGE",
            "content": "system prompt " + SECRET,
        },
        {
            "step_index": 1,
            "created_at": fixtures.iso(T0 + 1005),
            "type": "USER_INPUT",
            "source": "USER_EXPLICIT",
            "content": "inspect build " + SECRET,
        },
        {
            "step_index": 2,
            "created_at": fixtures.iso(T0 + 1006),
            "type": "USER_INPUT",
            "source": "TASK_BOUNDARY",
            "content": "internal note",
        },
        {
            "step_index": 3,
            "created_at": fixtures.iso(T0 + 1015),
            "type": "PLANNER_RESPONSE",
            "model": "gemini-3-pro",
            "thinking": "internal reasoning prose " + SECRET,
            "response": "checking files " + SECRET,
            "input_tokens": 400,
            "cache_read_tokens": 200,
            "output_tokens": 80,
            "tool_calls": [
                {"id": "ac1", "name": "read_file", "args": {"Path": "/work/agy app/main.py"}},
                {"id": "ac2", "name": "run_command", "args": {"CommandLine": "git status --short " + SECRET}},
                {"id": "ac3", "name": "github__list_prs", "args": {"repo": SECRET}},
            ],
        },
        {
            "step_index": 4,
            "created_at": fixtures.iso(T0 + 1018),
            "type": "GENERIC",
            "status": "DONE",
            "exit_code": 0,
            "content": "file text " + SECRET,
        },
        {
            "step_index": 5,
            "created_at": fixtures.iso(T0 + 1021),
            "type": "GENERIC",
            "status": "DONE",
            "exit_code": 71,
            "content": "sandbox error " + SECRET,
        },
        {
            "step_index": 6,
            "created_at": fixtures.iso(T0 + 1024),
            "type": "GENERIC",
            "status": "INVALID",
            "content": "bad arg " + SECRET,
        },
        {
            "step_index": 7,
            "created_at": fixtures.iso(T0 + 1030),
            "type": "CHECKPOINT",
            "input_tokens": 120,
            "cache_read_tokens": 50,
            "output_tokens": 30,
        },
        {
            "step_index": 8,
            "created_at": fixtures.iso(T0 + 1040),
            "type": "PLANNER_RESPONSE",
            "model": "gemini-3-pro",
            "response": "spawning subagent and editing",
            "input_tokens": 150,
            "cache_read_tokens": 100,
            "output_tokens": 45,
            "tool_calls": [
                {"id": "ac4", "name": "edit_file", "args": {"Path": "/work/agy app/main.py", "Target": SECRET}},
                {"id": "ac5", "name": "invoke_subagent", "args": {"TypeName": "research", "Role": "Code Explorer"}},
            ],
        },
        {
            "step_index": 9,
            "created_at": fixtures.iso(T0 + 1044),
            "type": "GENERIC",
            "status": "ERROR",
            "content": "mismatch",
        },
        {
            "step_index": 10,
            "created_at": fixtures.iso(T0 + 1046),
            "type": "GENERIC",
            "status": "DONE",
            "exit_code": 0,
        },
    ]
    log_path = os.path.join(root, "brain", sid, ".system_generated", "logs", "transcript.jsonl")
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    with open(log_path, "w") as f:
        for ev in events:
            f.write(json.dumps(ev) + "\n")
    return log_path, events


tmp = tempfile.mkdtemp()
try:
    # 1. Gemini CLI isolated tests (single TRACKER_SOURCE directory + projects.json lookup)
    gem_base = os.path.join(tmp, "gem_only")
    gem_tmp = os.path.join(gem_base, "tmp")
    p1, p2, sess1 = build_gemini_tree(gem_tmp, projects_json_dir=gem_base)

    db_gem = os.path.join(tmp, "gem.db")
    conn = ingest.connect(db_gem)
    res = ingest.run(conn, gem_tmp)
    steps.classify(conn, steps.load_rules())
    classify.classify(conn, classify.load_rules())
    one = lambda c, s, *a: c.execute(s, a).fetchone()[0]

    check("gemini: discovers and imports 2 files", res["files_new"] == 2, res)
    check("gemini: sessions tagged source='gemini' and projects mapped (including worktree folding via projects.json)",
          one(conn, "SELECT COUNT(*) FROM sessions WHERE source='gemini' AND project='/work/gapp'") == 2)
    check("gemini: token math normalizes input (input - cached + tool) and output (output + thoughts)",
          conn.execute("SELECT SUM(input_tokens), SUM(output_tokens), SUM(thinking_tokens), SUM(cache_read_tokens), SUM(cache_write_tokens)"
                       " FROM messages WHERE session_id='gem-sess-1'").fetchone() == (760, 170, 25, 1250, 0),
          conn.execute("SELECT SUM(input_tokens), SUM(output_tokens), SUM(thinking_tokens), SUM(cache_read_tokens), SUM(cache_write_tokens)"
                       " FROM messages WHERE session_id='gem-sess-1'").fetchone())
    check("gemini: activate_skill, mcp split (server__tool & mcp__server__tool), delegate_to_agent, bash, files",
          one(conn, "SELECT COUNT(*) FROM skill_uses WHERE session_id='gem-sess-1' AND skill='py-style' AND via='tool'") == 1
          and conn.execute("SELECT mcp_server, mcp_tool FROM tool_calls WHERE tool_use_id='tc4'").fetchone() == ("myserver", "lookup")
          and conn.execute("SELECT mcp_server, mcp_tool FROM tool_calls WHERE tool_use_id='tc6'").fetchone() == ("docs", "fetch")
          and one(conn, "SELECT subagent_type FROM tool_calls WHERE tool_use_id='tc7'") == "codebase_investigator"
          and conn.execute("SELECT bash_head, bash_cmd FROM tool_calls WHERE tool_use_id='tc5'").fetchone() == ("pytest", "pytest")
          and one(conn, "SELECT is_error FROM tool_calls WHERE tool_use_id='tc5'") == 1
          and one(conn, "SELECT file_path FROM tool_calls WHERE tool_use_id='tc8'") == "/work/gapp/src/app.py")

    # Step & work-type classification on Gemini CLI tools
    step_acts = dict(conn.execute("SELECT message_id, activity FROM step_work WHERE session_id='gem-sess-1'").fetchall())
    step_bases = dict(conn.execute("SELECT message_id, basis FROM step_work WHERE session_id='gem-sess-1'").fetchall())
    check("gemini: step_work maps activate_skill=1.3, write_file(new)=3.1, failed test=4.3, post-failure edit=4.4(proxy)",
          step_acts["gem:gem-sess-1:g1"] == "1.3" and step_acts["gem:gem-sess-1:g2"] == "3.1"
          and step_acts["gem:gem-sess-1:g3"] == "4.3" and step_acts["gem:gem-sess-1:g4"] == "4.4"
          and step_bases["gem:gem-sess-1:g4"] == "proxy", (step_acts, step_bases))
    check("gemini: secret prompt, thought, response, and file/command args absent from DB",
          not any(SECRET in line for line in conn.iterdump()))

    # Unchanged second run -> 0 DB writes
    res2 = ingest.run(conn, gem_tmp)
    check("gemini: second ingest with unchanged (size, mtime) writes 0 rows", res2["files_new"] == 0 and res2["files_rewritten"] == 0 and res2["files_grown"] == 0, res2)

    # Rewritten Gemini JSON file (new message added, then truncated/rewritten smaller)
    sess1_grow = dict(sess1, messages=sess1["messages"] + [{
        "id": "g5",
        "timestamp": fixtures.iso(T0 + 70),
        "type": "gemini",
        "content": "added turn",
        "model": "gemini-2.5-flash",
        "tokens": {"input": 100, "output": 10, "cached": 50, "thoughts": 0, "tool": 0, "total": 110},
        "toolCalls": [],
    }])
    _write_json(p1, sess1_grow)
    os.utime(p1, (os.stat(p1).st_atime, os.stat(p1).st_mtime + 2))
    res3 = ingest.run(conn, gem_tmp)
    check("gemini: modified JSON file detected via (size, mtime) and re-imported without duplicating old rows",
          res3["files_rewritten"] == 1 and one(conn, "SELECT COUNT(*) FROM messages WHERE session_id='gem-sess-1'") == 5
          and one(conn, "SELECT SUM(input_tokens) FROM messages WHERE session_id='gem-sess-1'") == 810, (res3,))

    # Rewrite to smaller size
    _write_json(p1, sess1)
    os.utime(p1, (os.stat(p1).st_atime, os.stat(p1).st_mtime + 4))
    res4 = ingest.run(conn, gem_tmp)
    check("gemini: shrunk rewritten JSON file updates counts back cleanly",
          res4["files_rewritten"] == 1 and one(conn, "SELECT COUNT(*) FROM messages WHERE session_id='gem-sess-1'") == 4
          and one(conn, "SELECT SUM(input_tokens) FROM messages WHERE session_id='gem-sess-1'") == 760, (res4,))

    # Also verify read_file -> replace (without preceding failed test) gives 3.2 Update
    sess2_row = json.loads(open(p2).read())
    sess2_row["messages"] = [
        {"id": "u2", "timestamp": fixtures.iso(T0 + 200), "type": "user", "content": [{"text": "edit after read"}]},
        {"id": "g5a", "timestamp": fixtures.iso(T0 + 205), "type": "gemini", "model": "gemini-2.5-flash",
         "tokens": {"input": 25, "output": 5, "cached": 0, "thoughts": 0, "tool": 0},
         "toolCalls": [{"id": "t2a", "name": "read_file", "args": {"file_path": "/work/gapp/src/mod.py"}, "status": "success"}]},
        {"id": "g5b", "timestamp": fixtures.iso(T0 + 210), "type": "gemini", "model": "gemini-2.5-flash",
         "tokens": {"input": 25, "output": 5, "cached": 0, "thoughts": 0, "tool": 0},
         "toolCalls": [{"id": "t2b", "name": "replace", "args": {"file_path": "/work/gapp/src/mod.py"}, "status": "success"}]},
    ]
    _write_json(p2, sess2_row)
    os.utime(p2, (os.stat(p2).st_atime, os.stat(p2).st_mtime + 2))
    ingest.run(conn, gem_tmp)
    steps.classify(conn, steps.load_rules())
    s2_acts = dict(conn.execute("SELECT message_id, activity FROM step_work WHERE session_id='gem-sess-2'").fetchall())
    check("gemini: read_file followed by replace maps to 1.3 (Source File Reading) -> 3.2 (Code Editing)",
          s2_acts.get("gem:gem-sess-2:g5a") == "1.3" and s2_acts.get("gem:gem-sess-2:g5b") == "3.2", s2_acts)

    # Deleted file keeps DB rows & marks missing = 1
    os.remove(p2)
    ingest.run(conn, gem_tmp)
    check("gemini: deleted file keeps session rows and marks missing = 1",
          one(conn, "SELECT missing FROM files WHERE path=?", str(p2)) == 1
          and one(conn, "SELECT COUNT(*) FROM sessions WHERE session_id='gem-sess-2'") == 1)
    conn.close()

    # 2. Antigravity CLI isolated tests + incremental partial line + full import
    agy_dir = os.path.join(tmp, "agy_only")
    agy_log, agy_events = build_antigravity_tree(agy_dir)
    db_agy = os.path.join(tmp, "agy.db")

    # Write partial last line first, confirm incremental import skips incomplete line then finishes it
    partial = json.dumps({
        "step_index": 11,
        "created_at": fixtures.iso(T0 + 1060),
        "type": "PLANNER_RESPONSE",
        "model": "gemini-3-pro",
        "response": "final step",
        "input_tokens": 20,
        "cache_read_tokens": 0,
        "output_tokens": 10,
    })
    with open(agy_log, "a") as f:
        f.write(partial[:len(partial) // 2])

    conn_a = ingest.connect(db_agy)
    ra1 = ingest.run(conn_a, agy_dir)
    steps.classify(conn_a, steps.load_rules())
    classify.classify(conn_a, classify.load_rules())
    check("antigravity: session tagged 'antigravity', workspace URI decoded and worktree folded",
          conn_a.execute("SELECT source, project, n_prompts FROM sessions WHERE session_id='agy-sess-1'").fetchone()
          == ("antigravity", "/work/agy app", 1))
    check("antigravity: PLANNER_RESPONSE + CHECKPOINT token sums, thinking_tokens IS NULL",
          conn_a.execute("SELECT COUNT(*), SUM(input_tokens), SUM(output_tokens), SUM(cache_read_tokens), COUNT(thinking_tokens)"
                         " FROM messages WHERE session_id='agy-sess-1'").fetchone() == (3, 670, 155, 350, 0),
          conn_a.execute("SELECT COUNT(*), SUM(input_tokens), SUM(output_tokens), SUM(cache_read_tokens), COUNT(thinking_tokens)"
                         " FROM messages WHERE session_id='agy-sess-1'").fetchone())
    check("antigravity: GENERIC events FIFO-paired, exit_code!=0 / INVALID / ERROR -> is_error=1",
          conn_a.execute("SELECT tool_use_id, is_error FROM tool_calls WHERE session_id='agy-sess-1' ORDER BY ts, tool_use_id").fetchall()
          == [("ac1", 0), ("ac2", 1), ("ac3", 1), ("ac4", 1), ("ac5", 0)],
          conn_a.execute("SELECT tool_use_id, is_error FROM tool_calls WHERE session_id='agy-sess-1' ORDER BY ts, tool_use_id").fetchall())
    check("antigravity: run_command stores bash_head & bash_cmd without secret args; mcp & subagent parsed",
          conn_a.execute("SELECT bash_head, bash_cmd FROM tool_calls WHERE tool_use_id='ac2'").fetchone() == ("git", "git status")
          and conn_a.execute("SELECT kind, mcp_server, mcp_tool FROM tool_calls WHERE tool_use_id='ac3'").fetchone() == ("mcp", "github", "list_prs")
          and conn_a.execute("SELECT kind, subagent_type FROM tool_calls WHERE tool_use_id='ac5'").fetchone() == ("agent", "research"))
    check("antigravity: secret prose, system prompt, command args absent from DB",
          not any(SECRET in line for line in conn_a.iterdump()))

    # Complete the partial line and re-import incrementally
    with open(agy_log, "a") as f:
        f.write(partial[len(partial) // 2:] + "\n")
    ra2 = ingest.run(conn_a, agy_dir)
    check("antigravity: partial last line consumed cleanly once completed",
          ra2["lines"] == 1 and one(conn_a, "SELECT COUNT(*) FROM messages WHERE session_id='agy-sess-1'") == 4, ra2)
    conn_a.close()

    # 3. Combined multi-source DB + CLI report/query/dashboards/Explore 3D
    claude_dir = os.path.join(tmp, "claude_src")
    fixtures.build(claude_dir)
    gem_multi = os.path.join(tmp, "gem_multi")
    build_gemini_tree(gem_multi)
    agy_multi = os.path.join(tmp, "agy_multi")
    build_antigravity_tree(agy_multi)

    db_all = os.path.join(tmp, "all.db")
    env = dict(
        os.environ,
        TRACKER_DB=db_all,
        TRACKER_CLAUDE_SOURCE=claude_dir,
        TRACKER_GEMINI_SOURCE=gem_multi,
        TRACKER_ANTIGRAVITY_SOURCE=agy_multi,
        TRACKER_DASHBOARDS=os.path.join(tmp, "none.toml"),
        TRACKER_WORK_TYPES=os.path.join(tmp, "no_wt.toml"),
        TRACKER_ACTIVITIES=os.path.join(tmp, "no_act.toml"),
    )
    env.pop("TRACKER_SOURCE", None)
    run = lambda *a: subprocess.run([sys.executable, os.path.join(os.path.dirname(__file__), "..", "src", "tracker.py"), *a],
                                    capture_output=True, text=True, env=env)

    imp = run("import")
    check("multi-source CLI import exits 0 across all three tools", imp.returncode == 0, imp.stderr)

    conn_all = sqlite3.connect(db_all)
    src_counts = dict(conn_all.execute("SELECT source, COUNT(*) FROM sessions GROUP BY source").fetchall())
    check("multi-source DB holds sessions from claude, gemini, and antigravity",
          src_counts == {"claude": 4, "gemini": 2, "antigravity": 1}, src_counts)

    # tracker report --source filtering
    rep_all = run("report")
    rep_gem = run("report", "--source", "gemini")
    rep_agy = run("report", "--source", "antigravity")
    rep_bad = run("report", "--source", "cursor")
    check("report --source filters cleanly and prints By source table",
          rep_all.returncode == 0 and "By source" in rep_all.stdout
          and "Claude Code" in rep_all.stdout and "Gemini CLI" in rep_all.stdout and "Antigravity" in rep_all.stdout
          and rep_gem.returncode == 0 and "gapp" in rep_gem.stdout and "agy app" not in rep_gem.stdout
          and rep_agy.returncode == 0 and "agy app" in rep_agy.stdout and "gapp" not in rep_agy.stdout
          and rep_bad.returncode != 0,
          (rep_all.returncode, rep_bad.returncode, rep_bad.stderr))

    # Dashboard panels & Compare & Explore 3D & options_sql
    cfg = serve.load_config()
    desc = serve.describe(db_all, cfg)
    src_opts = {o["value"]: o["label"] for o in desc["vars"]["source"]["options"]}
    check("vars.source options_sql labels all three tools cleanly",
          src_opts == {"all": "all", "claude": "Claude Code", "gemini": "Gemini CLI", "antigravity": "Antigravity"}, src_opts)

    ov_tot = serve.run_panel(db_all, cfg, {"d": ["Overview"], "p": ["Totals"]})
    ov_src = serve.run_panel(db_all, cfg, {"d": ["Overview"], "p": ["Sources"]})
    src_tbl = serve.run_panel(db_all, cfg, {"d": ["Sources"], "p": ["By source"]})
    sess_tbl = serve.run_panel(db_all, cfg, {"d": ["Sessions"], "p": ["Sessions"]})
    sess_det = serve.run_panel(db_all, cfg, {"d": ["Session detail"], "p": ["Summary"], "session": ["gem-sess-1"]})

    tot_map = dict(zip(ov_tot["columns"], ov_tot["rows"][0]))
    check("Overview/Sources rows sum to Overview/Totals tokens and sessions",
          {r[0] for r in ov_src["rows"]} == {"Claude Code", "Gemini CLI", "Antigravity"}
          and sum(r[ov_src["columns"].index("tokens")] for r in ov_src["rows"]) == tot_map["tokens"]
          and len(src_tbl["rows"]) == 3
          and sess_tbl["columns"][:4] == ["session_id", "started_local", "source", "project"]
          and "source" in sess_det["columns"]
          and sess_det["rows"][0][sess_det["columns"].index("source")] == "Gemini CLI",
          (ov_src, sess_tbl["columns"][:5], sess_det))

    # Filtering Totals by source=antigravity matches report --source antigravity
    ov_agy = serve.run_panel(db_all, cfg, {"d": ["Overview"], "p": ["Totals"], "source": ["antigravity"]})
    agy_row = dict(zip(ov_agy["columns"], ov_agy["rows"][0]))
    check("source=antigravity filters Totals tokens to Antigravity session only",
          agy_row["sessions"] == 1 and agy_row["input"] == 670 and agy_row["output"] == 155 and agy_row["cache_read"] == 350, agy_row)

    # Compare side filtering by source
    cmp_cl = serve.run_panel(db_all, cfg, {"d": ["Compare"], "p": ["Totals"], "source": ["claude"]})
    cmp_gem = serve.run_panel(db_all, cfg, {"d": ["Compare"], "p": ["Totals"], "source": ["gemini"]})
    check("Compare/Totals filters cleanly by source",
          cmp_cl["rows"][0][cmp_cl["columns"].index("sessions")] == 3
          and cmp_gem["rows"][0][cmp_gem["columns"].index("sessions")] == 2, (cmp_cl, cmp_gem))

    # Explore 3D across x=source, y=work_group
    e3d = serve.run_explore3d(db_all, cfg, {"x": ["source"], "y": ["work_group"], "limit": ["10"]})
    check("Explore 3D source dimension reconciles tokens without double counting",
          set(e3d["x_labels"]) == {"Claude Code", "Gemini CLI", "Antigravity"}
          and e3d["total_tokens"] == tot_map["tokens"]
          and sum(c[2] for c in e3d["cells"]) == tot_map["tokens"], e3d)

    # Full-reimport hint recognizes run_command / run_shell_command without bash_cmd
    conn_all.execute("UPDATE tool_calls SET bash_cmd = NULL WHERE name IN ('run_command', 'run_shell_command')")
    conn_all.commit()
    conn_all.close()
    imp_hint = run("import")
    check("--full hint appears when Gemini or Antigravity shell calls lack bash_cmd",
          "--full" in imp_hint.stdout, (imp_hint.stdout, imp_hint.stderr))

finally:
    shutil.rmtree(tmp)
fixtures.finish()
