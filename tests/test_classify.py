#!/usr/bin/env python3
"""Checks setup snapshots, work type classification, the Skills filter, and the version 1 to 2 upgrade.

Run from the repo root: python3 -I tests/test_classify.py
"""
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile

here = os.path.dirname(os.path.abspath(__file__))
src_dir = os.path.join(here, "..", "src")
sys.path[:0] = [here, src_dir]
import fixtures
import ingest
import queries
import serve
from fixtures import T0, Writer, check, text, use, usage

H = {"origin": {"kind": "human"}}


def session(sid, listing, base=T0):
    """One session, one turn per 100 s: plan edit, test edit, code edit, docs edit, slash skill, shell, research,
    chat, built-in slash command, Skill tool call, read plus MCP call, read plus Bash, a file whose name ends in test-like text."""
    w = Writer(base, sid, "/work/cls")
    w.line("attachment", 0, attachment={"type": "skill_listing", "names": listing})
    w.line("attachment", 0, attachment={"type": "instructions", "files": [{"path": "/work/cls/CLAUDE.md", "content": "rules"}]})
    w.asst(50, "pre" + sid, [text()], usage(7, 3))  # a response before the first human prompt
    w.line("attachment", 0, attachment={"type": "deferred_tools_delta", "addedNames": ["mcp__srv_a__find", "mcp__srv_a__get", "mcp__srv_b__x"]})
    n = [0]

    def turn(prompt, blocks=(), **kw):
        t = 100 * (n[0] + 1)
        n[0] += 1
        if isinstance(prompt, str) and not prompt.startswith("<"):
            w.user(t, prompt, **H)
        else:
            w.user(t, prompt)  # slash command lines have no origin field
        if blocks:
            w.asst(t + 1, "m%s_%d" % (sid, n[0]), list(blocks), usage(10, 5))
            w.results(t + 2, *[b["id"] for b in blocks])
        else:
            w.asst(t + 1, "m%s_%d" % (sid, n[0]), [text()], usage(10, 5))

    use = lambda i, name, **kw: fixtures.use(i + sid, name, **kw)  # tool_use ids are unique across sessions
    edit = lambda i, p: use(i, "Edit", file_path=p)
    turn("one", [edit("e1", "/work/cls/docs/plan-v1.md")])
    turn("two", [edit("e2", "/work/cls/tests/test_a.py")])
    turn("three", [edit("e3", "/work/cls/src/a.py")])
    turn("four", [edit("e4", "/work/cls/README.md")])
    turn("<command-name>/demo-review</command-name>")
    turn("six", [use("b1", "Bash", command="git status")])
    turn("seven", [use("r1", "Read", file_path="/work/cls/src/a.py"), use("r2", "Grep", pattern="x")])
    turn("eight")
    turn("<command-name>/clear</command-name>")
    turn("ten", [use("s1", "Skill", skill="demo-plan")])
    turn("eleven", [use("r3", "Read", file_path="/work/cls/a.py"), use("m1", "mcp__srv_a__find")])
    turn("twelve", [use("r4", "Read", file_path="/work/cls/a.py"), use("b2", "Bash", command="ls")])
    turn("thirteen", [edit("e5", "/work/cls/latest_x.py")])  # "test_*" must not match "latest_x.py"
    return w


EXPECT = ["plan writing", "test writing", "code writing", "docs", "review", "shell and ops", "research", "other",
          "other", "plan writing", "MCP calls", "shell and ops", "code writing"]

