#!/usr/bin/env python3
"""Manual check of step classification on real transcripts. Imports them into a temp database and prints aggregates only
(counts, shares, sums, seconds, activity ids). Never prints names, paths, commands, or text.

Run from the repo root: python3 -I tracker/tests/sanity_steps.py [source-dir]
The temporary database is deleted at the end.
"""
import os
import shutil
import sys
import tempfile
import time

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, "..", "src"))
import ingest
import queries
import steps

source = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/.claude/projects")
tmp = tempfile.mkdtemp()
os.environ["TRACKER_ACTIVITIES"] = os.path.join(tmp, "none.toml")  # shipped rules, not the user's file
try:
    conn = ingest.connect(os.path.join(tmp, "sanity.db"))
    ingest.run(conn, source)
    cfg = steps.load_rules()
    t = time.time()
    n = steps.classify(conn, cfg)
    secs = time.time() - t
    q = lambda sql, *a: conn.execute(sql, a).fetchall()
    pct = lambda x, y: "%.1f%%" % (100.0 * x / y) if y else "n/a"
    print("steps %d, classify %.1f s" % (n, secs))
    print("by basis (steps, share):", ", ".join("%s %d %s" % (b, c, pct(c, n)) for b, c in q("SELECT basis, COUNT(*) FROM step_work GROUP BY basis ORDER BY basis")))
    print("coarse steps: %d (%s); unclassified: %d (%s); reasoning known: %s" % (
        q("SELECT SUM(coarse) FROM step_work")[0][0], pct(q("SELECT SUM(coarse) FROM step_work")[0][0], n),
        q("SELECT COUNT(*) FROM step_work WHERE activity='unclassified'")[0][0],
        pct(q("SELECT COUNT(*) FROM step_work WHERE activity='unclassified'")[0][0], n),
        pct(q("SELECT COUNT(*) FROM step_work WHERE label_reasoning IS NOT NULL")[0][0], n)))
    print("steps per activity:", ", ".join("%s %d %s" % (a, c, pct(c, n)) for a, c in q("SELECT activity, COUNT(*) FROM step_work GROUP BY activity ORDER BY activity")))
    print("step basis x activity (proxy steps):", ", ".join("%s %d" % r for r in q("SELECT activity, COUNT(*) FROM step_work WHERE basis='proxy' GROUP BY activity ORDER BY activity")))
    tk = q("SELECT SUM(label_input), SUM(label_output), SUM(label_reasoning), SUM(label_cached) FROM step_tokens")[0]
    mt = q("SELECT SUM(input_tokens + cache_read_tokens + cache_write_tokens), SUM(output_tokens) FROM messages")[0]
    print("tokens: Input %d, Output %d, Reasoning %d, Cached %d" % tuple(tk))
    print("Input + Cached = %d vs messages %d; Output + Reasoning = %d vs messages %d" % (tk[0] + tk[3], mt[0], tk[1] + tk[2], mt[1]))
    print("label sums equal message totals exactly:", tk[0] + tk[3] == mt[0] and tk[1] + tk[2] == mt[1])
    print("tokens by basis (all four labels):", ", ".join("%s %d (%s)" % (b, v, pct(v, sum(tk))) for b, v in q(
        "SELECT basis, SUM(label_input + label_output + COALESCE(label_reasoning, 0) + label_cached) FROM step_tokens GROUP BY basis ORDER BY basis")))
    print("tokens per group:", ", ".join("%s %s" % (g, pct(v, sum(tk))) for g, v in q(
        "SELECT w.grp, SUM(t.label_input + t.label_output + COALESCE(t.label_reasoning, 0) + t.label_cached) FROM step_tokens t"
        " JOIN work_activities w ON w.id = t.activity GROUP BY w.grp ORDER BY w.grp")))
    for idle in (300,):
        agent = conn.execute(queries.SESSIONS + " SELECT SUM(agent_s) FROM s", {"since": None, "project": None, "idle": idle}).fetchone()[0] or 0
        ids = [r[0] for r in conn.execute(queries.SESSIONS + " SELECT session_id FROM s", {"since": None, "project": None, "idle": idle})]
        by_b, by_a = {}, {}
        for sid in ids:
            for a, b, s in steps.step_time(conn, sid, idle):
                by_b[b] = by_b.get(b, 0) + s
                by_a[a] = by_a.get(a, 0) + s
        tot = sum(by_b.values())
        print("idle %d: agent_s %.0f vs step time %.0f (equal: %s)" % (idle, agent, tot, abs(agent - tot) < 1e-6))
        print("time by basis:", ", ".join("%s %.0f s (%s)" % (b, v, pct(v, tot)) for b, v in sorted(by_b.items())))
        print("time per group:", ", ".join("%s %s" % (g, pct(sum(v for a, v in by_a.items() if a.split(".")[0] == g), tot)) for g in sorted({a.split(".")[0] for a in by_a})))
        print("time per activity:", ", ".join("%s %s" % (a, pct(v, tot)) for a, v in sorted(by_a.items())))
    print("session-start estimate (5.1): %d tokens in %d sessions" % tuple(q("SELECT COALESCE(SUM(est_tools), 0), SUM(est_tools > 0) FROM step_work")[0]))
    conn.close()
finally:
    shutil.rmtree(tmp)
