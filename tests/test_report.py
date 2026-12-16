#!/usr/bin/env python3
"""Checks time math and the report command against the synthetic transcript tree.

Run from the repo root: python3 -I tracker/tests/test_report.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

here = os.path.dirname(os.path.abspath(__file__))
src_dir = os.path.join(here, "..", "src")
sys.path[:0] = [here, src_dir]
import fixtures
import ingest
import queries
import tracker
from fixtures import check

tmp = tempfile.mkdtemp()
try:
    src = os.path.join(tmp, "projects")
    exp = fixtures.build(src)
    A, B = exp["A"], exp["B"]
    conn = ingest.connect(os.path.join(tmp, "t.db"))
    ingest.run(conn, src)

    t300, t1800 = queries.session_times(conn, 300), queries.session_times(conn, 1800)
    check("session A times at idle 300", t300["sessA"] == (A["wall_s"], A["active_300"], A["agent_300"]), t300["sessA"])
    check("session A times at idle 1800", t1800["sessA"] == (A["wall_s"], A["active_1800"], A["agent_1800"]), t1800["sessA"])
    check("session B times", t300["sessB"] == (B["wall_s"], B["active_300"], B["agent_300"]), t300["sessB"])
    check("session without project left out", "sessC" not in t300)

    env = dict(os.environ, TRACKER_DB=os.path.join(tmp, "cli.db"), TRACKER_SOURCE=src)
    run = lambda *a: subprocess.run([sys.executable, os.path.join(src_dir, "tracker.py"), *a],
                                    capture_output=True, text=True, env=env)
    r = run("import")
    check("import command prints counts", r.returncode == 0 and "files new 7" in r.stdout, r.stderr or r.stdout)
    r = run("import", "--full")
    check("import --full re-reads every file", r.returncode == 0 and "files rewritten 7" in r.stdout, r.stderr or r.stdout)
    r = run("report")
    titles = ["By project", "Latest sessions", "By model", "By tool", "MCP calls", "Skills", "Subagents"]
    check("every section prints", r.returncode == 0 and all(t in r.stdout for t in titles), r.stderr or r.stdout)
    check("report shows expected values", "demo-model-b" in r.stdout and "demo_server" in r.stdout and "2,600" in r.stdout
          and "2m15s" in r.stdout, r.stdout)
    check("report has no personal or absolute paths", "/work/" not in r.stdout)
    check("--idle 1800 changes active time", "22m15s" in run("report", "--idle", "1800").stdout)
    check("--project filter", "demo" in run("report", "--project", "demo").stdout
          and "demo" not in run("report", "--project", "nomatch").stdout.split("By model")[0].replace("Latest", ""))
    check("--since 7d excludes old fixture sessions", "sessA" not in run("report", "--since", "7d").stdout)

    try:
        tracker.check_python((3, 9, 6))
        check("old Python exits with a clear message", False)
    except SystemExit as e:
        check("old Python exits with a clear message", "3.11" in str(e.code), e.code)
finally:
    shutil.rmtree(tmp)
fixtures.finish()
