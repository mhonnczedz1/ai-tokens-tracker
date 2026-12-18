#!/usr/bin/env python3
"""Checks `tracker query` and SCHEMA.md against the synthetic transcript tree.

Run from the repo root: python3 -I tracker/tests/test_query.py
"""
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import redirect_stdout
from urllib.parse import urlencode

here = os.path.dirname(os.path.abspath(__file__))
src_dir = os.path.join(here, "..", "src")
sys.path[:0] = [here, src_dir]
import cli_query
import fixtures
import classify
import ingest
import serve
import setup
from fixtures import check

tmp = tempfile.mkdtemp()
os.environ["TRACKER_DASHBOARDS"] = os.path.join(tmp, "none.toml")  # shipped dashboards only
try:
    src, db = os.path.join(tmp, "projects"), os.path.join(tmp, "t.db")
    fixtures.build(src)
    conn = ingest.connect(db)
    ingest.run(conn, src)
    setup.derive(conn, setup.stale(conn))
    classify.classify(conn, classify.load_rules())
    want_models = conn.execute("SELECT model, COUNT(*) FROM messages GROUP BY model ORDER BY model").fetchall()
    n_messages = sum(n for _, n in want_models)
    conn.close()

    def _try(f):
        try:
            return f()
        except Exception as e:
            return e

    def call(**kw):
        """What the command prints and its exit code, parsed."""
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli_query.main(db, **kw)
        return code, json.loads(out.getvalue())

    code, rows = call(sql="SELECT model, COUNT(*) AS n FROM messages GROUP BY model ORDER BY model")
    check("--sql prints a JSON array of objects", code == 0 and rows == [{"model": m, "n": n} for m, n in want_models], rows)
    code, rows = call(sql="SELECT median(output_tokens) AS m FROM messages")
    check("median aggregate is registered", code == 0 and rows[0]["m"] is not None, rows)
    code, rows = call(sql="{filter} SELECT COUNT(*) AS n FROM f", var=["project=demo"])
    check("{filter} and --var work in --sql", code == 0 and rows[0]["n"] == 2, rows)

    cfg = serve.load_config()
    code, rows = call(panel="Setups/Usage per setup")
    check("Usage per setup has one row per setup and name", code == 0 and len(rows) == 3
          and {(r["kind"], r["name"], r["calls"]) for r in rows} == {("skill", "demo-skill", 1), ("mcp", "demo_server", 1), ("mcp", "solo", 1)}, rows)
    code, rows = call(panel="Skills/Loaded vs used")
    check("Skills Loaded vs used counts sessions", rows == [{"skill": "d-skill", "sessions_loaded": 1, "sessions_used": 0, "used_share": 0.0},
          {"skill": "demo-skill", "sessions_loaded": 1, "sessions_used": 1, "used_share": 1.0}, {"skill": "other-skill", "sessions_loaded": 1, "sessions_used": 0, "used_share": 0.0}], rows)
    code, mc = call(panel="Tools and MCP/Loaded vs used")
    check("MCP Loaded vs used values", mc == [{"server": "demo_server", "sessions_loaded": 1, "sessions_used": 1, "used_share": 1.0, "calls": 1},
                                              {"server": "solo", "sessions_loaded": 1, "sessions_used": 1, "used_share": 1.0, "calls": 1}], mc)
    wc = sqlite3.connect(db)  # uses of items no session listed, plus a repeat use in one session
    wc.execute("INSERT INTO tool_calls(tool_use_id, session_id, ts, name, kind, mcp_server, mcp_tool) VALUES ('g1', 'sessA', 1, 'mcp__ghost__x', 'mcp', 'ghost', 'x')")
    wc.execute("INSERT INTO tool_calls(tool_use_id, session_id, ts, name, kind, mcp_server, mcp_tool) VALUES ('g2', 'sessA', 2, 'mcp__demo_server__s', 'mcp', 'demo_server', 's')")
    wc.execute("INSERT INTO skill_uses(session_id, ts, skill, via) VALUES ('sessA', 1, 'ghost-skill', 'tool')")
    wc.execute("INSERT INTO skill_uses(session_id, ts, skill, via) VALUES ('sessA', 2, 'demo-skill', 'tool')")
    wc.commit()
    wc.close()
    _, mc2 = call(panel="Tools and MCP/Loaded vs used")
    check("unlisted servers are excluded and repeat calls add to calls only", [(r["server"], r["sessions_loaded"], r["sessions_used"], r["calls"]) for r in mc2]
          == [("demo_server", 1, 1, 2), ("solo", 1, 1, 1)], mc2)
    _, sk2 = call(panel="Skills/Loaded vs used")
    check("unlisted skills are excluded and repeat uses count one session", [(r["skill"], r["sessions_loaded"], r["sessions_used"]) for r in sk2]
          == [("d-skill", 1, 0), ("demo-skill", 1, 1), ("other-skill", 1, 0)], sk2)
    _, su = call(panel="Skills/Skill uses")
    check("the unlisted skill still shows in Skill uses", "ghost-skill" in {r["skill"] for r in su}, su)
    bad = []
    for d in cfg["dashboards"]:
        for p in d["panels"]:
            for var in ([], ["project=/work/demo", "model=demo-model-a", "idle=1800"]):
                code, rows = call(panel=d["name"] + "/" + p["title"], var=var)
                qs = {"d": [d["name"]], "p": [p["title"]]}
                qs.update({v.split("=")[0]: [v.split("=")[1]] for v in var})
                want = serve.run_panel(db, cfg, qs)
                if code != 0 or rows != cli_query.rows(want):
                    bad.append((d["name"], p["title"], var))
    check("every panel equals the /api/panel result", not bad, bad[:1])

    code, listed = call(list_panels=True)
    shipped = [d["name"] + "/" + p["title"] for d in cfg["dashboards"] for p in d["panels"]]
    check("--list lists every shipped panel", code == 0 and [e["panel"] for e in listed] == shipped, listed)
    check("--list names variables", {"project", "since"} <= set(next(e for e in listed if e["panel"] == "Skills/Loaded vs used")["vars"]))

    for name, s in [("DELETE", "DELETE FROM messages"), ("INSERT", "INSERT INTO files(path) VALUES ('x')"),
                    ("ATTACH", "ATTACH DATABASE ':memory:' AS x"), ("PRAGMA write", "PRAGMA user_version = 7"),
                    ("two statements", "SELECT 1; SELECT 2"), ("DROP", "DROP TABLE messages")]:
        code, r = call(sql=s)
        check("rejects " + name, code == 1 and isinstance(r.get("error"), str), (code, r))
    code, n = call(sql="SELECT COUNT(*) AS n FROM messages")
    check("database unchanged after rejected statements", n[0]["n"] == n_messages)

    code, r = call(panel="Nope/Totals")
    check("unknown dashboard lists valid ids", code == 1 and "unknown panel" in r["error"] and "Overview/Totals" in r["error"], r)
    code, r = call(panel="Overview/Nope")
    check("unknown panel lists valid ids", code == 1 and "unknown panel" in r["error"] and "Overview/Totals" in r["error"], r)
    slash = {"vars": cfg["vars"], "dashboards": [{"name": "A/B", "panels": [{"title": "C", "sql": "SELECT 7 AS x"}]},
                                                 {"name": "A", "panels": [{"title": "B/C", "sql": "SELECT 8 AS x"}, {"title": "D", "sql": "SELECT 1"}]}]}
    check("dashboard names with a slash resolve", cli_query.prepare(slash, panel="A/B/C")[1:] in (("A/B", "C"), ("A", "B/C"))
          and cli_query.prepare(slash, panel="A/D")[1:] == ("A", "D"))
    code, r = call(sql="")
    check("empty --sql is an error", code == 1 and "empty" in r["error"], r)
    code, r = call(panel="Overview/Totals", var=["nope=1"])
    check("unknown variable lists valid ones", code == 1 and "project" in r["error"], r)
    code, r = call(panel="Overview/Totals", var=["project"])
    check("variable without = is an error", code == 1 and "error" in r, r)
    code, r = call(panel="Overview/Totals", sql="SELECT 1")
    check("exactly one mode is required", code == 1 and "error" in r, r)
    code, r = call(sql="SELECT 1 AS x", var=["since=" + "9" * 30])
    check("huge since is an error naming the allowed form", code == 1 and "since must be" in r["error"], r)
    for var, ok in (("since=7d", True), ("since=7", True), ("since=all", True), ("since=-5", False), ("since=7dd", False),
                    ("idle=abc", False), ("idle=1.5", False), ("idle=-1", False), ("idle=all", False), ("idle=600", True)):
        code, r = call(sql="SELECT :since AS since, :idle AS idle", var=[var])
        check("--var %s %s" % (var, "accepted" if ok else "rejected"), (code == 0) == ok and (ok or var.split("=")[0] + " must be" in r["error"]), r)
    code, r = call(sql="SELECT :since AS since", var=["since=7d"])
    code7, r7 = call(sql="SELECT :since AS since", var=["since=7"])
    check("since=7d means 7", r == r7 == [{"since": 7}], r)
    code, r = call(sql="SELECT :idle AS idle", var=["idle=100", "idle=200"])
    check("repeated --var: last wins", r == [{"idle": 200}], r)
    check("/api/panel path validates too", all(isinstance(_try(lambda: serve.run_panel(db, cfg, {"d": ["Overview"], "p": ["Totals"], "since": [v]})), ValueError)
                                                for v in ("-5", "abc", "1.5")))
    _, r = call(sql="SELECT x'00ff' AS b, 1e999 AS big, -1e999 AS small, 'ok' AS t")
    check("BLOB becomes hex and inf becomes null", r == [{"b": "00ff", "big": None, "small": None, "t": "ok"}], r)

    # Full command line: stdout is JSON only, import counts stay off it.
    env = dict(os.environ, TRACKER_DB=db, TRACKER_SOURCE=src)
    cmd = [sys.executable, "-I", os.path.join(src_dir, "tracker.py")]
    for extra in ([], ["--no-import"]):
        p = subprocess.run(cmd + ["query", "--sql", "SELECT 1 AS one"] + extra, env=env, capture_output=True, text=True)
        check("CLI stdout is only JSON %s" % extra, p.returncode == 0 and json.loads(p.stdout) == [{"one": 1}], (p.stdout, p.stderr))
    p = subprocess.run(cmd + ["query", "--sql", "DELETE FROM messages"], env=env, capture_output=True, text=True)
    check("CLI error exits 1 with JSON", p.returncode == 1 and "error" in json.loads(p.stdout), p.stdout)
    # Argument mistakes fail before the import: no database is created and a bad source is never read.
    env2 = dict(env, TRACKER_DB=os.path.join(tmp, "never.db"), TRACKER_SOURCE=os.path.join(tmp, "not-a-dir"))
    for argv in (["query"], ["query", "--sql", "SELECT 1", "--list"], ["query", "--panel", "Overview/Nope"],
                 ["query", "--panel", "Overview/Totals", "--var", "bogus=1"], ["query", "--sql", "SELECT 1", "--var", "idle=abc"], ["query", "--sql", ""]):
        p = subprocess.run(cmd + argv, env=env2, capture_output=True, text=True)
        check("fails before import: %s" % " ".join(argv[1:3]), p.returncode == 1 and "error" in json.loads(p.stdout)
              and not os.path.exists(env2["TRACKER_DB"]), (p.stdout, p.stderr))
    p = subprocess.run(cmd + ["query", "--no-import", "--sql", "SELECT 1"], env=env2, capture_output=True, text=True)
    check("--no-import without a database says to run import", p.returncode == 1 and "tracker import" in json.loads(p.stdout)["error"]
          and not os.path.exists(env2["TRACKER_DB"]), p.stdout)
    p = subprocess.run(cmd + ["query", "--list"], env=env2, capture_output=True, text=True)
    check("--list needs no database", p.returncode == 0 and len(json.loads(p.stdout)) == len(shipped) and not os.path.exists(env2["TRACKER_DB"]), p.stdout)
    open(os.path.join(tmp, "notdb.db"), "w").write("this is not a database" * 50)
    p = subprocess.run(cmd + ["query", "--sql", "SELECT 1"], env=dict(env, TRACKER_DB=os.path.join(tmp, "notdb.db")), capture_output=True, text=True)
    check("a failed import prints a JSON error, not a traceback", p.returncode == 1 and "error" in json.loads(p.stdout) and "Traceback" not in p.stderr, (p.stdout, p.stderr))
    fresh = dict(env, TRACKER_DB=os.path.join(tmp, "fresh.db"))
    p = subprocess.run(cmd + ["query", "--sql", "SELECT COUNT(*) AS n FROM sessions"], env=fresh, capture_output=True, text=True)
    check("first import tells stderr before and after, stdout stays JSON", p.returncode == 0 and json.loads(p.stdout)[0]["n"] > 0
          and p.stderr.count("tracker:") == 2, (p.stdout, p.stderr))
    p = subprocess.run(cmd + ["schema"], env=env, capture_output=True, text=True)
    doc = open(os.path.join(src_dir, "SCHEMA.md")).read()
    check("tracker schema prints SCHEMA.md", p.returncode == 0 and p.stdout == doc)
    check("SCHEMA.md is under 80 lines", doc.count("\n") < 80, doc.count("\n"))
    check("SCHEMA.md has no em or en dashes", "\u2014" not in doc and "\u2013" not in doc)

    examples = re.findall(r"```sql\n(.*?)\n```", doc, re.S)
    check("SCHEMA.md has five example queries", len(examples) == 5, len(examples))
    results = []
    for i, s in enumerate(examples, 1):
        code, rows = call(sql=s)
        results.append(rows)
        check("SCHEMA.md example %d runs and returns rows" % i, code == 0 and len(rows) > 0, rows)
    toks = {r["project"]: (r["input"], r["output"]) for r in results[0]}
    check("example 1 token sums match the messages table", toks["/work/demo"] == tuple(sqlite3.connect(db).execute(
        "SELECT SUM(input_tokens), SUM(output_tokens) FROM messages m JOIN sessions s USING (session_id) WHERE s.project = '/work/demo'").fetchone())
        and toks["/work/demo"][1] > 100, toks)
    check("example 2 lists the mcp and skill names", {(r["kind"], r["name"]) for r in results[1]} >= {("mcp", "demo_server/search"), ("skill", "demo-skill")}, results[1])
    check("example 5 gives per-skill loaded and used", {r["skill"]: (r["sessions_loaded"], r["sessions_used"]) for r in results[4]}["demo-skill"] == (1, 1), results[4])
finally:
    shutil.rmtree(tmp)
fixtures.finish()
