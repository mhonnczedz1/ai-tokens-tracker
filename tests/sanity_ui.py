#!/usr/bin/env python3
"""Manual check of the Overview, Work, Models, Projects, Setups and Tools and skills panels on real transcripts. Imports them into a temp database, runs every panel of
Overview and the Work page at the defaults (all time) and for Last 30 days, and prints only: pass or fail per invariant,
row counts, and seconds per panel. Never prints names, paths, commands, or text.

Run from the repo root: python3 -I tracker/tests/sanity_ui.py [source-dir]
The temporary database is deleted at the end.
"""
import datetime
import os
import shutil
import sys
import tempfile
import time

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, "..", "src"))
import classify
import ingest
import serve
import setup
import steps

source = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/.claude/projects")
tmp = tempfile.mkdtemp()
os.environ["TRACKER_DASHBOARDS"] = os.path.join(tmp, "none.toml")  # shipped dashboards only
os.environ["TRACKER_ACTIVITIES"] = os.path.join(tmp, "none.toml")
failed = []


def check(name, ok, detail=""):
    print("%s %s" % ("ok  " if ok else "FAIL", name))
    if not ok:
        failed.append(name)
        print("     ", detail)


try:
    db = os.path.join(tmp, "sanity.db")
    t = time.time()
    conn = ingest.connect(db)
    ingest.run(conn, source)
    setup.derive(conn, setup.stale(conn))
    classify.classify(conn, classify.load_rules())
    steps.classify(conn, steps.load_rules())
    conn.close()
    print("import and classify: %.1f s" % (time.time() - t))
    cfg = serve.load_config()
    check("shipped dashboards have no config errors", not cfg["errors"], cfg["errors"])
    today = datetime.date.today()
    periods = (("All time", {}), ("Last 30 days", {"start": [(today - datetime.timedelta(days=29)).isoformat()], "end": [today.isoformat()]}))
    close = lambda a, b: abs(a - b) <= 1e-6 * max(1, abs(b))
    for label, qs in periods:
        print("--", label)
        cache = {}

        def panel(d, title):
            t0 = time.time()
            r = serve.run_panel(db, cfg, dict(qs, d=[d], p=[title]))
            cache[(d, title)] = (r, time.time() - t0)
            return r

        def col(r, name):
            i = r["columns"].index(name)
            return [row[i] for row in r["rows"]]

        titles = [(d["name"], p["title"]) for d in cfg["dashboards"] if d["name"] in ("Overview", "Activities", "Subagents", "Models", "Projects", "Setups", "Tools and MCP", "Skills") for p in d["panels"]]
        res = {}
        for d, title in titles:
            try:
                res[(d, title)] = panel(d, title)
            except Exception as e:  # report which panel, never its content
                check("panel %s/%s runs" % (d, title), False, type(e).__name__)
        check("no panel errors", all(k in res for k in titles))
        tot = dict(zip(res[("Overview", "Totals")]["columns"], res[("Overview", "Totals")]["rows"][0]))
        print("   sessions %d, prompts %d" % (tot["sessions"], tot["prompts"]))
        tm, tk = res[("Overview", "Time per day")], res[("Overview", "Tokens per day")]
        check("per-day agent and active time equal Totals", close(sum(col(tm, "agent_s")), tot["agent_s"]) and close(sum(col(tm, "active_s")), tot["active_s"]))
        check("per-day tokens equal Totals.tokens", sum(sum(r[1:]) for r in tk["rows"]) == tot["tokens"])
        for title in ("Projects", "Models", "Work types"):
            r = res[("Overview", title)]
            check("%s agent and active time equal Totals" % title, close(sum(col(r, "agent_s")), tot["agent_s"]) and close(sum(col(r, "active_s")), tot["active_s"]))
        check("MCP servers calls equal Totals.mcp_calls", sum(col(res[("Overview", "MCP servers")], "calls")) == tot["mcp_calls"])
        check("Tools calls equal Totals.tool_calls", sum(col(res[("Overview", "Tools")], "calls")) == tot["tool_calls"])
        check("Skills uses are at most Totals.skill_uses", sum(col(res[("Overview", "Skills")], "uses")) <= tot["skill_uses"])
        sh, dy = res[("Activities", "Share by group")], res[("Activities", "Agent time per day by group")]
        check("Activities group agent time equals Totals", close(sum(col(sh, "agent_s")), tot["agent_s"]))
        check("Activities per-day group time equals the group share", close(sum(col(dy, "agent_s")), sum(col(sh, "agent_s"))))
        for title in ("Projects", "Models"):
            check("%s tokens equal Totals.tokens" % title, sum(col(res[("Overview", title)], "tokens")) == tot["tokens"])
        check("Token mix equals Totals.tokens", sum(col(res[("Overview", "Token mix")], "tokens")) == tot["tokens"])
        check("Work groups equal Activities group share", res[("Overview", "Work groups")]["rows"] == sh["rows"])
        su = dict(zip(res[("Overview", "Setup use")]["columns"], res[("Overview", "Setup use")]["rows"][0]))
        lv_s = serve.run_panel(db, cfg, dict(qs, d=["Skills"], p=["Loaded vs used"]))
        lv_m = serve.run_panel(db, cfg, dict(qs, d=["Tools and MCP"], p=["Loaded vs used"]))
        check("Setup use equals the Loaded vs used rows", su == {"skills_loaded": len(lv_s["rows"]), "skills_used": sum(1 for r in lv_s["rows"] if r[2] > 0),
              "mcp_servers_loaded": len(lv_m["rows"]), "mcp_servers_used": sum(1 for r in lv_m["rows"] if r[2] > 0)})
        check("Loaded but not used is exactly the rows with no sessions used", len(res[("Overview", "Loaded but not used")]["rows"]) ==
              sum(1 for r in lv_s["rows"] if r[2] == 0) + sum(1 for r in lv_m["rows"] if r[2] == 0))
        bm, pdm = res[("Models", "By model")], res[("Models", "Tokens per day by model")]
        want = {r[0]: r[bm["columns"].index("tokens")] for r in bm["rows"]}
        got = {}
        for _, m, tk in pdm["rows"]:
            got[m] = got.get(m, 0) + tk
        check("Tokens per day by model sums to By model tokens, model by model", got == want and want)
        check("By model tokens sum to Totals.tokens", sum(want.values()) == tot["tokens"])
        spj, ppd = res[("Projects", "Share by project")], res[("Projects", "Tokens per day by project")]
        pw = {}
        for r in spj["rows"]:  # two projects can share a short name, so add them up
            pw[r[0]] = pw.get(r[0], 0) + r[spj["columns"].index("tokens")]
        pg = {}
        for _, pr, tk in ppd["rows"]:
            pg[pr] = pg.get(pr, 0) + tk
        check("Tokens per day by project sums to the share's tokens, project by project", pg == pw and pw)
        check("Setups overhead panel equals the Activities one", res[("Setups", "Session start overhead (estimate)")]["rows"] == res[("Activities", "Session start overhead (estimate)")]["rows"])
        check("cache read share stays between 0 and 1", all(v is None or 0 <= v <= 1 for v in col(bm, "cache_read_share")))
        slow = sorted(((s, k[0] + "/" + k[1]) for k, (r, s) in cache.items()), reverse=True)
        print("   seconds per panel (slowest first, panel titles only):")
        for s, k in slow:
            print("     %5.1f  %s" % (s, k))
        total = sum(s for s, _ in slow)
        print("   total %.1f s (Overview only: %.1f s)" % (total, sum(s for s, k in slow if k.startswith("Overview/"))))
finally:
    shutil.rmtree(tmp)
print("PASS" if not failed else "FAIL: %d checks" % len(failed))
sys.exit(1 if failed else 0)
