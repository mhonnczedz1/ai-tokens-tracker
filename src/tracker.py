#!/usr/bin/env python3
"""Local usage tracker for Claude Code, Gemini CLI, and Antigravity transcripts. Commands: import, report, serve, query, schema, classify."""
import sys


def check_python(version=sys.version_info):
    if tuple(version[:2]) < (3, 11):
        sys.exit("tracker needs Python 3.11 or newer (found %d.%d)" % tuple(version[:2]))


check_python()

import argparse
import os
import sqlite3
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import classify
import ingest
import queries
import setup
import steps

DURATION = {"active", "agent"}


def paths():
    claude_home = os.path.expanduser("~/.claude")
    gemini_home = os.path.expanduser("~/.gemini")
    db = os.environ.get("TRACKER_DB") or os.path.join(claude_home, "tracker", "tracker.db")
    env_src = os.environ.get("TRACKER_SOURCE")
    env_claude = os.environ.get("TRACKER_CLAUDE_SOURCE")
    env_gemini = os.environ.get("TRACKER_GEMINI_SOURCE")
    env_agy = os.environ.get("TRACKER_ANTIGRAVITY_SOURCE")
    if env_src and not (env_claude or env_gemini or env_agy):
        return db, env_src
    sources = {
        "claude": env_claude or env_src or os.path.join(claude_home, "projects"),
        "gemini": env_gemini or os.path.join(gemini_home, "tmp"),
        "antigravity": env_agy or os.path.join(gemini_home, "antigravity-cli"),
    }
    return db, sources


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


def query_command(a, db, source):
    """JSON only on stdout, whatever happens. Argument mistakes fail before any import or database access."""
    import cli_query
    import serve
    args = dict(sql=a.sql, panel=a.panel, var=a.var, list_panels=a.list)
    try:
        cfg = serve.load_config()
        cli_query.prepare(cfg, **args)
    except ValueError as e:
        cli_query.emit({"error": str(e)})
        return 1
    if a.list:
        return cli_query.main(db, cfg, **args)
    if a.no_import:
        try:
            ok = os.path.exists(db) and sqlite3.connect(db).execute("PRAGMA user_version").fetchone()[0] >= 4
        except sqlite3.Error:
            ok = False
        if not ok:
            cli_query.emit({"error": "no usable database at %s; run `tracker import` first" % db})
            return 1
        return cli_query.main(db, cfg, **args)
    try:
        fresh = not os.path.exists(db)
        conn = ingest.connect(db)
        pending = sum(1 for item in ingest.discover_sources(source) if not conn.execute("SELECT 1 FROM files WHERE path=?", (str(item[1]),)).fetchone())
        slow = fresh or pending > 50
        t0 = time.time()
        if slow:
            print("tracker: importing %d new transcript files, this can take a few minutes the first time" % pending, file=sys.stderr)
        ingest.run(conn, source)
        setup.derive(conn, setup.stale(conn))
        rules = classify.load_rules()
        try:
            classify.classify(conn, rules, classify.stale_sessions(conn, classify.rules_hash(rules)))
        except classify.RulesError as e:
            print("warning: work types: %s" % e, file=sys.stderr)
        try:
            acts = steps.load_rules()
            steps.classify(conn, acts, steps.stale_sessions(conn, steps.rules_hash(acts)))
        except classify.RulesError as e:
            print("warning: activities: %s" % e, file=sys.stderr)
        conn.close()
        if slow:
            print("tracker: import done in %.0f s" % (time.time() - t0), file=sys.stderr)
    except classify.RulesError as e:  # rules file unreadable: the import itself is fine
        print("warning: work types: %s" % e, file=sys.stderr)
    except Exception as e:  # any failed import is a JSON error, not a traceback
        cli_query.emit({"error": "import failed: %s" % (str(e) or type(e).__name__)})
        return 1
    return cli_query.main(db, cfg, **args)


