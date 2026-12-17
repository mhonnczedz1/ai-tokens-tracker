#!/usr/bin/env python3
"""Checks the tracker import against a synthetic transcript tree.

Run from the repo root: python3 -I tracker/tests/test_ingest.py
"""
import os
import shutil
import sys
import tempfile

here = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [here, os.path.join(here, "..", "src")]
import fixtures
import ingest
from fixtures import check

tmp = tempfile.mkdtemp()
try:
    src = os.path.join(tmp, "projects")
    exp = fixtures.build(src)
    A = exp["A"]
    conn = ingest.connect(os.path.join(tmp, "t.db"))
    counts = ingest.run(conn, src)
    q = lambda sql, *a: conn.execute(sql, a).fetchall()
    one = lambda sql, *a: conn.execute(sql, a).fetchone()[0]

    check("7 transcript files imported, lines and skipped counted",
          counts["files_new"] == 7 and counts["lines"] == exp["lines"] and counts["skipped"] == exp["skipped"], counts)
    check("streamed message counted once", one("SELECT COUNT(*) FROM messages WHERE message_id='msg_1'") == 1)
    check("streamed message keeps usage once, tool call from its last line",
          q("SELECT input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, cache_write_5m, cache_write_1h"
            " FROM messages WHERE message_id='msg_1'") == [(100, 50, 1000, 200, 150, 50)]
          and q("SELECT message_id, file_path FROM tool_calls WHERE tool_use_id='tu_read'") == [("msg_1", "/work/demo/a.py")])
    check("token totals match", q("SELECT SUM(input_tokens), SUM(output_tokens), SUM(cache_read_tokens), SUM(cache_write_tokens)"
                                  " FROM messages WHERE session_id='sessA'")
          == [(A["input"], A["output"], A["cache_read"], A["cache_write"])])
    check("message count excludes synthetic", one("SELECT COUNT(*) FROM messages WHERE session_id='sessA'") == A["messages"]
          and one("SELECT COUNT(*) FROM messages WHERE model='<synthetic>'") == 0)
    check("mcp server/tool split, including malformed name",
          q("SELECT mcp_server, mcp_tool FROM tool_calls WHERE kind='mcp' ORDER BY mcp_server")
          == [("demo_server", "search"), ("solo", "")])
    check("skill uses via tool and via slash",
          q("SELECT skill, via FROM skill_uses ORDER BY skill") == [("demo-cmd", "slash"), ("demo-skill", "tool")])
    check("bash head and agent tool call", q("SELECT bash_head FROM tool_calls WHERE tool_use_id='tu_bash'") == [("pytest",)]
          and q("SELECT kind, subagent_type FROM tool_calls WHERE tool_use_id='tu_agent'") == [("agent", "explorer")])
    check("subagent rows carry parent session and agent id",
          q("SELECT session_id, agent_id, is_sidechain FROM messages WHERE message_id='msg_sub1'") == [("sessA", "x1", 1)]
          and q("SELECT session_id, agent_id FROM tool_calls WHERE tool_use_id='tu_sub_read'") == [("sessA", "x1")]
          and q("SELECT session_id, agent_id FROM messages WHERE message_id='msg_wf1'") == [("sessA", "w1")])
    check("agents table from meta.json",
          q("SELECT agent_id, session_id, parent_tool_use_id, agent_type FROM agents ORDER BY agent_id")
          == [("w1", "sessA", "tu_wf", "worker"), ("x1", "sessA", "tu_agent", "explorer")])
    check("forked copy counted once, attributed to the main file",
          q("SELECT COUNT(*), MIN(src) FROM messages WHERE message_id='msg_1'")[0][1].endswith("sessA.jsonl")
          and one("SELECT COUNT(*) FROM activity WHERE src LIKE '%agent-x1.jsonl' AND ts < ?", fixtures.T0 + 30) == 0)
    check("non-transcripts ignored",
          one("SELECT COUNT(*) FROM messages WHERE message_id='msg_bad'") == 0
          and one("SELECT COUNT(*) FROM files WHERE path LIKE '%journal%' OR path LIKE '%log.jsonl' OR path LIKE '%MEMORY%'") == 0)
    check("tool_result sets result_ts and is_error",
          q("SELECT result_ts - ?, is_error FROM tool_calls WHERE tool_use_id='tu_mcp'", fixtures.T0) == [(50.0, 1)]
          and q("SELECT result_ts - ?, is_error FROM tool_calls WHERE tool_use_id='tu_read'", fixtures.T0) == [(30.0, 0)]
          and q("SELECT result_ts, is_error FROM tool_calls WHERE tool_use_id='tu_bash'") == [(None, None)])
    check("prompts counted: human origin and slash fallback, not task-notification or sidechain",
          one("SELECT n_prompts FROM sessions WHERE session_id='sessA'") == A["prompts"])
    proj = dict(q("SELECT session_id, project FROM sessions"))
    check("project mapping: A, B folded worktree, C none",
          proj == {"sessA": "/work/demo", "sessB": "/work/demo", "sessC": None, "sessD": "/work/extra"}, proj)
    check("context items stored without content",
          q("SELECT kind, COUNT(*) FROM context_items GROUP BY kind ORDER BY kind")
          == [("instructions", 1), ("listing", 3), ("skill", 3), ("tool", 2)]
          and one("SELECT chars FROM context_items WHERE kind='instructions'") == 40)
    check("listing rows hold name, hash, and size only",
          q("SELECT name, length(sha1), chars > 0 FROM context_items WHERE kind='listing' ORDER BY name")
          == [("deferred_tools_delta", 40, 1), ("skill_listing", 40, 1), ("skill_listing", 40, 1)])
    check("skipped lines counted by type",
          dict(counts["skipped_types"]) == {"mystery-type": 1, "?": 1, "assistant": 1, "attachment": 1}, counts["skipped_types"])
    check("prompt-like lines without origin are not prompts",
          one("SELECT n_prompts FROM sessions WHERE session_id='sessD'") == exp["D"]["prompts"])
    check("bash head skips env assignments and sudo, uses basename",
          [r[0] for r in q("SELECT bash_head FROM tool_calls WHERE name='Bash' AND session_id='sessD' ORDER BY tool_use_id")]
          == exp["D"]["bash_heads"] and "hunter2" not in "\n".join(conn.iterdump()))
    check("odd shapes: no-id tool_use skipped, non-string path and skill become NULL",
          one("SELECT COUNT(*) FROM tool_calls WHERE session_id='sessD'") == 4
          and q("SELECT file_path FROM tool_calls WHERE tool_use_id='tu_d_badpath'") == [(None,)]
          and q("SELECT skill FROM tool_calls WHERE tool_use_id='tu_d_badskill'") == [(None,)]
          and one("SELECT COUNT(*) FROM skill_uses WHERE session_id='sessD'") == 0)
    check("bad usage skips the whole line, no half-written message",
          one("SELECT COUNT(*) FROM messages WHERE message_id='msg_d2'") == 0
          and one("SELECT COUNT(*) FROM activity WHERE session_id='sessD' AND ts=?", fixtures.TD + 11) == 0)
    check("effort and attributionMcpTool fields stored",
          q("SELECT effort, attr_mcp_tool FROM messages WHERE message_id='msg_d3'") == [("high", "demo_tool")])
    check("copied attachment in subagent file does not duplicate context items",
          one("SELECT COUNT(*) FROM context_items WHERE name='d-skill'") == 1)
    check("meta.json read later when agents has no row",
          one("SELECT COUNT(*) FROM agents WHERE agent_id='d1'") == 0 and
          (open(os.path.join(src, "-work-extra", "sessD", "subagents", "agent-d1.meta.json"), "w").write('{"agentType": "late"}') and
           ingest.run(conn, src) and one("SELECT agent_type FROM agents WHERE agent_id='d1'") == "late"))
    check("secret text absent from the database", fixtures.SECRET not in "\n".join(conn.iterdump()))

    # 1.6 incremental behavior
    def totals(c):
        return [c.execute("SELECT %s FROM %s ORDER BY %s" % x).fetchall() for x in (
            ("message_id, input_tokens, output_tokens, cache_read_tokens, ts", "messages", "1"),
            ("tool_use_id, result_ts, is_error", "tool_calls", "1"),
            ("skill, via", "skill_uses", "1, 2"),
            ("session_id, ts, kind", "activity", "1, 2, 3"),
            ("session_id, project, started_at, ended_at, n_prompts", "sessions", "1"))]

    full = totals(conn)
    before = conn.total_changes
    again = ingest.run(conn, src)
    check("second import with no changes writes 0 rows", conn.total_changes == before and again["lines"] == 0, again)

    inc_src = os.path.join(tmp, "inc")
    exp2 = fixtures.build(inc_src)
    path = os.path.join(inc_src, "-work-demo", "sessA.jsonl")
    data = open(path, "rb").read()
    half = data.rfind(b"\n", 0, len(data) // 2) + 1
    open(path, "wb").write(data[:half])
    c2 = ingest.connect(os.path.join(tmp, "inc.db"))
    ingest.run(c2, inc_src)
    open(path, "ab").write(data[half:])
    ingest.run(c2, inc_src)
    check("half then rest equals a fresh full import", totals(c2) == full)

    # partial last line is not consumed until completed, then counted once
    cut = data.rfind(b"\n", 0, len(data) - 40)  # inside the last-but-some line
    open(path, "wb").write(data[:cut + 10])  # ends mid-line
    c3 = ingest.connect(os.path.join(tmp, "partial.db"))
    ingest.run(c3, inc_src)
    off = c3.execute("SELECT offset FROM files WHERE path=?", (path,)).fetchone()[0]
    check("partial last line not consumed", off == cut + 1, (off, cut))
    open(path, "wb").write(data)
    r = ingest.run(c3, inc_src)
    check("partial line counted once after completion", totals(c3) == full and r["files_grown"] == 1, r)

    # shrunk file is re-read without duplicates
    open(path, "wb").write(data[:half])
    r = ingest.run(c3, inc_src)
    c4 = ingest.connect(os.path.join(tmp, "shrunk.db"))
    ingest.run(c4, inc_src)
    check("shrunk file re-read without duplicates", r["files_rewritten"] == 1 and totals(c3) == totals(c4), r)
    open(path, "wb").write(data)
    ingest.run(c3, inc_src)
    check("regrown after shrink equals full import", totals(c3) == full)

    # --full re-reads everything, idempotent
    ingest.run(c3, inc_src, full=True)
    check("--full is idempotent", totals(c3) == full)

    # deleted file keeps its rows, gets missing = 1
    n = c3.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    os.remove(path)
    r = ingest.run(c3, inc_src)
    check("deleted file keeps rows and is marked missing",
          r["files_missing"] == 1 and c3.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == n
          and c3.execute("SELECT missing FROM files WHERE path=?", (path,)).fetchone() == (1,))

    # Version 3 facts: thinking tokens, Bash subcommands, listing sizes.
    from fixtures import Writer, text, use, usage
    r3 = os.path.join(tmp, "v3")
    w = Writer(fixtures.T0, "sessT", "/work/t")
    w.user(1, "go", origin={"kind": "human"})
    for t, th in ((2, 0), (3, 40), (4, 12)):  # one response over three lines: the largest value wins
        w.asst(t, "mt1", [text()], usage(1, 50, think=th))
    w.asst(5, "mt2", [text()], usage(1, 5))  # no line carries the field: NULL
    w.asst(6, "mt3", [text()], usage(1, 5))  # the field appears on a later line only
    w.asst(7, "mt3", [text()], usage(1, 5, think=3))
    w.asst(8, "mt4", [use("tb1", "Bash", command='git commit -m "%s"' % fixtures.SECRET)], usage(1, 5))
    w.asst(9, "mt5", [use("tb2", "Bash", command="cd a")], usage(1, 5))
    w.line("attachment", 9, attachment={"type": "mcp_instructions_delta", "text": fixtures.SECRET})
    w.save(os.path.join(r3, "-work-t", "sessT.jsonl"))
    c3 = ingest.connect(os.path.join(tmp, "v3.db"))
    ingest.run(c3, r3)
    th = dict(c3.execute("SELECT message_id, thinking_tokens FROM messages").fetchall())
    check("thinking tokens: max of the streamed lines, NULL when absent, later line fills NULL",
          th == {"mt1": 40, "mt2": None, "mt3": 3, "mt4": None, "mt5": None}, th)
    check("Bash call stores the subcommand, not the message",
          c3.execute("SELECT bash_cmd FROM tool_calls WHERE tool_use_id='tb1'").fetchone() == ("git commit",)
          and c3.execute("SELECT bash_cmd, bash_head FROM tool_calls WHERE tool_use_id='tb2'").fetchone() == ("cd", "cd"))
    check("mcp_instructions_delta is a listing row with size and no text",
          c3.execute("SELECT name, chars > 0 FROM context_items WHERE kind='listing'").fetchall() == [("mcp_instructions_delta", 1)])
    check("privacy: synthetic message, prompt, and attachment text never reach the database",
          fixtures.SECRET not in "\n".join(c3.iterdump()))
    cases = [("cd /x && git status", "git status"), ("git -C /x diff", "git diff"), ("git frobnicate", "git"),
             ("npm run build", "npm run"), ("FOO=1 pytest -q", "pytest"), ("python3 -m pytest -q", "python3 -m pytest"),
             ("cd a; ./run.sh x", "run.sh"), ("cd a", "cd"), ("ls | grep x", "ls"), ("git commit -m \"%s\"" % fixtures.SECRET, "git commit"),
             ("git -c a=b -C d log --oneline", "git log"), ("python -m http.server", "python"), ("python3 -m mypy x", "python3 -m mypy"),
             ("sudo npm ci", "npm ci"), ("export A=1 && source x && make test", "make test"), ("echo $(cat x)", "echo"), ("", None)]
    bad = [(c, ingest.bash_cmd(c), want) for c, want in cases if ingest.bash_cmd(c) != want]
    check("bash_cmd case table (%d cases)" % len(cases), not bad, bad)
finally:
    shutil.rmtree(tmp)
fixtures.finish()