tmp = tempfile.mkdtemp()
try:
    root = os.path.join(tmp, "projects")
    d = os.path.join(root, "-work-cls")
    p = session("sessP", ["demo-plan", "demo-review"])
    p.line("attachment", 5, attachment={"type": "skill_listing", "names": ["late-skill"]})  # second listing (resumed)
    p.save(os.path.join(d, "sessP.jsonl"))
    session("sessQ", ["demo-plan", "demo-review"], base=T0 + 5000).save(os.path.join(d, "sessQ.jsonl"))  # later, one skill fewer

    env = dict(os.environ, TRACKER_DB=os.path.join(tmp, "t.db"), TRACKER_SOURCE=root,
               TRACKER_WORK_TYPES=os.path.join(tmp, "rules.toml"))  # absent file: shipped rules
    run = lambda *a: subprocess.run([sys.executable, os.path.join(src_dir, "tracker.py"), *a], capture_output=True, text=True, env=env)
    db = env["TRACKER_DB"]

    r_ = Writer(T0 + 9000, "sessR", "/work/cls")
    r_.asst(1, "mR1", [text()], usage(7, 3))  # a session with no human prompt at all
    r_.save(os.path.join(d, "sessR.jsonl"))

    # Upgrade: databases left by older versions keep their rows and gain the new tables and columns.
    V3_VIEWS, V3_TABLES = ("step_tokens",), ("step_work", "work_activities")
    V2_VIEWS, V2_TABLES = ("setup_changes", "setup_items", "skill_uses_shown"), ("session_setup", "turn_work")

    def old_db(path, version, half_done=False):
        """A database as an older release left it: imported with today's code, then the newer parts removed."""
        c = ingest.connect(path)
        ingest.run(c, root)
        if version <= 2:
            for v in V3_VIEWS + (V2_VIEWS if version == 1 else ()):
                c.execute("DROP VIEW " + v)
            for tb in V3_TABLES + (V2_TABLES if version == 1 else ()):
                c.execute("DROP TABLE " + tb)
            c.execute("ALTER TABLE tool_calls DROP COLUMN bash_cmd")
            if not half_done:
                c.execute("ALTER TABLE messages DROP COLUMN thinking_tokens")
        if version <= 3:
            c.execute("ALTER TABLE sessions DROP COLUMN source")
        c.execute("PRAGMA user_version = %d" % version)
        c.commit()
        c.close()
    pv1 = os.path.join(tmp, "v1.db")
    old_db(pv1, 1)
    old = sqlite3.connect(pv1)
    n_msgs = old.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    check("setup: version 1 database before upgrade", old.execute("PRAGMA user_version").fetchone()[0] == 1 and n_msgs > 0)
    old.close()
    conn = ingest.connect(pv1)
    check("version 1 database upgrades in place, rows kept",
          conn.execute("PRAGMA user_version").fetchone()[0] == 4 and conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == n_msgs
          and conn.execute("SELECT COUNT(*) FROM session_setup").fetchone()[0] == 0
          and conn.execute("SELECT COUNT(*) FROM messages WHERE thinking_tokens IS NOT NULL").fetchone()[0] == 0
          and conn.execute("SELECT COUNT(*) FROM tool_calls WHERE bash_cmd IS NOT NULL").fetchone()[0] == 0
          and conn.execute("SELECT COUNT(*) FROM sessions WHERE source = 'claude'").fetchone()[0] == 3
          and conn.execute("SELECT COUNT(*) FROM step_work").fetchone()[0] == 0 and conn.execute("SELECT COUNT(*) FROM step_tokens").fetchone()[0] == 0)
    conn.close()
    for label, half in (("version 2", False), ("version 2 with thinking_tokens already added (half-done)", True)):
        p2 = os.path.join(tmp, "v2%s.db" % half)
        old_db(p2, 2, half)
        c = sqlite3.connect(p2)
        keep = c.execute("SELECT COUNT(*) FROM messages").fetchone()[0], c.execute("SELECT COUNT(*) FROM tool_calls").fetchone()[0]
        c.close()
        c = ingest.connect(p2)
        cols = lambda tb: [r[1] for r in c.execute("PRAGMA table_info(%s)" % tb)]
        check(label + " database upgrades in place, rows kept, new columns NULL",
              c.execute("PRAGMA user_version").fetchone()[0] == 4 and keep == (c.execute("SELECT COUNT(*) FROM messages").fetchone()[0],
              c.execute("SELECT COUNT(*) FROM tool_calls").fetchone()[0]) and cols("messages")[-1] == "thinking_tokens"
              and cols("tool_calls")[-1] == "bash_cmd" and cols("sessions")[-1] == "source"
              and c.execute("SELECT COUNT(*) FROM sessions WHERE source = 'claude'").fetchone()[0] == 3
              and c.execute("SELECT COUNT(*) FROM tool_calls WHERE bash_cmd IS NOT NULL").fetchone()[0] == 0
              and c.execute("SELECT COUNT(*) FROM session_setup").fetchone()[0] == 0, (keep, cols("messages")[-2:]))
        c.close()
    pv3 = os.path.join(tmp, "v3.db")
    old_db(pv3, 3)
    c = ingest.connect(pv3)
    check("version 3 database upgrades in place, backfills source to claude",
          c.execute("PRAGMA user_version").fetchone()[0] == 4
          and c.execute("SELECT COUNT(*) FROM sessions WHERE source = 'claude'").fetchone()[0] == 3
          and c.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == n_msgs)
    c.close()
    r = run("import")
    check("import after upgrade derives setups and classifies old data", r.returncode == 0, r.stderr)
    conn = sqlite3.connect(db)
    conn.row_factory = None
    one = lambda s, *a: conn.execute(s, a).fetchone()[0]

    types = lambda sid: [r[0] for r in conn.execute("SELECT work_type FROM turn_work WHERE session_id=? ORDER BY turn_start", (sid,))]
    check("fixture turns land in the expected types", types("sessP") == EXPECT, types("sessP"))
    check("every session has one setup row", one("SELECT COUNT(*) FROM session_setup") == 3)
    check("several listings give the union of skills", one("SELECT n_skills FROM session_setup WHERE session_id='sessP'") == 3)
    check("MCP servers are counted by server", one("SELECT n_mcp FROM session_setup WHERE session_id='sessP'") == 2)
    ids = [r[0] for r in conn.execute("SELECT setup_id FROM session_setup ORDER BY session_id")]
    check("different skill lists give different setup ids", ids[0] != ids[1])
    ch = conn.execute("SELECT session_id, added, removed, also_changed FROM setup_changes").fetchall()
    check("setup_changes lists items added and removed",
          len(ch) == 1 and ch[0][0] == "sessQ" and ch[0][1] is None and ch[0][2] == "skill: late-skill", ch)  # sessR has no prompts: no spurious change

    # Skills panel and report: built-in slash commands are not skills, listed ones and Skill tool calls are.
    shown = conn.execute("SELECT skill, via FROM skill_uses_shown WHERE session_id='sessP' ORDER BY skill").fetchall()
    check("built-in slash command is filtered, listed slash and Skill call kept", shown == [("demo-plan", "tool"), ("demo-review", "slash")], shown)
    check("raw skill_uses rows are kept", one("SELECT COUNT(*) FROM skill_uses WHERE skill='clear'") == 2)
    skills = dict((r[0], tuple(r[1:])) for r in queries.report(conn)[5][2]) if queries.report(conn)[5][0] == "Skills" else {}
    check("report Skills section hides built-ins", "clear" not in skills and skills.get("demo-review") == (0, 2) and skills.get("demo-plan") == (2, 0), skills)
    check("report skill use totals use the same filter", sum(r[11] for r in queries.report(conn)[0][2]) == 4)

    # Median aggregate for the Setups dashboard.
    m = serve.query(db, "SELECT median(x) FROM (SELECT 1 AS x UNION ALL SELECT 2 UNION ALL SELECT 10 UNION ALL SELECT 20)")["rows"][0][0]
    m3 = serve.query(db, "SELECT median(x) FROM (SELECT 3 AS x UNION ALL SELECT 1 UNION ALL SELECT 9)")["rows"][0][0]
    check("median() aggregate", (m, m3) == (6.0, 3), (m, m3))
    os.environ["TRACKER_DASHBOARDS"] = os.path.join(tmp, "none.toml")
    cfg = serve.load_config()
    for name in ("Setups", "Work types"):
        res = [serve.run_panel(db, cfg, {"d": [name], "p": [pn["title"]]}) for pn in next(x for x in cfg["dashboards"] if x["name"] == name)["panels"]]
        check(name + " panels run", all(r["rows"] for r in res), [len(r["rows"]) for r in res])
    wt = serve.run_panel(db, cfg, {"d": ["Work types"], "p": ["Time and tokens per work type"]})
    got = {r[0]: r[1] for r in wt["rows"]}
    check("Work types panel counts turns per type", got["other"] == 4 and got["docs"] == 2 and got["plan writing"] == 4
          and got["MCP calls"] == 2 and got["shell and ops"] == 4 and got["code writing"] == 4 and got["research"] == 2, got)
    check("Work types last row is (outside turns)", wt["rows"][-1][0] == "(outside turns)" and wt["rows"][-1][1] == 0, wt["rows"][-1])
    sums = [sum(r[i] for r in wt["rows"]) for i in (3, 4, 5, 6)]
    want = conn.execute("SELECT SUM(input_tokens), SUM(output_tokens), SUM(cache_read_tokens), SUM(cache_write_tokens) FROM messages"
                        " WHERE session_id IN (SELECT session_id FROM sessions WHERE project IS NOT NULL)").fetchone()
    check("Work types columns with the outside row equal the filtered sessions' totals", sums == list(want) and wt["rows"][-1][4] == 9, (sums, want, wt["rows"][-1]))

    # Re-running is stable; a changed rule file reclassifies old turns; unknown keys are a clear error.
    before = conn.execute("SELECT * FROM turn_work ORDER BY 1, 2").fetchall()
    r = run("classify")
    after = conn.execute("SELECT * FROM turn_work ORDER BY 1, 2").fetchall()
    check("classify re-runs without duplicates", r.returncode == 0 and re.search(r"classified 26 turns, \d+ steps", r.stdout) and after == before, r.stdout + r.stderr)
    rules = env["TRACKER_WORK_TYPES"]
    open(rules, "w").write('[[types]]\nname = "py work"\npaths = ["*.py"]\n[[types]]\nname = "any edit"\ntools = ["Edit"]\n')
    r = run("classify")
    check("changed rule file reclassifies old turns", r.returncode == 0 and types("sessP")[:5] == ["any edit", "py work", "py work", "any edit", "other"], types("sessP"))
    open(rules, "w").write('[[types]]\nname = "shell only"\nonly_tools = ["Bash"]\n')
    r = run("report")  # not classify: import notices the rules hash changed
    check("import reclassifies when the rule file changed", r.returncode == 0 and set(types("sessP")) == {"shell only", "other"} and types("sessP")[5] == "shell only", types("sessP"))
    keep = conn.execute("SELECT * FROM turn_work ORDER BY 1, 2").fetchall()
    open(rules, "w").write('[[types]]\nname = "oops"\npaths = ["*.py"]\nextension = ["py"]\n')
    r = run("classify")
    check("unknown rule key is a clear error naming the rule", r.returncode == 1 and 'work type rule "oops"' in r.stderr and 'unknown key "extension"' in r.stderr, r.stderr)
    check("bad rules leave existing classification alone", conn.execute("SELECT * FROM turn_work ORDER BY 1, 2").fetchall() == keep)
    open(rules, "w").write('[[types]]\nname = "empty"\n')
    check("rule without conditions is an error", 'lists no conditions' in run("classify").stderr)
    os.remove(rules)
    run("classify")

    # A rules error still prints the import counts and says the import was saved.
    open(rules, "w").write('[[types]]\nname = "oops"\nfoo = ["x"]\n')
    r = run("import")
    check("rules error after import prints counts and says it was saved", r.returncode == 1 and "files new" in r.stdout and "import was saved" in r.stderr, (r.stdout, r.stderr))
    os.remove(rules)

    # New turns and a changed listing are picked up by import.
    with open(os.path.join(d, "sessQ.jsonl"), "a") as f:
        extra = Writer(T0 + 5000, "sessQ", "/work/cls")
        extra.user(2000, "new", **H)
        extra.asst(2001, "mQ_new", [use("xq", "Write", file_path="/work/cls/NOTES.md")], usage(1, 1))
        extra.line("attachment", 2002, attachment={"type": "skill_listing", "names": ["added-later"]})
        f.write("\n".join(extra.lines) + "\n")
    r = run("import")
    check("import classifies the new turn", types("sessQ")[-1] == "docs" and len(types("sessQ")) == 14, types("sessQ"))
    check("import recomputes the setup of a changed session", one("SELECT n_skills FROM session_setup WHERE session_id='sessQ'") == 3)

    # Watermark: ingest alone (a crash before derive), or a bad rules file, then a normal import catches up.
    def append(sid, t, mid, path):
        w = Writer(T0 + 5000, sid, "/work/cls")
        w.user(t, "later", **H)
        w.asst(t + 1, mid, [use("x" + mid, "Edit", file_path=path)], usage(1, 1))
        w.line("attachment", t + 2, attachment={"type": "skill_listing", "names": ["wm-skill-" + mid]})
        with open(os.path.join(d, sid + ".jsonl"), "a") as f:
            f.write("\n".join(w.lines) + "\n")
    append("sessQ", 3000, "mq2", "/work/cls/src/b.py")
    raw = ingest.connect(db)
    ingest.run(raw, root)  # simulated crash: imported but not derived or classified
    raw.close()
    check("after a crash before derive the new turn is missing", len(types("sessQ")) == 14)
    run("import")
    check("normal import classifies the turn and rederives the setup after a crash",
          len(types("sessQ")) == 15 and types("sessQ")[-1] == "code writing"
          and one("SELECT n_skills FROM session_setup WHERE session_id='sessQ'") == 4)
    open(rules, "w").write('[[types]]\nname = "oops"\nfoo = ["x"]\n')
    append("sessQ", 4000, "mq3", "/work/cls/src/c.py")
    check("bad rules file fails the command", run("import").returncode == 1 and len(types("sessQ")) == 15)
    os.remove(rules)
    run("import")
    check("reverting to good rules catches up", len(types("sessQ")) == 16 and types("sessQ")[-1] == "code writing")

    # Migrations: atomic, idempotent, safe for concurrent starters.
    import threading
    def v1_db(path):
        c = sqlite3.connect(path)
        c.executescript(ingest.SCHEMA.read_text())
        return c
    p1 = os.path.join(tmp, "leftover.db")
    c = v1_db(p1)
    c.execute("CREATE TABLE session_setup (session_id TEXT PRIMARY KEY, setup_id TEXT, skills_hash TEXT, mcp_hash TEXT, instructions_hash TEXT,"
              " model TEXT, effort TEXT, version TEXT, n_skills INTEGER, n_mcp INTEGER, n_instructions INTEGER, wm REAL)")
    c.commit()
    c.close()
    c = ingest.connect(p1)
    check("a leftover table from a half-done migration still upgrades",
          c.execute("PRAGMA user_version").fetchone()[0] == 4 and c.execute("SELECT COUNT(*) FROM setup_changes").fetchone()[0] == 0)
    c.close()
    pv2 = os.path.join(tmp, "v2.dbtemplate")
    old_db(pv2, 2)
    pv3_tpl = os.path.join(tmp, "v3.dbtemplate")
    old_db(pv3_tpl, 3)
    for label, make in (("fresh", lambda p: None), ("version 1", lambda p: v1_db(p).close()),
                        ("version 2", lambda p: shutil.copy(pv2, p)),
                        ("version 3", lambda p: shutil.copy(pv3_tpl, p))):
        for rnd in range(8):  # one round can pass by luck, so repeat with 8 starters each
            path = os.path.join(tmp, "%s-race%d.db" % (label.replace(" ", ""), rnd))
            make(path)
            results, gate = [], threading.Barrier(8)
            def go():
                try:
                    gate.wait()
                    cc = ingest.connect(path)
                    results.append((cc.execute("PRAGMA user_version").fetchone()[0],
                                    cc.execute("SELECT COUNT(*) FROM sqlite_master WHERE name IN ('session_setup', 'turn_work', 'messages', 'step_work')").fetchone()[0]))
                    cc.close()
                except Exception as e:
                    results.append(repr(e))
            ts = [threading.Thread(target=go) for _ in range(8)]
            [t.start() for t in ts]
            [t.join() for t in ts]
            if results != [(4, 4)] * 8:
                break
        check("8 threads connecting at once to a %s database all succeed, 8 rounds" % label, results == [(4, 4)] * 8 and rnd == 7, results)
finally:
    shutil.rmtree(tmp)
fixtures.finish()