def main(argv=None):
    p = argparse.ArgumentParser(prog="tracker")
    sub = p.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("import", help="read new transcript lines into the database")
    i.add_argument("--full", action="store_true", help="re-read every surviving transcript from the start")
    r = sub.add_parser("report", help="print usage tables (runs an import first)")
    r.add_argument("--since", default="all", choices=["7d", "30d", "all"])
    r.add_argument("--project", help="project path or its last component")
    r.add_argument("--source", default="all", choices=["all", "claude", "gemini", "antigravity"], help="tool source filter")
    r.add_argument("--idle", type=int, default=300, help="idle cutoff in seconds for active time")
    sub.add_parser("classify", help="reclassify every turn into a work type from work_types.toml")
    v = sub.add_parser("serve", help="open the local dashboard (runs an import first)")
    v.add_argument("--port", type=int, default=8799)
    v.add_argument("--no-open", action="store_true", help="do not open a browser")
    q = sub.add_parser("query", help="read-only query, JSON on stdout (runs an import first unless --no-import)")
    q.add_argument("--sql", help="one SELECT; {filter} and {sessions} placeholders and :variables work")
    q.add_argument("--panel", help='"Dashboard/Panel title"')
    q.add_argument("--var", action="append", default=[], metavar="NAME=VALUE", help="variable for --panel or --sql, repeatable")
    q.add_argument("--list", action="store_true", help="list panels and the variables they use")
    q.add_argument("--no-import", action="store_true", help="skip the import (faster)")
    sub.add_parser("schema", help="print the schema doc for agents")
    a = p.parse_args(argv)
    db, source = paths()
    if a.cmd == "schema":
        print(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "SCHEMA.md")).read(), end="")
        return
    if a.cmd == "query":
        sys.exit(query_command(a, db, source))
    conn = ingest.connect(db)
    counts = ingest.run(conn, source, full=getattr(a, "full", False))
    types = counts.pop("skipped_types")
    summary = ", ".join("%s %d" % (k.replace("_", " "), v) for k, v in counts.items())
    setup.derive(conn, setup.stale(conn))
    errors, done, nsteps = [], 0, 0
    try:
        rules = classify.load_rules()
        done = classify.classify(conn, rules, None if a.cmd == "classify" else classify.stale_sessions(conn, classify.rules_hash(rules)))
    except classify.RulesError as e:
        errors.append("work types: %s" % e)
    try:  # its own try block: a bad file of one kind does not block the other
        acts = steps.load_rules()
        nsteps = steps.classify(conn, acts, None if a.cmd == "classify" else steps.stale_sessions(conn, steps.rules_hash(acts)))
    except classify.RulesError as e:
        errors.append("activities: %s" % e)
    if errors:
        print(summary)
        sys.exit("\n".join(errors) + "\nthe import was saved; fix the rules file and run any command to classify")
    if a.cmd == "import":
        print(summary)
        if types:
            print("skipped by type: " + ", ".join("%s %d" % t for t in types.most_common()))
        old = conn.execute("SELECT COUNT(DISTINCT f.path) FROM files f JOIN tool_calls t ON t.src = f.path WHERE f.missing = 0"
                           " AND t.name IN ('Bash', 'run_command', 'run_shell_command') AND t.bash_cmd IS NULL AND t.bash_head IS NOT NULL").fetchone()[0]
        if old:
            print("%d transcripts were read before reasoning tokens and Bash subcommands were captured; run `tracker import --full` once" % old)
    elif a.cmd == "classify":
        print("classified %d turns, %d steps" % (done, nsteps))
    elif a.cmd == "serve":
        conn.close()
        import serve
        serve.run(db, a.port, not a.no_open)
    else:
        src_filter = None if a.source == "all" else a.source
        print("\n".join(table(*s) for s in queries.report(conn, a.since, a.project, a.idle, source=src_filter)))


if __name__ == "__main__":
    main()
