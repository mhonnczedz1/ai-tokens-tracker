#!/usr/bin/env python3
"""Manual check on real transcripts: the dashboard Overview totals must equal the report totals.
Imports into a temp database, serves it on a free local port, and prints aggregates only.

Run from the repo root: python3 -I tracker/tests/sanity_dashboard.py [source-dir]
"""
import json
import os
import sys
import tempfile
import threading
import urllib.parse
import urllib.request

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, "..", "src"))
import ingest
import queries
import serve

source = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/.claude/projects")
os.environ["TRACKER_DASHBOARDS"] = os.devnull + ".none"  # shipped dashboards only
db = os.path.join(tempfile.mkdtemp(), "sanity.db")
conn = ingest.connect(db)
ingest.run(conn, source)
srv = serve.make_server(db, 0)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = "http://127.0.0.1:%d" % srv.server_address[1]

# report columns: project, sessions, prompts, active, agent, input, output, cache read, cache write, tool calls, MCP calls, skill uses
PAIRS = [("sessions", 1), ("input", 5), ("output", 6), ("cache_read", 7), ("cache_write", 8),
         ("tool_calls", 9), ("mcp_calls", 10), ("skill_uses", 11)]
ok = True
for since, idle in (("all", 300), ("30", 1800)):
    q = {"d": "Overview", "p": "Totals", "since": since, "idle": idle}
    with urllib.request.urlopen(base + "/api/panel?" + urllib.parse.urlencode(q)) as r:
        res = json.load(r)
    dash = dict(zip(res["columns"], res["rows"][0]))
    rep = queries.report(conn, "all" if since == "all" else since + "d", None, idle)[0][2]
    print("since=%s idle=%s" % (since, idle))
    for name, i in PAIRS:
        want = sum(r[i] for r in rep)
        ok &= dash[name] == want
        print("  %-12s dashboard %-14s report %-14s %s" % (name, dash[name], want, "ok" if dash[name] == want else "MISMATCH"))
srv.shutdown()
print("PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
