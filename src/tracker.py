#!/usr/bin/env python3
"""Local usage tracker for Claude Code transcripts. Commands: import, report, serve, classify."""
import sys


def check_python(version=sys.version_info):
    if tuple(version[:2]) < (3, 11):
        sys.exit("tracker needs Python 3.11 or newer (found %d.%d)" % tuple(version[:2]))


check_python()

import argparse
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import classify
import ingest
import queries
import setup

DURATION = {"active", "agent"}


def paths():
    home = os.path.expanduser("~/.claude")
    return (os.environ.get("TRACKER_DB") or os.path.join(home, "tracker", "tracker.db"),
            os.environ.get("TRACKER_SOURCE") or os.path.join(home, "projects"))


def dur(s):
    s = int(round(s or 0))
    return "%dh%02dm" % (s // 3600, s % 3600 // 60) if s >= 3600 else "%dm%02ds" % (s // 60, s % 60)


def table(title, heads, rows):
    cells = [[dur(v) if h in DURATION else "{:,}".format(v) if isinstance(v, (int, float)) else str(v or "")
              for h, v in zip(heads, r)] for r in rows]
    left = [not any(isinstance(r[i], (int, float)) for r in rows) for i in range(len(heads))]
    widths = [max(len(h), *(len(r[i]) for r in cells)) if cells else len(h) for i, h in enumerate(heads)]
    fmt = lambda row: "  ".join(v.ljust(w) if l else v.rjust(w) for v, w, l in zip(row, widths, left))
    return "\n".join(["", title, fmt(heads)] + [fmt(r) for r in cells])


def main(argv=None):
    p = argparse.ArgumentParser(prog="tracker")
    sub = p.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("import", help="read new transcript lines into the database")
    i.add_argument("--full", action="store_true", help="re-read every surviving transcript from the start")
    r = sub.add_parser("report", help="print usage tables (runs an import first)")
    r.add_argument("--since", default="all", choices=["7d", "30d", "all"])
    r.add_argument("--project", help="project path or its last component")
    r.add_argument("--idle", type=int, default=300, help="idle cutoff in seconds for active time")
    sub.add_parser("classify", help="reclassify every turn into a work type from work_types.toml")
    v = sub.add_parser("serve", help="open the local dashboard (runs an import first)")
    v.add_argument("--port", type=int, default=8799)
    v.add_argument("--no-open", action="store_true", help="do not open a browser")
    a = p.parse_args(argv)
    db, source = paths()
    conn = ingest.connect(db)
    counts = ingest.run(conn, source, full=getattr(a, "full", False))
    types = counts.pop("skipped_types")
    summary = ", ".join("%s %d" % (k.replace("_", " "), v) for k, v in counts.items())
    try:
        setup.derive(conn, setup.stale(conn))
        rules = classify.load_rules()
        done = classify.classify(conn, rules, None if a.cmd == "classify" else classify.stale_sessions(conn, classify.rules_hash(rules)))
    except classify.RulesError as e:
        print(summary)
        sys.exit("work types: %s\nthe import was saved; fix the rules file and run any command to classify" % e)
    if a.cmd == "import":
        print(summary)
        if types:
            print("skipped by type: " + ", ".join("%s %d" % t for t in types.most_common()))
    elif a.cmd == "classify":
        print("classified %d turns" % done)
    elif a.cmd == "serve":
        conn.close()
        import serve
        serve.run(db, a.port, not a.no_open)
    else:
        print("\n".join(table(*s) for s in queries.report(conn, a.since, a.project, a.idle)))


if __name__ == "__main__":
    main()
