#!/usr/bin/env python3
"""Manual check on real transcripts. Reads the source dir, writes only to a temp database,
and prints aggregates only (counts, totals, ratios, model names).

Run from the repo root: python3 -I tracker/tests/sanity_real.py [source-dir]
"""
import json
import os
import statistics
import sys
import tempfile
import time

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, "..", "src"))
import ingest

source = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/.claude/projects")
tmp = tempfile.mkdtemp()
conn = ingest.connect(os.path.join(tmp, "sanity.db"))

t = time.time()
first = ingest.run(conn, source)
first_s = time.time() - t
before = conn.total_changes
t = time.time()
second = ingest.run(conn, source)
second_s = time.time() - t
second_rows = conn.total_changes - before

skipped_types = first.pop("skipped_types")
print("first import: %.1f s, %s" % (first_s, first))
print("skipped by type:", dict(skipped_types.most_common(10)))
second.pop("skipped_types")
print("second import: %.1f s, rows written %d, %s" % (second_s, second_rows, second))
# Live sessions keep appending while the first import runs, so the second import settles them and the
# "no new rows" criterion is judged on the third import.
before = conn.total_changes
t = time.time()
third = ingest.run(conn, source)
third_s = time.time() - t
third_rows = conn.total_changes - before
third.pop("skipped_types")
print("third import (judged): %.1f s, rows written %d, %s" % (third_s, third_rows, third))
for tbl in ("files", "sessions", "messages", "tool_calls", "skill_uses", "agents", "activity", "context_items"):
    print("rows %-13s %d" % (tbl, conn.execute("SELECT COUNT(*) FROM " + tbl).fetchone()[0]))
print("tokens input/output/cache_read/cache_write:", conn.execute(
    "SELECT SUM(input_tokens), SUM(output_tokens), SUM(cache_read_tokens), SUM(cache_write_tokens) FROM messages").fetchone())
for row in conn.execute("SELECT model, COUNT(*), SUM(input_tokens), SUM(output_tokens), SUM(cache_read_tokens),"
                        " SUM(cache_write_tokens) FROM messages GROUP BY model ORDER BY 2 DESC"):
    print("model", row)

# Compare deduped output tokens with the session's own last cost-state line (read here only, never imported).
leaf_names, ratios = set(), []


def output_total(x):
    total = 0
    if isinstance(x, dict):
        for k, v in x.items():
            if isinstance(v, (int, float)) and "output" in k.lower() and "token" in k.lower():
                leaf_names.add(k)
                total += v
            else:
                total += output_total(v)
    elif isinstance(x, list):
        total = sum(output_total(v) for v in x)
    return total


for sid, path in conn.execute("SELECT session_id, path FROM files WHERE agent_id IS NULL"):
    last = None
    with open(path, "rb") as f:
        for raw in f:
            if b'"cost-state"' in raw:
                try:
                    d = json.loads(raw)
                except ValueError:
                    continue
                if d.get("type") == "cost-state":
                    last = d
    if last:
        total = output_total(last)
        mine = conn.execute("SELECT SUM(output_tokens) FROM messages WHERE session_id=?", (sid,)).fetchone()[0] or 0
        if total > 0:
            ratios.append(mine / total)
print("cost-state output token field names matched:", sorted(leaf_names))
if len(ratios) >= 10:
    q = statistics.quantiles(ratios, n=10)
    print("sessions compared: %d, ratio median %.3f, p10 %.3f, p90 %.3f" % (len(ratios), statistics.median(ratios), q[0], q[-1]))
    ok = statistics.median(ratios) >= 0.99 and q[0] >= 0.95 and third_rows == 0 and third_s < 5
    print("PASS" if ok else "FAIL (thresholds: median >= 0.99, p10 >= 0.95, third import 0 rows in under 5 s)")
else:
    print("not enough sessions with cost-state to compare:", len(ratios))
