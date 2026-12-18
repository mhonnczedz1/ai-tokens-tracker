#!/usr/bin/env python3
"""Checks that tools/make_demo.py is deterministic, imports cleanly, and fills every page's inputs.

Run from the repo root: python3 -I tests/test_demo.py
"""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile

here = os.path.dirname(os.path.abspath(__file__))
root = os.path.join(here, "..")
sys.path.insert(0, here)
from fixtures import check, finish


def tree_hash(d):
    h = hashlib.sha256()
    for base, _dirs, files in sorted(os.walk(d)):
        for f in sorted(files):
            p = os.path.join(base, f)
            h.update(os.path.relpath(p, d).encode())
            h.update(open(p, "rb").read())
    return h.hexdigest()


def run(*args, **env):
    e = dict(os.environ, **env)
    return subprocess.run([sys.executable, "-I", *args], capture_output=True, text=True, env=e)


tmp = tempfile.mkdtemp()
try:
    a, b = os.path.join(tmp, "a"), os.path.join(tmp, "b")
    for d in (a, b):
        r = run(os.path.join(root, "tools", "make_demo.py"), d, "--end", "2026-06-30", "--days", "30")
        check("make_demo exits 0", r.returncode == 0, r.stderr)
    check("same arguments give the same files", tree_hash(a) == tree_hash(b))

    r = run(os.path.join(root, "src", "tracker.py"), "report", "--since", "all",
            TRACKER_SOURCE=a, TRACKER_DB=os.path.join(tmp, "d.db"))
    check("report runs on the demo data", r.returncode == 0, r.stderr)
    for name in ("webshop", "mobile-app", "data-pipeline", "docs-site"):
        check("project %s is in the report" % name, name in r.stdout)
    for name in ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"):
        check("model %s is in the report" % name, name in r.stdout)
    q = run(os.path.join(root, "src", "tracker.py"), "query", "--no-import", "--sql",
            "SELECT COUNT(DISTINCT mcp_server) AS n FROM tool_calls WHERE mcp_server IS NOT NULL",
            TRACKER_SOURCE=a, TRACKER_DB=os.path.join(tmp, "d.db"))
    check("demo data uses two MCP servers", q.returncode == 0 and '"n": 2' in q.stdout, q.stdout + q.stderr)
finally:
    shutil.rmtree(tmp, ignore_errors=True)
finish()
