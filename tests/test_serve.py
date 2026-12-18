#!/usr/bin/env python3
"""Checks the dashboard server against the synthetic transcript tree.

Run from the repo root: python3 -I tests/test_serve.py
"""
import http.client
import json
import os
import re
import socket
import shutil
import sqlite3
import sys
import tempfile
import threading
from urllib.parse import urlencode

here = os.path.dirname(os.path.abspath(__file__))
src_dir = os.path.join(here, "..", "src")
sys.path[:0] = [here, src_dir]
import fixtures
import ingest
import queries
import serve
from fixtures import check

tmp = tempfile.mkdtemp()
os.environ["TRACKER_DASHBOARDS"] = os.path.join(tmp, "user.toml")  # never the real user file
try:
    src, db = os.path.join(tmp, "projects"), os.path.join(tmp, "t.db")
    exp = fixtures.build(src)
    conn = ingest.connect(db)
    ingest.run(conn, src)
    conn.close()
    srv = serve.make_server(db, 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]

    def req(method, path, body=None, host=None, headers=None, raw=None):
        c = http.client.HTTPConnection("127.0.0.1", port)
        h = {"Content-Type": "application/json"} if method == "POST" else {}
        h.update(headers or {})
        if host:
            h["Host"] = host
        c.request(method, path, raw if raw is not None else json.dumps(body) if body is not None else None, h)
        r = c.getresponse()
        data = r.read()
        c.close()
        req.last = r
        return r.status, (json.loads(data) if r.getheader("Content-Type") == "application/json" else data)

    sql = lambda s: req("POST", "/api/sql", {"sql": s})
    check("server binds 127.0.0.1", srv.server_address[0] == "127.0.0.1", srv.server_address)
    check("foreign Host header refused", req("GET", "/api/dashboards", host="evil.example:80")[0] == 403)
    sc_code, sc = req("GET", "/api/schema")
    check("/api/schema returns the SCHEMA.md text, and refuses a foreign Host or Origin",
          sc_code == 200 and sc["text"] == serve.schema_text() and req("GET", "/api/schema", host="evil.example:80")[0] == 403
          and req("GET", "/api/schema", headers={"Origin": "http://evil.example"})[0] == 403 and req("POST", "/api/schema", {})[0] == 404)
    ok_origin = {"Origin": "http://127.0.0.1:%d" % port}
    check("foreign Origin refused on GET and POST", req("GET", "/api/dashboards", headers={"Origin": "http://evil.example"})[0] == 403
          and req("POST", "/api/sql", {"sql": "SELECT 1"}, headers={"Origin": "http://127.0.0.1:1"})[0] == 403)
    check("own Origin accepted", req("GET", "/api/dashboards", headers=ok_origin)[0] == 200
          and req("POST", "/api/sql", {"sql": "SELECT 1"}, headers=ok_origin)[0] == 200)
    check("POST needs Content-Type application/json", req("POST", "/api/sql", {"sql": "SELECT 1"}, headers={"Content-Type": "text/plain"})[0] == 415)
    check("oversized or negative Content-Length is 413", req("POST", "/api/sql", raw="x", headers={"Content-Length": "2000000"})[0] == 413
          and req("POST", "/api/sql", raw="x", headers={"Content-Length": "-5"})[0] == 413)
    status, page = req("GET", "/")
    check("security headers sent", req.last.getheader("X-Content-Type-Options") == "nosniff"
          and "default-src 'self'" in req.last.getheader("Content-Security-Policy"))
    check("index.html served", status == 200 and b"<html" in page)
    html = open(os.path.join(src_dir, "index.html")).read()
    check("index.html has no external URLs", not re.findall(r"https?://(?!127\.0\.0\.1|localhost|www\.w3\.org/2000/svg(?=[\"']))", html + open(os.path.join(src_dir, "serve.py")).read()))

    _, cfg = req("GET", "/api/dashboards")
    names = [d["name"] for d in cfg["dashboards"]]
    check("shipped dashboards listed", names == ["Overview", "Activities", "Subagents", "Projects", "Models", "Sources", "Tools and MCP", "Skills", "Setups", "Sessions", "Compare", "Work types", "Session detail"], names)
    check("project variable has a short label", {"value": "/work/demo", "label": "demo"} in cfg["vars"]["project"]["options"])
    check("Overview uses source, project, model, period (since, start, end), idle", set(cfg["dashboards"][0]["vars"]) == {"source", "project", "model", "since", "start", "end", "idle"})

    gaps = []
    sql_by = {d["name"]: d["panels"] for d in serve.load_config()["dashboards"]}
    for d in cfg["dashboards"]:
        for p in sql_by[d["name"]]:
            for v in set(d["vars"]) - {"idle"}:  # idle only matters to panels with time columns
                if not re.search(r":%s\b" % v, serve.expand(p["sql"])):
                    gaps.append((d["name"], p["title"], v))
    check("every panel uses every variable its dashboard shows", not gaps, gaps)
    _, mt = req("GET", "/api/panel?" + urlencode({"d": "Overview", "p": "Totals", "model": "no-such-model"}))
    check("model dropdown filters Totals", mt["rows"][0][mt["columns"].index("sessions")] == 0, mt["rows"])
    cc, rc = req("GET", "/api/columns")
    check("/api/columns lists every column a visible panel shows, with no errors", cc == 200 and rc["errors"] == [] and "agent_s" in rc["columns"]
          and ["Overview", "Totals"] in rc["columns"]["agent_s"], (cc, rc.get("errors")))
    c3, r3 = req("GET", "/api/explore3d?" + urlencode({"x": "work_group", "y": "model", "limit": "10"}))
    check("/api/explore3d returns 3D grid", c3 == 200 and r3["total_tokens"] > 0 and len(r3["cells"]) > 0, (c3, r3))
    check("/api/explore3d rejects bad dimension", req("GET", "/api/explore3d?x=nope&y=model")[0] == 400)
    specific = {"project": "/work/demo", "model": "demo-model-a", "idle": "1800"}  # since stays "all": fixtures are old
    bad = []
    for d in cfg["dashboards"]:
        for p in d["panels"]:
            for vals in ({}, specific):  # {} means every variable at its default, "all"
                code, res = req("GET", "/api/panel?" + urlencode(dict(vals, d=d["name"], p=p["title"])))
                if code != 200 or "error" in res or res["kind"] != p["kind"]:
                    bad.append((d["name"], p["title"], vals, res))
    check("every shipped panel runs at all and at specific values", not bad, bad[:1])

    _, tot = req("GET", "/api/panel?" + urlencode({"d": "Overview", "p": "Totals"}))
    t = dict(zip(tot["columns"], tot["rows"][0]))
    A = exp["A"]
    by_project = queries.report(sqlite3.connect(db))[0][2]
    want = [sum(r[i] for r in by_project) for i in (1, 5, 6, 7, 8, 9, 10, 11)]
    got = [t[k] for k in ("sessions", "input", "output", "cache_read", "cache_write", "tool_calls", "mcp_calls", "skill_uses")]
    check("Overview totals match the report", got == want and t["sessions"] == exp["sessions"], (got, want))
    _, t18 = req("GET", "/api/panel?" + urlencode({"d": "Overview", "p": "Totals", "idle": "1800"}))
    check("active time follows idle variable", t["active_s"] == sum(r[3] for r in by_project)
          and t18["rows"][0][t18["columns"].index("active_s")] > t["active_s"], t18["rows"])
    _, inj = req("GET", "/api/panel?" + urlencode({"d": "Overview", "p": "Totals", "project": "x' OR '1'='1"}))
    check("variables are bound, not formatted", inj["rows"][0][inj["columns"].index("sessions")] == 0, inj)

    n_messages = sqlite3.connect(db).execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    code, r = sql("SELECT model, COUNT(*) FROM messages GROUP BY model")
    check("/api/sql returns rows for SELECT", code == 200 and r["columns"] == ["model", "COUNT(*)"] and len(r["rows"]) == 2, r)
    check("/api/sql allows WITH", sql("WITH x AS (SELECT 1 AS a) SELECT a FROM x")[0] == 200)
    for name, s in [("DELETE", "DELETE FROM messages"), ("INSERT", "INSERT INTO files(path) VALUES ('x')"),
                    ("DROP", "DROP TABLE messages"), ("ATTACH", "ATTACH DATABASE ':memory:' AS x"),
                    ("PRAGMA write", "PRAGMA user_version = 7"), ("PRAGMA read", "PRAGMA table_info(messages)"),
                    ("two statements", "SELECT 1; SELECT 2"), ("empty", "")]:
        code, r = sql(s)
        check("/api/sql rejects " + name, (code == 400 and "error" in r) or name == "empty", (code, r))
    check("/api/sql bad body is an error", req("POST", "/api/sql", {"nope": 1})[0] == 400)
    chk = sqlite3.connect(db)
    code, r = sql("SELECT length(hex(zeroblob(400000000)))")
    check("oversized values give an error, not an allocation", code == 400 and "error" in r, (code, r))
    code, r = req("GET", "/api/panel?" + urlencode({"d": "Overview", "p": "Totals", "since": "9" * 30}))
    check("huge variable value gives JSON, not a crash", code in (200, 400) and isinstance(r, dict), (code, r))
    check("database unchanged after rejected statements", chk.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == n_messages
          and chk.execute("PRAGMA user_version").fetchone()[0] == 4 and chk.execute("SELECT COUNT(*) FROM files WHERE path='x'").fetchone()[0] == 0)
    code, r = sql("WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 6000) SELECT i FROM n")
    check("rows capped at 5,000", len(r["rows"]) == 5000 and r["truncated"] is True, len(r["rows"]))

    chk.execute("INSERT INTO sessions(session_id, project) VALUES ('sessX', '/other/demo')")
    chk.execute("INSERT INTO sessions(session_id, project) VALUES ('sessY', '/work/solo')")
    chk.commit()
    chk.close()
    _, cfg2 = req("GET", "/api/dashboards")
    labels = {o["value"]: o["label"] for o in cfg2["vars"]["project"]["options"]}
    check("shared last component shows two components", labels["/work/demo"] == "work/demo" and labels["/other/demo"] == "other/demo"
          and labels["/work/solo"] == "solo" and labels["/work/extra"] == "extra", labels)
    _, pr = req("GET", "/api/panel?" + urlencode({"d": "Projects", "p": "By project"}))
    check("tables use the same short names", {r[0] for r in pr["rows"]} == {"work/demo", "other/demo", "extra", "solo"}, pr["rows"])
    check("report uses the same short names", {r[0] for r in queries.report(sqlite3.connect(db))[0][2]} == {"work/demo", "other/demo", "extra", "solo"})

    with open(os.environ["TRACKER_DASHBOARDS"], "w") as f:
        f.write('[[dashboards]]\nname = "Overview"\n[[dashboards.panels]]\ntitle = "Mine"\nkind = "stat"\nsql = "SELECT 1 AS one"\n'
                '[[dashboards]]\nname = "Extra"\n[[dashboards.panels]]\ntitle = "Also"\nsql = "SELECT 2 AS two"\n')
    _, cfg3 = req("GET", "/api/dashboards")
    ov = next(d for d in cfg3["dashboards"] if d["name"] == "Overview")
    check("user dashboards replace by name and add new ones", [p["title"] for p in ov["panels"]] == ["Mine"]
          and "Extra" in [d["name"] for d in cfg3["dashboards"]] and len(cfg3["dashboards"]) == 14)
    with open(os.environ["TRACKER_DASHBOARDS"], "w") as f:
        f.write('[vars.v1]\nlabel = "x"\n[[dashboards]]\nname = "NoSql"\n[[dashboards.panels]]\ntitle = "a"\n'
                '[[dashboards]]\nname = "NoPanels"\n[[dashboards]]\nname = "BadKind"\n[[dashboards.panels]]\ntitle = "b"\nsql = "SELECT 1"\nkind = "pie"\n'
                '[[dashboards]]\nname = "Good"\n[[dashboards.panels]]\ntitle = "ok"\nsql = "SELECT 1 AS one"\n')
    code, cfg4 = req("GET", "/api/dashboards")
    msgs = " | ".join(cfg4["errors"])
    check("hostile user file: errors name the entry", code == 200 and 'dashboard "NoSql" panel "a": missing sql' in msgs
          and 'dashboard "NoPanels": no panels' in msgs and 'dashboard "BadKind" panel "b": kind' in msgs and 'var "v1"' in msgs, msgs)
    check("hostile user file: shipped and good dashboards survive", [d["name"] for d in cfg4["dashboards"]] == names + ["Good"], cfg4["dashboards"])
    with open(os.environ["TRACKER_DASHBOARDS"], "w") as f:
        f.write("this is = [not toml")
    code, cfg5 = req("GET", "/api/dashboards")
    check("unparsable user file is reported, shipped kept", code == 200 and len(cfg5["errors"]) == 1 and len(cfg5["dashboards"]) == 13, cfg5["errors"])
    os.remove(os.environ["TRACKER_DASHBOARDS"])
    srv.shutdown()
    hold = socket.socket()
    hold.bind(("127.0.0.1", 0))
    taken = hold.getsockname()[1]
    try:
        serve.run(db, taken, False)
        check("busy port exits with a clear line", False)
    except SystemExit as e:
        check("busy port exits with a clear line", e.code == "port %d is unavailable, try --port %d" % (taken, taken + 1), e.code)
    hold.close()
finally:
    shutil.rmtree(tmp)
fixtures.finish()
