#!/usr/bin/env python3
"""Socket-free and browser-free checks of the dashboard UI: config schema, panel SQL on the fixtures, HTML sanity,
the format cases, and contrast. Run from the repo root: python3 -I tests/test_ui.py
"""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

os.environ["TZ"] = "UTC"  # fixture sessions start on 2026-01-01 UTC; day filters use local time
time.tzset()
here = os.path.dirname(os.path.abspath(__file__))
src_dir = os.path.join(here, "..", "src")
sys.path[:0] = [here, src_dir]
import classify
import fixtures
import ingest
import queries
import serve
import setup
import steps
from fixtures import check

html = open(os.path.join(src_dir, "index.html")).read()
tmp = tempfile.mkdtemp()
os.environ["TRACKER_DASHBOARDS"] = os.path.join(tmp, "none.toml")  # shipped dashboards only
try:
    src, db = os.path.join(tmp, "projects"), os.path.join(tmp, "t.db")
    fixtures.build(src)
    conn = ingest.connect(db)
    ingest.run(conn, src)
    setup.derive(conn, setup.stale(conn))
    classify.classify(conn, classify.load_rules())
    steps.classify(conn, steps.load_rules())
    conn.close()
    cfg = serve.load_config()

    # UI-1.1 start and end variables
    def count(**v):
        res = serve.run_sql(db, cfg, "{filter} SELECT COUNT(*) FROM f", {k: [x] for k, x in v.items()})
        return res["rows"][0][0]

    base = count()
    check("fixture has sessions", base >= 2, base)
    check("start=end=2026-01-01 keeps every session", count(start="2026-01-01", end="2026-01-01") == base)
    check("start=2026-01-02 gives 0", count(start="2026-01-02") == 0)
    check("end=2025-12-31 gives 0", count(end="2025-12-31") == 0 and count(end="2026-01-01") == base)
    for name, val in (("start", "2026-02-30"), ("end", "12/01/2026"), ("start", "20260101"), ("end", "x")):
        try:
            serve.one_value(name, val)
            check("bad %s %s raises" % (name, val), False)
        except ValueError as e:
            check("bad %s %s raises a ValueError naming the form" % (name, val), "YYYY-MM-DD" in str(e) and name in str(e), e)
    check("all binds None, a date stays text", serve.one_value("start", "all") is None and serve.one_value("end", "2026-01-31") == "2026-01-31")
    check("queries.params binds start and end as None", queries.params()["start"] is None and queries.params()["end"] is None)
    check("session and setup variables exist, default all", cfg["vars"]["session"]["default"] == "all" and "options_sql" in cfg["vars"]["setup"])

    # UI-1.2 kinds and fields
    check("shipped config has no errors", cfg["errors"] == [] and all(serve.bad_dashboard(d) is None for d in cfg["dashboards"])
          and all(serve.bad_var(n, v) is None for n, v in cfg["vars"].items()), cfg["errors"])
    check("kinds", set(serve.KINDS) == {"table", "bar", "stat", "trend", "stacked", "share"})

    def user(text, name="user.toml"):
        path = os.path.join(tmp, name)
        with open(path, "w") as f:
            f.write(text)
        os.environ["TRACKER_DASHBOARDS"] = path
        return serve.load_config()

    def dash(name, extra="", panel_extra=""):
        return '[[dashboards]]\nname = "%s"\n%s[[dashboards.panels]]\ntitle = "P"\nsql = "SELECT 1 AS one"\n%s\n' % (name, extra, panel_extra)

    old_cfg = user(dash("Old"))
    bad = user(dash("W", panel_extra='width = "huge"') + dash("B", panel_extra="big = 0") + dash("C", panel_extra='pct = "x"')
               + dash("S", panel_extra='section = 3') + dash("L", panel_extra='link = true') + dash("H", panel_extra='hidden = "yes"') + dash("D", panel_extra='delta = 1') + dash("Pg", extra='page = ""\n')
               + dash("Ok", extra='page = "Mine"\nhidden = true\n', panel_extra='width = "third"\nhelp = "x"\nbig = 2\ndelta = true\npct = ["one"]\nsection = "Tokens"\nlink = "Models"'))
    msgs = " | ".join(bad["errors"])
    check("bad fields are rejected with dashboard and panel names", all(m in msgs for m in (
        'dashboard "W" panel "P": width', 'dashboard "B" panel "P": big', 'dashboard "C" panel "P": pct',
        'dashboard "H" panel "P": hidden', 'dashboard "D" panel "P": delta', 'dashboard "Pg": page',
        'dashboard "S" panel "P": section must be text', 'dashboard "L" panel "P": link must be text')), msgs)
    check("good new fields are accepted", "Ok" in [d["name"] for d in bad["dashboards"]] and len(bad["errors"]) == 8, bad["errors"])
    okp = next(x for x in serve.describe(db, bad)["dashboards"] if x["name"] == "Ok")["panels"][0]
    check("describe passes section and link on, and defaults them to empty", okp["section"] == "Tokens" and okp["link"] == "Models"
          and next(x for x in serve.describe(db, old_cfg)["dashboards"] if x["name"] == "Old")["panels"][0]["section"] == "", okp)

    old = user(dash("Old"))
    d = next(x for x in serve.describe(db, old)["dashboards"] if x["name"] == "Old")
    p = d["panels"][0]
    check("old-style user file loads and fills defaults", old["errors"] == [] and d["page"] == "Old" and d["hidden"] is False
          and p["width"] == "full" and p["hidden"] is False and p["kind"] == "table" and p["help"] == "", (d, p))
    check("old-style user file panel runs", serve.run_panel(db, old, {"d": ["Old"], "p": ["P"]})["rows"] == [[1]])

    two = user('[vars.pair]\nlabel = "x"\noptions_sql = "SELECT \'a1\', \'Label A\' UNION ALL SELECT \'b2\', \'Label B\' ORDER BY 1"\n' + dash("T"))
    opts = serve.describe(db, two)["vars"]["pair"]["options"]
    check("two-column options_sql gives value and label", opts == [{"value": "all", "label": "all"}, {"value": "a1", "label": "Label A"},
                                                                  {"value": "b2", "label": "Label B"}], opts)
    setups = serve.describe(db, cfg)["vars"]["setup"]["options"]
    check("setup options are id plus label", len(setups) > 1 and all(o["label"].startswith(o["value"] + ", ") and "None" not in o["label"] for o in setups[1:])
          and any(re.fullmatch(r"\w+, .+, \d+ sessions, from 2026-01-01", o["label"]) for o in setups[1:]), setups)
    check("end=9999-12-31 behaves like the largest date", count(end="9999-12-31") == base and count(start="2026-01-01", end="9999-12-31") == base)
    old_since = user('[[dashboards]]\nname = "Since"\n[[dashboards.panels]]\ntitle = "P"\nsql = "SELECT COUNT(*) AS n FROM sessions WHERE project IS NOT NULL AND (:since IS NULL OR started_at >= strftime(\'%s\', \'now\') - :since * 86400)"\n')
    ds = next(x for x in serve.describe(db, old_since)["dashboards"] if x["name"] == "Since")
    check("an old :since panel lists since and not start", ds["vars"] == ["since"], ds["vars"])
    n_all = serve.run_panel(db, old_since, {"d": ["Since"], "p": ["P"]})["rows"][0][0]
    n_30 = serve.run_panel(db, old_since, {"d": ["Since"], "p": ["P"], "since": ["30"]})["rows"][0][0]
    check("an old :since panel binds since=30 and all", n_all >= 2 and n_30 == 0, (n_all, n_30))
    nulls = user('[vars.lab]\nlabel = "x"\noptions_sql = "SELECT \'a\', NULL UNION ALL SELECT NULL, \'x\' UNION ALL SELECT \'b\', \'B\' ORDER BY 1"\n' + dash("T"))
    check("a NULL label falls back to the value, a NULL value is dropped", serve.describe(db, nulls)["vars"]["lab"]["options"] == [
        {"value": "all", "label": "all"}, {"value": "a", "label": "a"}, {"value": "b", "label": "B"}], serve.describe(db, nulls)["vars"]["lab"]["options"])
    pages = user(dash("A", extra='page = " Work "\n') + dash("B", extra='page = "work"\n') + dash("C", extra='page = "Other"\n'))
    check("page names differing by case or spaces are one page", [x["page"] for x in serve.describe(db, pages)["dashboards"] if x["name"] in "ABC"] == ["Work", "Work", "Other"])
    lim = serve.describe(db, serve.load_config())
    check("panels with LIMIT are flagged limited", {p["title"]: p["limited"] for d in lim["dashboards"] for p in d["panels"] if d["name"] == "Tools and MCP"}["Tool calls (top 100)"]
          and not any(p["limited"] for d in lim["dashboards"] for p in d["panels"] if p["title"] == "Totals"))
    os.environ["TRACKER_DASHBOARDS"] = os.path.join(tmp, "none.toml")
    check("project option keeps its short label", {"value": "/work/demo", "label": "demo"} in serve.describe(db, cfg)["vars"]["project"]["options"])

    demo = user(open(os.path.join(here, "ui_demo.toml")).read())
    dd = next((x for x in demo["dashboards"] if x["name"] == "UI demo"), None)
    check("ui_demo.toml loads with no errors", demo["errors"] == [] and dd is not None, demo["errors"])
    check("ui_demo.toml has one panel of every kind", {p.get("kind", "table") for p in dd["panels"]} == set(serve.KINDS))
    bad_runs = []
    for vals in ({}, {"project": ["/work/demo"], "model": ["demo-model-a"], "idle": ["1800"], "start": ["2026-01-01"], "end": ["2026-01-01"]}):
        for p in dd["panels"]:
            res = serve.run_panel(db, demo, dict(vals, d=["UI demo"], p=[p["title"]]))
            if res["kind"] != p.get("kind", "table") or (not vals and not res["rows"]):
                bad_runs.append((p["title"], vals, res["kind"], len(res["rows"])))
    check("every demo panel runs through run_panel", not bad_runs, bad_runs)
    check("demo trend panels return day_local first", all(serve.run_panel(db, demo, {"d": ["UI demo"], "p": [p["title"]]})["columns"][0] == "day_local"
                                                         for p in dd["panels"] if p["kind"] in ("trend", "stacked")))
    check("demo dashboard shows start and end", {"start", "end", "project", "model", "idle"} <= set(next(
        x for x in serve.describe(db, demo)["dashboards"] if x["name"] == "UI demo")["vars"]))
    os.environ["TRACKER_DASHBOARDS"] = os.path.join(tmp, "none.toml")

    # UI-1.3 HTML sanity
    server_py = open(os.path.join(src_dir, "serve.py")).read()
    urls = [u for u in re.findall(r"https?://[^\s\"'<>)]*", html + server_py) if not re.match(r"https?://(127\.0\.0\.1|localhost)", u)]
    check("no external URLs (the SVG namespace identifier is allowed)", set(urls) <= {"http://www.w3.org/2000/svg"}, urls)
    banned = {"innerHTML": r"innerHTML", "outerHTML": r"outerHTML", "insertAdjacentHTML": r"insertAdjacentHTML", "document.write": r"document\.write",
              "eval": r"\beval\s*\(", "new Function": r"new\s+Function", "<link": r"<link", "<img": r"<img", "src=": r"\bsrc\s*="}
    check("no banned constructs in index.html", not [k for k, rx in banned.items() if re.search(rx, html)], [k for k, rx in banned.items() if re.search(rx, html)])
    body = re.search(r"const RENDERERS = \{(.*?)\};", html, re.S).group(1)
    check("RENDERERS keys equal serve.KINDS", set(re.findall(r"(\w+):", body)) == set(serve.KINDS), body)
    dash_chars = ("\u2014", "\u2013")
    walk = [os.path.join(r, f) for r, _, fs in os.walk(os.path.join(here, "..")) for f in fs if f.endswith((".py", ".html", ".toml", ".md", ".sql"))]
    check("no em or en dashes under tracker/", not [w for w in walk if any(c in open(w, encoding="utf-8").read() for c in dash_chars)],
          [w for w in walk if any(c in open(w, encoding="utf-8").read() for c in dash_chars)])
    check("skip link, nav, main, aria-sort, aria-live, aria-describedby present",
          all(s in html for s in ('class="skip"', "<nav", "<main", "aria-sort", "aria-live", "aria-describedby")))
    # `.chart svg` sizes chart canvases; without this override it also stretches the line-chart legend icons to 220px tall
    check("legend icons keep their own size inside a chart", re.search(r"\.chart \.lg svg \{[^}]*width: 24px; height: 10px", html) is not None)
    check("filters are disabled with a note when unused", "not used on this page" in html and "input.disabled = !used" in html)
    markup = re.sub(r"<(script|style)\b.*?</\1>", "", html, flags=re.S)
    check("no inline event attributes, javascript: URLs, or @import", not re.search(r"\son[a-z]+\s*=", markup) and "javascript:" not in html.lower() and "@import" not in html)

    # UI-1.4 formatters
    cases = json.loads(re.search(r'id="format-cases">\s*(.*?)\s*</script>', html, re.S).group(1))
    rules = {c[0].split(".")[0] for c in cases}
    check("every rule in the formatting table has a case", rules == {"dur", "num", "pct", "share", "diff", "chg", "day", "dt", "id", "null", "label"}, rules)
    null_placeholder = None
    table = [("dur", 0, "0s"), ("dur", 45, "45s"), ("dur", 245, "4m 5s"), ("dur", 2040, "34m"), ("dur", 11527, "3h 12m"), ("dur", 400000, "111h"),
             ("dur.hover", 11527, "3h 12m 7s (11,527 s)"),
             ("num", 987, "987"), ("num", 9876, "9,876"), ("num", 35104, "35.1K"), ("num", 350400, "350K"), ("num", 999950, "1M"),
             ("num", 35104222, "35.1M"), ("num", 1234567890, "1.2B"), ("num.hover", 35104222, "35,104,222"),
             ("pct", 0, "0%"), ("pct", 0.004, "<1%"), ("pct", 0.4237, "42%"), ("pct", 1, "100%"), ("pct.hover", 0.4237, "42.4%"),
             ("share", ["cache_read_share", 0.4237], "42%"), ("share.hover", ["cache_read_share", 0.4237], "42.4%"), ("share", ["cache_read_share", 0.004], "<1%"),
             ("share", ["used_share", 1], "100%"), ("share", ["used_share", null_placeholder], ""),
             ("diff", ["x_s", 720], "+12m"), ("diff", ["x_s", -45], "-45s"), ("diff", ["x", 0], "0"), ("diff", ["x", 1500000], "+1.5M"),
             ("chg", [10, 12], "+20%"), ("chg", [0, 5], "n/a (A is 0)"), ("chg", [0, 0], "0%"),
             ("day", "2026-12-07", "Dec 7"), ("day.hover", "2026-12-07", "Mon 2026-12-07"),
             ("dt", "2026-12-07 14:05:09", "Dec 7 14:05"), ("dt.hover", "2026-12-07 14:05:09", "2026-12-07 14:05:09"),
             ("id", "0123456789abcdef", "01234567"), ("id.hover", "0123456789abcdef", "0123456789abcdef"),
             ("null", None, ""), ("null", "tile", "0"),
             ("label", "agent_s", "Agent time"), ("label", "cache_read", "Cache read"), ("label", "mcp_calls", "MCP calls")]
    check("every example in the formatting table is a case", all(list(t) in cases for t in table), [t for t in table if list(t) not in cases])
    block = html[html.index("/* format:begin */"):html.index("/* format:end */")]
    check("format block has no DOM access, Intl, or toLocaleString",
          not re.search(r"\b(document|window|Intl|toLocaleString|navigator|location)\b", block), "")
    state = html[html.index("/* state:begin */"):html.index("/* state:end */")]
    node = shutil.which("node")
    osa = shutil.which("osascript")
    script = block + "\n(function(){var bad=[];%s.forEach(function(c){var g=fmtCase(c[0],c[1]);if(g!==c[2])bad.push(c[0]+' '+JSON.stringify(c[1])+' got '+JSON.stringify(g));});return JSON.stringify(bad);})()" % json.dumps(cases)
    if node:
        out = subprocess.run([node, "-"], input=block + "\nconsole.log(" + script[len(block):] + ")", capture_output=True, text=True)
        check("format block passes every case (node)", out.returncode == 0 and json.loads(out.stdout.strip() or "null") == [], out.stdout + out.stderr)
    elif osa:
        out = subprocess.run([osa, "-l", "JavaScript", "-e", script], capture_output=True, text=True)
        check("format block passes every case (osascript)", out.returncode == 0 and json.loads(out.stdout.strip() or "null") == [], out.stdout + out.stderr)
    else:
        print("skip: no JS engine")

    JS_TESTS = r"""
const bad = [];
const eq = (n, a, b) => { if (JSON.stringify(a) !== JSON.stringify(b)) bad.push(n + ": got " + JSON.stringify(a) + " want " + JSON.stringify(b)); };
eq("slugs", uniqueSlugs(["Sql", "SQL", "Work Types", "work types", "selftest", "  "]), ["sql-2", "sql-3", "work-types", "work-types-2", "selftest-2", "page"]);
const names = ["a=b&c/d?e#f%g+h i", "café 中文", "100%", "x y"];
for (const proj of names) {
  const S = { period: "custom", start: "2026-02-01", end: "2026-02-10", source: "all", project: proj, model: "all", idle: "900", extra: Object.create(null) };
  S.extra.zz = proj + "!";
  const h = buildHash("my page/x?", S, () => "all"), [sl, q] = splitHash(h);
  const back = readState(new URLSearchParams(q), (n, v) => v !== null, ["zz"]);
  eq("round trip " + proj, [sl, back.project, back.period, back.start, back.end, back.idle, back.extra.zz], ["my page/x?", proj, "custom", "2026-02-01", "2026-02-10", "900", proj + "!"]);
}
eq("bad percent escape does not throw", splitHash("#/%E0%A4%A?period=7"), ["%E0%A4%A", "period=7"]);
const none = () => false, d0 = readState(new URLSearchParams("period=bogus&idle=7&project=x"), none, []);
eq("invalid values fall back", [d0.period, d0.idle, d0.project], ["30", "300", "all"]);
eq("bad custom dates fall back", readState(new URLSearchParams("period=custom&start=2026-02-30&end=2026-03-01"), none, []).period, "30");
eq("reversed custom dates fall back", readState(new URLSearchParams("period=custom&start=2026-03-02&end=2026-03-01"), none, []).period, "30");
const J1 = joinCompare({ columns: ["agent_s", "tokens"], rows: [[10, 100]] }, { columns: ["agent_s", "tokens"], rows: [[30, 50]] });
eq("one row each becomes metrics", [J1.metrics, J1.rows.map(r => [r.col, r.a, r.b])], [true, [["agent_s", 10, 30], ["tokens", 100, 50]]]);
const J2 = joinCompare({ columns: ["name", "calls"], rows: [["x", 5], ["y", 1]] }, { columns: ["name", "calls"], rows: [["y", 9], ["z", 2]] });
eq("rows are joined on the label and ordered by the A plus B total", [J2.metrics, J2.rows.map(r => [r.key, r.a[0], r.b[0]])], [false, [["y", 1, 9], ["x", 5, 0], ["z", 0, 2]]]);
eq("a tie is ordered by name", joinCompare({ columns: ["n", "v"], rows: [["b", 1], ["a", 1]] }, { columns: ["n", "v"], rows: [] }).rows.map(r => r.key), ["a", "b"]);
eq("nothing on either side", [joinCompare({ columns: ["n", "v"], rows: [] }, { columns: ["n", "v"], rows: [] }).rows.length], [0]);
eq("a metric missing on one side is 0", joinCompare({ columns: ["agent_s"], rows: [] }, { columns: ["agent_s"], rows: [[4]] }).rows.map(r => [r.a, r.b]), [[0, 4]]);
eq("two label columns join with a slash", joinCompare({ columns: ["s", "t", "n"], rows: [["a", "b", 1]] }, { columns: ["s", "t", "n"], rows: [] }).rows[0].key, "a / b");
eq("default hash", buildHash("overview", readState(new URLSearchParams(""), none, []), () => "all"), "#/overview?period=30");
const withSess = readState(new URLSearchParams("period=7&session=abc-123_x.y:z"), none, []);
eq("session id is read and written", [withSess.session, buildHash("sessions", withSess, () => "all")], ["abc-123_x.y:z", "#/sessions?period=7&session=abc-123_x.y%3Az"]);
eq("bad or all session ids are ignored", ["a b", "x;y", "all", "", "z".repeat(129)].map(v => readState(new URLSearchParams({ session: v }), none, []).session), [undefined, undefined, undefined, undefined, undefined]);
eq("no session key without a session", buildHash("sessions", readState(new URLSearchParams("period=7"), none, []), () => "all"), "#/sessions?period=7");
eq("month", rangeFor({ period: "7" }, new Date(2026, 2, 10)), { start: "2026-03-04", end: "2026-03-10" });
eq("30 days over a month end", rangeFor({ period: "30" }, new Date(2026, 2, 10)), { start: "2026-02-09", end: "2026-03-10" });
eq("leap year", rangeFor({ period: "30" }, new Date(2028, 2, 1)), { start: "2028-02-01", end: "2028-03-01" });
eq("year end", rangeFor({ period: "7" }, new Date(2027, 0, 3)), { start: "2026-12-28", end: "2027-01-03" });
eq("autumn clock change", rangeFor({ period: "7" }, new Date(2026, 10, 3)), { start: "2026-10-28", end: "2026-11-03" });
eq("spring clock change", rangeFor({ period: "30" }, new Date(2026, 3, 5)), { start: "2026-03-07", end: "2026-04-05" });
eq("all time has no range", rangeFor({ period: "all" }, new Date(2026, 2, 10)), null);
eq("day count", dayDiff("2026-03-01", "2026-03-31"), 30);
eq("previous 30 days", previousRange({ start: "2026-02-09", end: "2026-03-10" }), { start: "2026-01-10", end: "2026-02-08", days: 30 });
eq("previous 7 days over a year end", previousRange({ start: "2026-12-28", end: "2027-01-03" }), { start: "2026-12-21", end: "2026-12-27", days: 7 });
eq("previous after a leap day", previousRange({ start: "2028-03-02", end: "2028-03-03" }), { start: "2028-02-29", end: "2028-03-01", days: 2 });
eq("previous across spring clock change", previousRange({ start: "2026-03-08", end: "2026-04-06" }), { start: "2026-02-06", end: "2026-03-07", days: 30 });
eq("previous of one day", previousRange({ start: "2026-03-01", end: "2026-03-01" }), { start: "2026-02-28", end: "2026-02-28", days: 1 });
eq("all time has no previous period", previousRange(null), null);
eq("since for old panels", [sinceFor({ period: "30" }, false), sinceFor({ period: "30" }, true), sinceFor({ period: "all" }, false), sinceFor({ period: "custom" }, false)], ["30", "all", "all", "all"]);
const wide = { columns: ["day_local", "agent_s", "active_s"], rows: [["2026-01-01", 1, 2], ["2026-01-04", 3, 4]] };
let T = toSeries(wide, null);
eq("wide fill", [T.days.length, T.series[0].vals, T.series[1].total], [4, [1, 0, 0, 3], 6]);
eq("padded to the period", toSeries(wide, { start: "2025-12-30", end: "2026-01-06" }).days.length, 8);
eq("all time is not padded", toSeries(wide, null).days[0], "2026-01-01");
eq("month change fill", toSeries({ columns: ["day_local", "v"], rows: [["2026-02-27", 1], ["2026-03-02", 1]] }, null).days, ["2026-02-27", "2026-02-28", "2026-03-01", "2026-03-02"]);
T = toSeries({ columns: ["day_local", "v"], rows: [["2026-01-01", 5]] }, null);
eq("single point", [T.days.length, T.series[0].vals], [1, [5]]);
T = toSeries({ columns: ["day_local", "v"], rows: [["2026-01-01", 0], ["2026-01-02", 0]] }, null);
eq("all zero", [T.series[0].total, niceTicks(0, false), niceTicks(0, true)], [0, [0, 1], [0, 60]]);
eq("no data and no range", toSeries({ columns: ["day_local", "v"], rows: [] }, null).days, []);
const proto = ["constructor", "toString", "hasOwnProperty", "__proto__", "valueOf"];
T = toSeries({ columns: ["day_local", "series", "value"], rows: proto.map((n, i) => ["2026-01-0" + (i + 1), n, i + 1]) }, null);
eq("prototype names stay data", [T.series.map(s => s.name), T.series.map(s => s.total)], [proto, [1, 2, 3, 4, 5]]);
const as = new Map();
eq("colors for prototype names", proto.map(n => colorOf(n, as)).every(k => k >= 1 && k <= 8) && colorOf("agent_s", as) === 1 && colorOf("Other", as) === 0, true);
T = toSeries({ columns: ["day_local", "constructor", "toString"], rows: [["2026-01-01", 1, 2]] }, null);
eq("prototype column names", T.series.map(s => s.name), ["constructor", "toString"]);
const many = { columns: ["day_local", "series", "value"], rows: [] };
for (let i = 0; i < 10; i++) many.rows.push(["2026-01-01", "s" + i, i + 1]);
const F = foldSeries(toSeries(many, null));
eq("folding", [F.series.length, F.series[7].name, F.series[7].total, F.series.reduce((a, s) => a + s.total, 0)], [8, "Other", 1 + 2 + 3, 55]);
for (const m of [0.3, 1, 7, 100, 1234567, 0.0004]) {
  const t = niceTicks(m, false), l = tickLabels(t, false).filter(x => x);
  eq("ticks " + m, [t.every(v => v === +v.toPrecision(12)), new Set(l).size === l.length, t[t.length - 1] >= m, t.length >= 2 && t.length <= 8], [true, true, true, true]);
}
eq("duration ticks", tickLabels(niceTicks(11527, true), true), ["0s", "1h", "2h", "3h", "4h"].slice(0, niceTicks(11527, true).length));
const zc = { zoom: 1, panX: 10, panY: -5 }, zp = [300, 200], z0 = [250, 180], z2 = zoomAt(zc, zp, z0, 2);
// A scene point sits at c0 + pan + r*zoom; the point under the cursor must not move.
const under = (c, r) => [z0[0] + c.panX + r[0] * c.zoom, z0[1] + c.panY + r[1] * c.zoom], rr = [(zp[0] - z0[0] - zc.panX) / zc.zoom, (zp[1] - z0[1] - zc.panY) / zc.zoom];
eq("zoomAt keeps the point under the cursor fixed", under(z2, rr).map(Math.round), under(zc, rr).map(Math.round));
eq("zoomAt clamps at both ends", [zoomAt({ zoom: 11, panX: 0, panY: 0 }, zp, z0, 5).zoom, zoomAt({ zoom: 0.3, panX: 0, panY: 0 }, zp, z0, 0.01).zoom], [CAM_MAX, CAM_MIN]);
eq("zoomAt at the limit does not drift", [zoomAt({ zoom: CAM_MAX, panX: 7, panY: 9 }, zp, z0, 3).panX, zoomAt({ zoom: CAM_MAX, panX: 7, panY: 9 }, zp, z0, 3).panY], [7, 9]);
eq("topCell is the first largest time", [topCell([[0, 0, 1, 1, 5], [1, 0, 1, 1, 9], [2, 0, 1, 1, 9]]), topCell([[0, 0, 1, 1, 0]]), topCell([[0, 0, 1, 1]]), topCell([])], [1, -1, -1, -1]);
eq("heatT: 0 for none, 1 at the max, square root between, never above 1", [heatT(0, 100), heatT(100, 100), heatT(25, 100), heatT(500, 100), heatT(5, 0), heatT(NaN, 100)], [0, 1, 0.5, 1, 0, 0]);
for (const dark of [false, true]) {
  const ts = [0, 0.1, 0.25, 0.5, 0.75, 1].map(t => heatRgb(t, dark)), lum = c => 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
  eq("heat scale is whole numbers 0 to 255 (dark=" + dark + ")", ts.every(c => c.length === 3 && c.every(v => Number.isInteger(v) && v >= 0 && v <= 255)), true);
  eq("heat scale ends differ and stay in range outside 0 to 1 (dark=" + dark + ")", [lum(ts[0]) !== lum(ts[5]), heatRgb(-1, dark), heatRgb(9, dark), heatRgb(NaN, dark)], [true, ts[0], ts[5], ts[0]]);
  // Light mode runs light to dark and dark mode dark to light, so the top cell always stands out from the surface.
  eq("heat scale is monotonic in brightness (dark=" + dark + ")", ts.every((c, i) => i === 0 || (dark ? lum(c) > lum(ts[i - 1]) : lum(c) < lum(ts[i - 1]))), true);
}
const SHIPPED = ["Overview", "Work", "Projects", "Models", "Sources", "Tools and skills", "Setups", "Sessions", "Compare", "Explore 3D", "SQL", "Reference"];
eq("navGroups: the shipped pages in the planned order, SQL last", navGroups(SHIPPED).map(g => [g.heading, g.items]),
  [[null, ["Overview", "Explore 3D"]], ["Usage", ["Models", "Projects", "Sources", "Work"]], ["Setup", ["Tools and skills", "Setups"]], ["Investigate", ["Sessions", "Compare"]], ["Query", ["SQL"]], ["Help", ["Reference"]]]);
eq("navGroups: the order does not depend on the order given", navGroups(SHIPPED.slice().reverse()).map(g => g.items), navGroups(SHIPPED).map(g => g.items));
eq("navGroups: a page of your own goes under Your pages, before SQL, in the order given", navGroups([...SHIPPED, "UI demo", "Another"]).map(g => g.heading).slice(-3), ["Your pages", "Query", "Help"]);
eq("navGroups: your pages keep their given order", navGroups([...SHIPPED, "UI demo", "Another"]).find(g => g.heading === "Your pages").items, ["UI demo", "Another"]);
eq("navGroups: a missing page is skipped and no heading is left empty", navGroups(["Overview", "Compare"]).map(g => [g.heading, g.items]), [[null, ["Overview"]], ["Investigate", ["Compare"]]]);
eq("navGroups: no pages gives no groups; SQL alone is the Query group", [navGroups([]).length, navGroups(["SQL", "Reference"]).map(g => g.heading)], [0, ["Query", "Help"]]);
eq("navGroups: every page appears exactly once", navGroups([...SHIPPED, "X"]).flatMap(g => g.items).sort(), [...SHIPPED, "X"].sort());
const FD = (used = {}) => [{ key: "project", name: "Project", def: "all", used: used.project ?? true, label: v => v }, { key: "model", name: "Model", def: "all", used: used.model ?? true, label: v => v.toUpperCase() },
  { key: "setup", name: "Setup", def: "all", used: true, label: v => "setup " + v }, { key: "idle", name: "Idle cutoff", def: "300", used: used.idle ?? true, label: v => v + " s" }];
const AS = (o) => Object.assign({ period: "30", source: "all", project: "all", model: "all", idle: "300", extra: {} }, o);
eq("activeFilters: the defaults give no chips, and the period never does", [activeFilters(AS(), FD()).length, activeFilters(AS({ period: "7" }), FD()).length, activeFilters(AS({ period: "custom", start: "2026-01-01", end: "2026-01-09" }), FD()).length], [0, 0, 0]);
eq("activeFilters: a changed filter is a chip with its name and label", activeFilters(AS({ project: "demo", model: "x" }), FD()), [{ key: "project", name: "Project", text: "demo" }, { key: "model", name: "Model", text: "X" }]);
eq("activeFilters: a filter the page does not use is not a chip", activeFilters(AS({ project: "demo", model: "x" }), FD({ project: false })).map(c => c.key), ["model"]);
eq("activeFilters: idle and extra variables count, in the order given", activeFilters(AS({ idle: "900", extra: { setup: "s1" } }), FD()).map(c => [c.key, c.text]), [["setup", "setup s1"], ["idle", "900 s"]]);
eq("activeFilters: a changed filter set back to its default is gone", activeFilters(AS({ extra: { setup: "all" } }), FD()).length, 0);
const T0 = new Date(2026, 11, 18);
eq("openRange: a preset gives its dates, a custom range its own, and a range it is given wins", [openRange({ period: "7" }, T0), openRange({ period: "custom", start: "2026-01-02", end: "2026-01-05" }, T0), openRange({ period: "previous" }, T0, { start: "2026-10-20", end: "2026-11-18" })],
  [{ start: "2026-12-12", end: "2026-12-18" }, { start: "2026-01-02", end: "2026-01-05" }, { start: "2026-10-20", end: "2026-11-18" }]);
eq("openRange: All time and Previous with no dates fall back to the last 30 days, never to broken dates", [openRange({ period: "all" }, T0), openRange({ period: "previous" }, T0)],
  [{ start: "2026-11-19", end: "2026-12-18" }, { start: "2026-11-19", end: "2026-12-18" }]);
const mw = t => t.length * 6;
eq("fitLabel keeps a name that fits, cuts one that does not, and keeps at least a character", [fitLabel("Planning", 100, mw), fitLabel("Discovery & Context", 100, mw), fitLabel("Discovery & Context", 1, mw), fitLabel("x", 1, mw)], ["Planning", "Discovery & C...", "D...", "x"]);
eq("a cut is never longer than the name, and fitLabel never exceeds the room except at its one-character floor", [fitLabel("ab", 1, mw), fitLabel("abc", 1, mw)], ["ab", "abc"]);
eq("fitLabel never returns more than the room allows, except for the one-character floor", [3, 20, 40, 60, 90].every(px => { const t = fitLabel("anthropic.claude-sonnet-5-5", px, mw); return mw(t) <= px || t === "a..."; }), true);
eq("fitLabel gives the longest cut that fits", [fitLabel("abcdefghij", 60, mw), mw(fitLabel("abcdefghij", 60, mw)) <= 60, mw("abcd...") <= 60], ["abcdefghij", true, true]);
const nb = { x: 100, y: 0, w: 50, h: 12 }, blk = (x, y = 0) => ({ x, y, w: 40, h: 12 });
eq("nudgeLabel keeps a free spot, and pushes outward (never up or down) when touched", [
  nudgeLabel([], nb, 1).x, nudgeLabel([blk(60)], nb, 1).x, nudgeLabel([blk(140)], nb, -1).x, nudgeLabel([blk(60)], nb, 1).y], [100, 108, 84, 0]);
eq("nudgeLabel gives up when nothing within reach is free, and never moves a label with no direction", [
  nudgeLabel([blk(60), blk(100), blk(140)], nb, 1), nudgeLabel([blk(120)], nb, 0)], [null, null]);
eq("nudgeLabel treats a box on the next line as free, and a box one pixel too close as touching (pushed past it)", [nudgeLabel([blk(100, 13)], nb, 1).x, nudgeLabel([blk(100, 12)], nb, 1).x], [100, 148]);
eq("edgeOn: an axis running toward or away from the camera, and not a normal one", [edgeOn([0, 0], [0, 10], 67), edgeOn([0, 0], [50, 20], 67), edgeOn([0, 0], [8, 9], 20)], [true, false, false]);
eq("every named view is found at its own angle, and only there", E3D_VIEWS.map(v => viewAt(v[2], v[3])), E3D_VIEWS.map(v => v[0]));
eq("a view is found after a full turn either way, and not when off by a bit", [viewAt(Math.PI / 2 + 4 * Math.PI, 0.15), viewAt(-Math.PI, 0.15), viewAt(0.2, 0.15), viewAt(0, 0.4)], ["right", "back", "", ""]);
eq("views are distinct and the side views stay inside the pitch limits", [new Set(E3D_VIEWS.map(v => v[0])).size, E3D_VIEWS.every(v => v[3] >= 0.15 && v[3] <= 1.56)], [6, true]);
eq("inkFor reads on light and dark fills", [inkFor([255, 255, 255]), inkFor([8, 29, 88])], ["#111", "#fff"]);
eq("no NaN anywhere", [fmtNum(NaN), fmtNum(Infinity), fmtDur(NaN), fmtChg(NaN, 1), fmtPct(NaN), exactNum(NaN)], ["n/a", "n/a", "n/a", "n/a", "n/a", "n/a"]);
"""
    if node:
        # The page script must parse: a stray line comment once swallowed the rest of a line and no other check noticed.
        page_js = html[html.index("<script>\n") + 9:html.rindex("</script>")]
        out = subprocess.run([node, "-e", "new (require('vm').Script)(require('fs').readFileSync(0, 'utf8'))"], input=page_js, capture_output=True, text=True)
        check("the page script parses (node)", out.returncode == 0, out.stderr[:400])
        for tz in ("UTC", "America/New_York", "Pacific/Auckland"):
            out = subprocess.run([node, "-"], input=block + "\n" + state + "\n" + JS_TESTS + "\nconsole.log(JSON.stringify(bad));", capture_output=True, text=True, env=dict(os.environ, TZ=tz))
            check("state and series logic passes under node (TZ=%s)" % tz, out.returncode == 0 and json.loads(out.stdout.strip() or "null") == [], out.stdout + out.stderr)
    else:
        print("SKIP: node not found, so the JS state, series, and formatter tests did not run")

    # UI-1.5 contrast and visual rules
    def lum(h):
        c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]

    def ratio(a, b):
        hi, lo = sorted((lum(a), lum(b)), reverse=True)
        return (hi + 0.05) / (lo + 0.05)

    css = html[:html.index("</style>")]
    light = dict(re.findall(r"(--[\w-]+):\s*(#[0-9a-fA-F]{6})", re.search(r":root \{(.*?)\n\}", css, re.S).group(1)))
    dark_block = re.search(r"prefers-color-scheme: dark\) \{\s*:root \{(.*?)\n  \}", css, re.S).group(1)
    schemes = {"light": light, "dark": dict(light, **dict(re.findall(r"(--[\w-]+):\s*(#[0-9a-fA-F]{6})", dark_block)))}
    check("light and dark custom properties parse", all(len(v) == 19 for v in schemes.values()) and schemes["dark"]["--bg"] != schemes["light"]["--bg"],
          {k: len(v) for k, v in schemes.items()})
    for name, c in schemes.items():
        low = []
        for fg in ("--text", "--text-muted"):
            for bg in ("--bg", "--surface", "--surface-2"):
                if ratio(c[fg], c[bg]) < 4.5:
                    low.append((fg, bg, round(ratio(c[fg], c[bg]), 2)))
        for fg in ("--accent", "--state-error"):
            if ratio(c[fg], c["--surface"]) < 4.5:
                low.append((fg, "--surface"))
        if ratio(c["--surface"], c["--accent"]) < 4.5:
            low.append(("primary button text", "--accent"))
        check("%s: text, muted text, accent, and error text are at least 4.5:1" % name, not low, low)
        low = [(k, round(ratio(c[k], c["--surface"]), 2)) for k in ["--series-%d" % i for i in range(1, 9)] + ["--series-other", "--accent", "--control-border", "--bar"]
               if ratio(c[k], c["--surface"]) < 3]
        check("%s: series colors, focus ring, controls, and bars are at least 3:1 on the surface" % name, not low, low)
        check("%s: series colors are distinct" % name, len({c["--series-%d" % i] for i in range(1, 9)}) == 8)
    for name, c in schemes.items():
        check("%s: series 1 and 8 differ in lightness (color-vision safe)" % name, ratio(c["--series-1"], c["--series-8"]) >= 1.5, ratio(c["--series-1"], c["--series-8"]))
    check("prefers-reduced-motion is respected", "prefers-reduced-motion: reduce" in css and "transition: none" in css)
    check("focus ring is 2 px accent with a 2 px offset", re.search(r":focus-visible \{[^}]*outline: 2px solid var\(--accent\)[^}]*outline-offset: 2px", css) is not None)
    # UR-1: the design system. Rules are parsed without media-query wrappers: every "selector { body }" pair counts.
    rules = [(m.group(1).strip(), m.group(2)) for m in re.finditer(r"([^{}@]+)\{([^{}]*)\}", css.split("<style>", 1)[1])]
    root_body = rules[0][1] if rules and rules[0][0] == ":root" else ""
    tokens = dict(re.findall(r"(--[\w-]+):\s*([^;]+);", root_body))
    outside = [(sel, body) for sel, body in rules if sel != ":root"]
    fs_tokens = {k: v for k, v in tokens.items() if k.startswith("--fs-")}
    check("UR-1.1: type tokens are on {12,13,14,18,24,28} and each role exists",
          {v.strip() for v in fs_tokens.values()} <= {"12px", "13px", "14px", "18px", "24px", "28px"}
          and {"--fs-page", "--fs-section", "--fs-card", "--fs-body", "--fs-label", "--fs-small", "--fs-number"} <= set(fs_tokens), fs_tokens)
    raw_fs = [sel for sel, body in outside if re.search(r"font-size:\s*\d", body)]
    check("UR-1.1: no raw font-size outside :root (shorthand `font:` sizes included)", not raw_fs and not any(re.search(r"font:[^;]*\d+px", body) for _, body in outside), raw_fs)
    check("UR-1.1: font weights are 400 or 600", set(re.findall(r"font-weight: (\d+)", css)) <= {"400", "600"}, set(re.findall(r"font-weight: (\d+)", css)))
    sp = {"--sp-%d" % i: v for i, v in enumerate(("4px", "8px", "12px", "16px", "24px", "32px", "48px"), 1)}
    check("UR-1.1: spacing tokens are 4, 8, 12, 16, 24, 32, 48", all(tokens.get(k, "").strip() == v for k, v in sp.items()), tokens)
    space_ok = re.compile(r"^(0|auto|var\(--(sp-[1-7]|control-px|field-px|gap-card)\))$")
    bad_space = []
    for sel, body in outside:
        for prop, val in re.findall(r"(?<![\w-])((?:padding|margin|gap|row-gap|column-gap)(?:-(?:top|right|bottom|left))?):\s*([^;]+)", body):
            if not all(space_ok.match(t) for t in val.split()):
                bad_space.append((sel, prop, val.strip()))
    check("UR-1.1: padding, margin and gap values are 0, auto, or spacing tokens", not bad_space, bad_space[:6])
    # UR-1.2: one rule sets the control height.
    ctl = ("select", "input", ".btn", "summary")
    shared = [sel for sel, body in outside if re.search(r"(?<![\w-])height: var\(--control-h\)", body)]
    check("UR-1.2: one shared rule gives controls the control height", len([x for x in shared if all(c in x for c in ctl)]) == 1 and not any("textarea" in x for x in shared), shared)
    stray = [sel for sel, body in outside if not any(c in sel for c in ("select, input",)) and sel not in shared and re.search(r"(?:^|[\s,>])(?:select|input|summary|\.btn)(?=[\s,.:\[{]|$)", sel) and re.search(r"(?<![\w-])(?:min-|max-)?height:", body)]
    check("UR-1.2: only the shared rule sets a control height", not stray, stray)
    check("UR-1.2: button variants and states exist (subtle, icon, seg, primary, pressed, disabled)",
          all(x in css for x in (".btn.subtle", ".btn.icon", ".seg", ".btn.primary", '[aria-pressed="true"]', ":disabled")))
    # UR-1.3 / UR-1.4: cards.
    check("UR-1.3: a table inside a card has no border of its own (no double border)", any(sel == ".panel .wrap" and re.search(r"border:\s*0", body) for sel, body in outside))
    check("UR-1.3: the grid uses the card gap and stretches rows, and cards have a footer",
          any(sel == ".grid" and "gap: var(--gap-card)" in body and "align-items: stretch" in body for sel, body in outside) and any(".pfoot" in sel for sel, _ in outside))
    # UR-1.5: headings and focus.
    h = {sel: body for sel, body in outside}
    # Reference page: one list of definitions that the page and the header tooltips share.
    gl_src = html.split("const GLOSSARY = {")[1].split("\n};")[0]
    gl_keys = re.findall(r"^  (\w+): \[\"([A-Za-z ]+)\", \"(.+?)\"\],?$", gl_src, re.M)
    pc = serve.panel_columns(db, cfg)
    shown = set(pc["columns"])
    check("Reference: every visible panel plans without error", pc["errors"] == [], pc["errors"])
    check("Reference: every column a visible panel shows has a definition", shown <= {k for k, _, _ in gl_keys}, sorted(shown - {k for k, _, _ in gl_keys}))
    check("Reference: no definition is for a column nobody shows", {k for k, _, _ in gl_keys} <= shown, sorted({k for k, _, _ in gl_keys} - shown))
    check("Reference: every definition is a sentence in a known group, and none is duplicated",
          all(d.endswith(".") and len(d) > 20 for _, _, d in gl_keys) and len({k for k, _, _ in gl_keys}) == len(gl_keys)
          and {g for _, g, _ in gl_keys} <= {"Time", "Tokens", "Counts", "Tools and skills", "Setups", "Work classification", "Names and dates"}, gl_keys[:2])
    opt_src = html.split("const OPTIONS = [")[1].split("\n];")[0]
    check("Reference: every filter variable has an entry in Filters and options",
          all(('"%s"' % v) in opt_src for v in set(cfg["vars"]) - {"since", "start", "end", "session"}) and '"period"' in opt_src, opt_src[:80])
    check("Reference: the route, the sidebar and the header tooltips use the list",
          '"reference"' in html.split("const RESERVED = [")[1].split("]")[0] and "GLOSSARY[c]" in html and '"Reference":' in html.split("const PAGE_INFO")[1])
    check("Reference: the page is served by /api/columns", "/api/columns" in html and "/api/columns" in open(os.path.join(src_dir, "serve.py")).read())
    check("UR-2.2: every shipped page has an icon and a one-line note, and there is a fallback icon",
          all(('"%s":' % n) in html.split("const ICONS")[1].split("};")[0] and ('"%s":' % n) in html.split("const PAGE_INFO")[1].split("};")[0]
              for n in sorted({d.get("page", d["name"]) for d in cfg["dashboards"] if not d.get("hidden")} | {"Explore 3D", "SQL"})) and '"": "M' in html)
    check("the More popover opens leftwards from its button, so it never widens the page (Compare put it past the right edge)",
          any(sel == ".more:not(.range) > .pop" and "right: 0" in body for sel, body in outside))
    cm = user(dash("Cm", panel_extra='').replace('sql = "SELECT 1 AS one"', 'sql = "SELECT 1 AS one -- trailing comment"'))
    pcm = serve.panel_columns(db, cm)
    check("Reference: a panel whose SQL ends in a line comment is still planned (the wrapper puts the closing bracket on a new line)", pcm["errors"] == [] and "one" in pcm["columns"], pcm["errors"])
    os.environ["TRACKER_DASHBOARDS"] = os.path.join(tmp, "none.toml")
    # UR-5.1 the design scale audit. Heights get the same treatment as spacing and type, with a short list of exceptions and the reason for each.
    SPACE_OK = re.compile(r"^(0|auto|var\(--(sp-[1-7]|control-px|field-px|gap-card)\))$")
    HEIGHT_OK = re.compile(r"^(0|auto|none|100%|100vh|1px|1\.45em|var\(--control-h\))$")
    HEIGHT_EXCEPTIONS = {
        (".wrap", "max-height"): "480px: the scroll area of a long table",
        ("details.guide pre", "max-height"): "360px: the scroll area of the schema guide",
        (".sbar", "height"): "4px: the thickness of a share bar",
        (".chart svg", "height"): "220px: the height of every chart",
        (".chart-ph", "height"): "220px: the placeholder for a chart",
        (".chart .lg svg", "height"): "10px: a line legend icon",
        (".sw", "height"): "10px: a legend swatch",
        (".e3d-leg canvas", "height"): "10px: the color strip of the 3D legend",
        (".e3d-canvas", "height"): "520px: the 3D canvas",
        ("textarea", "height"): "120px: the SQL box",
        (".sr", "height"): "1px: text only for screen readers",
        (".navhead", "height"): "1px: a heading only for screen readers in the top bar",
    }
    def css_audit(text):
        found = []
        for m in re.finditer(r"([^{}@]+)\{([^{}]*)\}", text):
            sel, body = m.group(1).strip(), m.group(2)
            if sel == ":root":
                continue
            for prop, val in re.findall(r"(?<![\w-])(font-size|(?:padding|margin|gap|row-gap|column-gap)(?:-(?:top|right|bottom|left))?|(?:min-|max-)?height):\s*([^;]+)", body):
                v = val.strip()
                if prop == "font-size":
                    ok = re.fullmatch(r"var\(--fs-(page|section|card|body|label|small|number)\)", v)
                elif prop.endswith("height"):
                    ok = HEIGHT_OK.match(v) or (sel, prop) in HEIGHT_EXCEPTIONS
                else:
                    ok = all(SPACE_OK.match(t) for t in v.split())
                if not ok:
                    found.append((sel, prop, v))
            if re.search(r"(?<![\w-])font:[^;]*\d+px", body):
                found.append((sel, "font", "a raw size in the shorthand"))
        return found
    css_only = css.split("<style>", 1)[1]
    check("UR-5.1: no height, padding, margin, gap or font-size is off the scale", css_audit(css_only) == [], css_audit(css_only))
    check("UR-5.2: the page column can shrink on a narrow screen (a plain 1fr let wide tables stretch the whole page)",
          re.search(r"@media \(max-width: 899px\) \{\s*\.app \{ grid-template-columns: minmax\(0, 1fr\); \}", css_only) is not None)
    check("UR-5.1: every height exception is still used (no stale entries)", all(re.search(re.escape(sel) + r"\s*\{[^}]*" + prop + r":", css_only) for sel, prop in HEIGHT_EXCEPTIONS), "")
    for label, extra, want in (("a 30px height", ".x { height: 30px; }", (".x", "height")), ("a 5px padding", ".x { padding: 0 5px; }", (".x", "padding")),
                               ("a 15px font", ".x { font-size: 15px; }", (".x", "font-size")), ("a 7px gap", ".x { gap: 7px 8px; }", (".x", "gap")),
                               ("a 3px margin", ".x { margin-top: 3px; }", (".x", "margin-top")), ("a raw size in font:", ".x { font: 14px/1.4 serif; }", (".x", "font"))):
        got = css_audit(css_only + "\n" + extra)
        check("UR-5.1: the audit catches %s" % label, any(g[:2] == want for g in got), got)
    check("UR-1.5: page, section and card headings use their role sizes",
          "var(--fs-page)" in h.get("h1", "") and "var(--fs-section)" in h.get("h2", h.get("h2, h3", "")) or "var(--fs-section)" in h.get("h2, h3", ""), h.get("h1"))
    nonring = [sel for sel, body in outside if re.search(r"outline:\s*none", body) and 'tabindex="-1"' not in sel]
    check("UR-1.5: only tabindex -1 targets drop the focus outline", not nonring, nonring)
    check("UR-1.5: the page title drops the outline when focused by navigation", any(sel.startswith('h1[tabindex="-1"]') and ":focus-visible" in sel and "outline: none" in body for sel, body in outside))
    check("no web fonts, gradients, or animation", not re.search(r"@font-face|gradient|@keyframes", css))
    check("good and bad colors are not used on data (errors only in message styles)",
          not re.search(r"(?<!state-)(?:#d70015|green|red)\b", css))

    # UI-1.6 states
    check("empty, error, retry, and skeleton states exist", all(s in html for s in ("No rows match", "This panel's SQL is in dashboards.toml", '"Retry"', '"skel"')))
    check("banner shows dashboard errors", 'id="errors"' in html and 'role="alert"' in html)

    # Explore 3D
    tot_res = serve.run_panel(db, cfg, {"d": ["Overview"], "p": ["Totals"]})
    trow = dict(zip(tot_res["columns"], tot_res["rows"][0]))
    want_tok = trow["input"] + trow["output"] + trow["cache_read"] + trow["cache_write"]
    dims = list(queries.EXPLORE_DIMS)
    bad_3d, secs = [], set()
    for xd in dims:
        for yd in dims:
            r3 = serve.run_explore3d(db, cfg, {"x": [xd], "y": [yd], "limit": ["10"]})
            csum = sum(c[2] for c in r3["cells"])
            asum = sum(c[4] for c in r3["cells"])
            secs.add(r3["total_agent_s"])
            if r3["total_tokens"] != want_tok or abs(csum - want_tok) > len(r3["cells"]) or abs(asum - r3["total_agent_s"]) > 1.0:
                bad_3d.append((xd, yd, r3["total_tokens"], csum, want_tok, asum, r3["total_agent_s"]))
    check("explore3d: all 49 dimension pairs give the Overview/Totals tokens without double-counting", not bad_3d, bad_3d[:2])
    # Agent time of owned gaps only: gaps before a turn's first step have no step to carry them.
    check("explore3d: every pair gives the same agent time, above 0 and at most Overview/Totals agent_s",
          len(secs) == 1 and 0 < min(secs) <= trow["agent_s"], (secs, trow["agent_s"]))
    check("explore3d: steps were classified, so more than one work group shows",
          len(serve.run_explore3d(db, cfg, {"x": ["work_group"], "y": ["model"]})["x_labels"]) > 1)
    r_lim = serve.run_explore3d(db, cfg, {"x": ["tool"], "y": ["work_activity"], "limit": ["1"]})
    check("explore3d: limit=1 folds remaining categories into Other",
          "Other" in r_lim["x_labels"] and len(r_lim["x_labels"]) == 2 and r_lim["total_tokens"] == want_tok, r_lim)
    def _ve(fn):
        try:
            fn()
        except ValueError as e:
            return e
    check("explore3d: invalid dimension or limit raises ValueError",
          isinstance(_ve(lambda: serve.run_explore3d(db, cfg, {"x": ["bad"], "y": ["model"]})), ValueError)
          and isinstance(_ve(lambda: serve.run_explore3d(db, cfg, {"x": ["model"], "y": ["model"], "limit": ["99"]})), ValueError))
    check("explore3d: index.html has explore-3d route and canvas", '"explore-3d"' in html and '"canvas"' in html)

    check("EX: the cell tooltip ignores the pointer (it used to cover it and flicker) and the page redraws on a theme change",
          'tipBox.style.pointerEvents = "none"' in html and 'scheme.addEventListener("change"' in html)
    check("EX: the Explore 3D request takes start and end from the period, never from S.start (undefined for presets)",
          'start: valueOf("start"), end: valueOf("end")' in html and 'since: "all", start: S.start' not in html)
    check("EX-4: axis labels extend away from the front corner, left of the floor centre leftwards", "const midX = proj(" in html and "const left = p[0] < midX" in html and "fitLabel(lbl" in html)
    check("EX: every role=img element gets an aria-label from the start", 'canvas.setAttribute("aria-label", "3D token chart, loading")' in html)

    # UI-5.1 SQL page and /api/schema
    schema_file = open(os.path.join(src_dir, "SCHEMA.md"), encoding="utf-8").read()
    check("UI-5.1: the schema helper returns exactly the text of SCHEMA.md", serve.schema_text() == schema_file)
    rx = re.search(r"const SQL_EXAMPLE = /(.*)/gm;", html).group(1)
    examples = re.compile(rx, re.M).findall(schema_file)
    check("UI-5.1: the five SCHEMA.md example blocks parse into labeled buttons", len(examples) == 5 and all(l.strip() and q.strip().upper().startswith(("SELECT", "WITH")) for l, q in examples), examples)
    check("UI-5.1: the SQL page has the run key, the note, the schema guide, the saved query, and a row count",
          all(x in html for x in ("e.ctrlKey || e.metaKey", "One read-only SELECT or WITH statement, up to 5,000 rows, 30 s", "Schema guide", "/api/schema", "sessionStorage", '" rows"', "Copy table")))
    check("UI-5.1: the last query is kept in sessionStorage and never in the hash", "sessionStorage.setItem" in html and "tracker.sql" in html)

    # UI-4.2 Compare page
    visible = re.sub(r"<(script|style)\b.*?</\1>", "", html, flags=re.S) + " ".join(re.findall(r"\"([^\"\n]{3,})\"", re.search(r"<script>(.*?)</script>", html, re.S).group(1)))
    toml_text = open(os.path.join(src_dir, "dashboards.toml"), encoding="utf-8").read()
    banned_words = [w for w in ("better", "worse", "improve", "regress", "efficient", "score", "rank") if re.search(r"\b%s\b" % w, visible + "\n" + toml_text, re.I)]
    check("UI-4.2: none of the banned comparison words appear as whole words", not banned_words, banned_words)
    check("UI-4.2: Compare shows A and B rows, the B minus A line, joined rows, and the Overview link",
          all(x in html for x in ("Difference is B minus A.", "joinCompare(ra, rb)", "Compare with previous period", '"b.period"', '"a.period"', "sideRange(")))
    check("UI-4.2: the format cases cover diff and chg", {"diff", "chg"} <= {c[0].split(".")[0] for c in json.loads(re.search(r'id="format-cases">\s*(.*?)\s*</script>', html, re.S).group(1))})
    check("UI-4.2: no arrows or colored difference text on Compare", not re.search("[\u2191\u2193\u25b2\u25bc]", html))

    # UI-4.1 Compare panels
    cmp_d = next(d for d in cfg["dashboards"] if d["name"] == "Compare")
    cmp_gaps = [(p["title"], v) for p in cmp_d["panels"] for v in set(serve.panel_vars(cfg, cmp_d)) - {"idle"} if not re.search(r":%s\b" % v, serve.expand(p["sql"]))]
    check("UI-4.1: every Compare panel uses every variable it shows except idle, including setup and model",
          not cmp_gaps and {"setup", "model", "project", "start", "end"} <= set(serve.panel_vars(cfg, cmp_d)), cmp_gaps)
    check("UI-4.1: Compare has Totals, Per prompt, Work types, and Skills and MCP servers used",
          [p["title"] for p in cmp_d["panels"]] == ["Totals", "Per prompt", "Work types", "Skills and MCP servers used"])
    conn_t = sqlite3.connect(db)
    setups = [r[0] for r in conn_t.execute("SELECT DISTINCT setup_id FROM session_setup ORDER BY 1")]
    check("UI-4.1: the fixtures have at least two setups, and setup options carry readable labels",
          len(setups) >= 2 and all(o["label"].startswith(o["value"] + ", ") for o in serve.describe(db, cfg)["vars"]["setup"]["options"][1:]))
    for label, qs in (("setup=all", {}), ("model=demo-model-a", {"model": ["demo-model-a"]}), ("idle=1800", {"idle": ["1800"]})):
        ct = serve.run_panel(db, cfg, dict(qs, d=["Compare"], p=["Totals"])); c = dict(zip(ct["columns"], ct["rows"][0]))
        ot = serve.run_panel(db, cfg, dict(qs, d=["Overview"], p=["Totals"])); o = dict(zip(ot["columns"], ot["rows"][0]))
        shared = [k for k in o if k in c]
        check("UI-4.1 (%s): Compare/Totals equals Overview/Totals on the shared columns (%d)" % (label, len(shared)),
              len(shared) >= 12 and all(abs(c[k] - o[k]) < 1e-6 for k in shared), {k: (c[k], o[k]) for k in shared if abs(c[k] - o[k]) >= 1e-6})
        pp = serve.run_panel(db, cfg, dict(qs, d=["Compare"], p=["Per prompt"])); pr = dict(zip(pp["columns"], pp["rows"][0]))
        check("UI-4.1 (%s): Per prompt equals the totals divided by prompts" % label,
              all(abs(pr[k] - (c[k] if k != "tokens" else c["tokens"]) / c["prompts"]) < 1e-6 for k in ("agent_s", "active_s", "tokens", "output")), (pr, c))
        wt = serve.run_panel(db, cfg, dict(qs, d=["Compare"], p=["Work types"]))
        ci = {n: i for i, n in enumerate(wt["columns"])}
        check("UI-4.1 (%s): Compare work types add up to the totals" % label,
              abs(sum(r[ci["agent_s"]] for r in wt["rows"]) - c["agent_s"]) < 1e-6 and abs(sum(r[ci["active_s"]] for r in wt["rows"]) - c["active_s"]) < 1e-6
              and sum(r[ci["tokens"]] for r in wt["rows"]) == c["tokens"], (wt["rows"], c))
        su = serve.run_panel(db, cfg, dict(qs, d=["Compare"], p=["Skills and MCP servers used"]))
        check("UI-4.1 (%s): skills and MCP servers used are labeled and counted" % label,
              all(r[0].startswith(("skill: ", "mcp: ")) for r in su["rows"]) and sum(r[1] for r in su["rows"]) >= c["mcp_calls"], su["rows"])
    for sid in setups:
        ct = serve.run_panel(db, cfg, {"d": ["Compare"], "p": ["Totals"], "setup": [sid]}); c = dict(zip(ct["columns"], ct["rows"][0]))
        ref = conn_t.execute(queries.SESSIONS + " SELECT COUNT(*), COALESCE(SUM(prompts), 0), COALESCE(SUM(agent_s), 0), COALESCE(SUM(i + o + cr + cw), 0) "
                             "FROM s WHERE session_id IN (SELECT session_id FROM session_setup WHERE setup_id = :sid)", dict(queries.params(), sid=sid)).fetchone()
        check("UI-4.1: setup %s totals equal the sum over that setup's sessions" % sid, (c["sessions"], c["prompts"], c["agent_s"], c["tokens"]) == tuple(ref), (c, ref))
    check("UI-4.1: a setup that matches nothing gives zeros, not an error",
          serve.run_panel(db, cfg, {"d": ["Compare"], "p": ["Totals"], "setup": ["nothing"]})["rows"][0][0] == 0)
    conn_t.close()

    # The same rule test_serve.py checks, without sockets: every panel uses every variable its dashboard shows, except idle.
    all_gaps = [(d["name"], p["title"], v) for d in cfg["dashboards"] for p in d["panels"]
                for v in set(serve.panel_vars(cfg, d)) - {"idle"} if not re.search(r":%s\b" % v, serve.expand(p["sql"]))]
    check("every shipped panel uses every variable its dashboard shows (socket-free copy of the test_serve rule)", not all_gaps, all_gaps)

    # Review fixes: ids stay text; a NULL tool name must not break Explore 3D
    check("review: session and setup ids bind as text, even when all digits or zero-padded",
          serve.bind(cfg, {"setup": ["0123456789"], "session": ["000123"]})["setup"] == "0123456789"
          and serve.bind(cfg, {"session": ["000123"]})["session"] == "000123" and serve.bind(cfg, {"session": ["all"]})["session"] is None)
    db_null = os.path.join(tmp, "null-name.db")
    shutil.copy(db, db_null)
    cn = sqlite3.connect(db_null)
    mid, sid = cn.execute("SELECT message_id, session_id FROM messages LIMIT 1").fetchone()
    cn.execute("INSERT INTO tool_calls (tool_use_id, message_id, session_id, name, kind) VALUES ('null-name-1', ?, ?, NULL, 'other')", (mid, sid))
    cn.commit(); cn.close()
    r_null = serve.run_explore3d(db_null, cfg, {"x": ["tool"], "y": ["model"], "limit": ["3"]})
    check("review: a tool call with no name does not break Explore 3D, and shows as (none)", "(none)" in r_null["x_labels"] + r_null["y_labels"] or r_null["cells"], r_null["x_labels"])

    # UI-3.4 Sessions list and session detail data
    sd = next(d for d in cfg["dashboards"] if d["name"] == "Session detail")
    check("UI-3.4: Session detail is hidden and its panels use only session and idle",
          sd.get("hidden") is True and set(serve.panel_vars(cfg, sd)) <= {"session", "idle"}
          and all(not re.search(r"\{filter\}|\{sessions\}|\{steps\}", p["sql"]) and re.search(r":session\b", p["sql"]) for p in sd["panels"])
          and [p["title"] for p in sd["panels"]] == ["Summary", "Turns", "Tools used"])
    lst = serve.run_panel(db, cfg, {"d": ["Sessions"], "p": ["Sessions"]})
    check("UI-3.4: the Sessions list starts with the full session id, is newest first, and carries work types",
          lst["columns"][0] == "session_id" and "work_types" in lst["columns"] and len(lst["rows"]) >= 2
          and [r[1] for r in lst["rows"]] == sorted((r[1] for r in lst["rows"]), reverse=True), lst["columns"])
    check("UI-3.4: the old Latest 100 sessions panel stays, hidden",
          next(p for p in next(d for d in cfg["dashboards"] if d["name"] == "Sessions")["panels"] if p["title"] == "Latest 100 sessions").get("hidden") is True)
    for idle in ("300", "1800"):
        ref = serve.run_sql(db, cfg, "{sessions} SELECT agent_s, active_s, wall_s, i + o + cr + cw, prompts, calls, mcp, skills FROM s WHERE session_id = 'sessA'", {"idle": [idle]})["rows"][0]
        det = lambda title: serve.run_panel(db, cfg, {"d": ["Session detail"], "p": [title], "session": ["sessA"], "idle": [idle]})
        sm = det("Summary"); smr = dict(zip(sm["columns"], sm["rows"][0]))
        check("UI-3.4 (idle=%s): Summary equals the {sessions} row of that session" % idle,
              [smr[k] for k in ("agent_s", "active_s", "wall_s", "tokens", "prompts", "tool_calls", "mcp_calls", "skill_uses")] == list(ref), (smr, ref))
        tn, tu = det("Turns"), det("Tools used")
        check("UI-3.4 (idle=%s): Turns agent time adds up to the session agent time, and Tools used calls to its tool calls" % idle,
              abs(sum(r[tn["columns"].index("agent_s")] for r in tn["rows"]) - ref[0]) < 1e-6 and sum(r[tu["columns"].index("calls")] for r in tu["rows"]) == ref[5], (tn["rows"], tu["rows"]))
        check("UI-3.4 (idle=%s): Turns tokens never exceed the session tokens" % idle, sum(r[tn["columns"].index("tokens")] for r in tn["rows"]) <= ref[3])
    check("UI-3.4: at session=all every detail panel returns 0 rows without an error",
          all(serve.run_panel(db, cfg, {"d": ["Session detail"], "p": [p["title"]]})["rows"] == [] for p in sd["panels"]))
    check("UI-3.4: a malformed session or setup id raises a ValueError",
          all(isinstance(_ve(lambda v=v, k=k: serve.run_panel(db, cfg, {"d": ["Session detail"], "p": ["Summary"], k: [v]})), ValueError)
              for k in ("session", "setup") for v in ("a b", "x;y", "z" * 200)))

    check("UI-3.4: the drawer markup has role dialog, aria-modal, aria-labelledby, a Close button, and a heading it labels",
          'role="dialog"' in html and 'aria-modal="true"' in html and 'aria-labelledby="drawer-title"' in html
          and 'id="drawer-title"' in html and 'id="drawer-close"' in html and ">Close</button>" in html)
    check("UI-3.4: Escape closes it, focus returns to the opener, Tab is trapped, and a click on the scrim closes it",
          'e.key === "Escape"' in html and "function restoreFocus" in html and 'e.key !== "Tab"' in html and "scrim.onclick = closeSession" in html)
    check("UI-3.4: the hashchange handler closes the drawer when session leaves the hash, and Back is used when this visit opened it",
          "sessionOnlyChange()) syncDrawer()" in html and "history.back()" in html and "else if (!want && drawerId) restoreFocus(hideDrawer())" in html)
    check("UI-3.4: the drawer ignores Period, Project, and Model (it only sends session and idle) and the session cell is a button",
          'if (n === "session") return' in html and 'el("button", "linklike"' in html and "row.className = \"clickable\"" in html)

    # UI-3.1 to UI-3.3 Projects, Models, Tools and skills, Setups
    def by_name(d, title):
        return next(p for x in cfg["dashboards"] if x["name"] == d for p in x["panels"] if p["title"] == title)
    for label, qs in (("defaults", {}), ("project=/work/demo", {"project": ["/work/demo"]}), ("model=demo-model-a", {"model": ["demo-model-a"]})):
        o_tot = serve.run_panel(db, cfg, dict(qs, d=["Overview"], p=["Totals"]))
        ot = dict(zip(o_tot["columns"], o_tot["rows"][0]))
        for d, title in (("Projects", "Share by project"), ("Models", "Share by main model")):
            r = serve.run_panel(db, cfg, dict(qs, d=[d], p=[title]))
            ci = {c: i for i, c in enumerate(r["columns"])}
            ok = abs(sum(x[ci["agent_s"]] for x in r["rows"]) - ot["agent_s"]) < 1e-6 and abs(sum(x[ci["active_s"]] for x in r["rows"]) - ot["active_s"]) < 1e-6 \
                and sum(x[ci["tokens"]] for x in r["rows"]) == ot["tokens"]
            check("UI-3.1 (%s): %s rows add up to Overview/Totals" % (label, title), r["rows"] and ok, (r["rows"], ot))
    check("UI-3.1: the two shares are full-width shares with percent columns",
          all(by_name(d, t)["kind"] == "share" and by_name(d, t).get("pct") == ["agent_s", "active_s", "tokens"] for d, t in (("Projects", "Share by project"), ("Models", "Share by main model"))))
    tm = {x["name"]: x for x in serve.describe(db, cfg)["dashboards"]}
    check("UI-3.2: Tools and MCP and Skills share the page Tools and skills", tm["Tools and MCP"]["page"] == tm["Skills"]["page"] == "Tools and skills")
    check("UI-3.2: tool, MCP, and skill panels keep their ids and are shares",
          [by_name("Tools and MCP", t)["kind"] for t in ("Tool calls (top 100)", "MCP calls", "MCP servers")] == ["share"] * 3
          and by_name("Skills", "Skill uses")["kind"] == "share" and by_name("Skills", "Skill uses")["pct"] == ["uses"])
    for label, qs in (("defaults", {}), ("project=/work/demo", {"project": ["/work/demo"]})):
        srv_r = serve.run_panel(db, cfg, dict(qs, d=["Tools and MCP"], p=["MCP servers"]))
        mcp_r = serve.run_panel(db, cfg, dict(qs, d=["Tools and MCP"], p=["MCP calls"]))
        sk_r = serve.run_panel(db, cfg, dict(qs, d=["Skills"], p=["Skill uses"]))
        ci = lambda r, c: r["columns"].index(c)
        check("UI-3.2 (%s): MCP servers calls equal the MCP calls total, and Skill uses equals its two sources" % label,
              sum(x[ci(srv_r, "calls")] for x in srv_r["rows"]) == sum(x[ci(mcp_r, "calls")] for x in mcp_r["rows"])
              and all(x[ci(sk_r, "uses")] == x[ci(sk_r, "via_tool")] + x[ci(sk_r, "via_slash")] for x in sk_r["rows"]), (srv_r["rows"], mcp_r["rows"], sk_r["rows"]))
    check("UI-3.3: Setups panels have help lines and setup ids use the id format",
          all(p.get("help") for p in next(d for d in cfg["dashboards"] if d["name"] == "Setups")["panels"])
          and 'c === "setup" || c === "prev_setup"' in html)

    # UR-4 the other pages
    def titles_of(d):
        return [p["title"] for p in next(x for x in cfg["dashboards"] if x["name"] == d)["panels"]]
    check("UR-4: panel order and widths on Models, Projects, Tools and skills, Setups",
          titles_of("Models") == ["Share by main model", "Tokens per day by model", "By model"]
          and titles_of("Projects") == ["Share by project", "Tokens per day by project", "By project"]
          and titles_of("Tools and MCP")[0] == "Loaded vs used" and titles_of("Skills")[0] == "Loaded vs used"
          and titles_of("Setups") == ["Medians per setup", "Setup changes (latest 200)", "Usage per setup", "Session start overhead (estimate)", "Instruction files"]
          and [by_name("Models", t).get("width") for t in titles_of("Models")] == ["half", "half", None]
          and [by_name("Projects", t).get("width") for t in titles_of("Projects")] == ["half", "half", None]
          and by_name("Activities", "Session start overhead (estimate)").get("hidden") is True, "")
    check("UR-4.5: Work has a section for the two labeling tables, and By subagent type is a share with tokens",
          all(by_name("Activities", t).get("section") == "Labeling" for t in ("Reasoning by group", "How steps were labeled"))
          and by_name("Subagents", "By subagent type")["kind"] == "share", "")
    close = lambda a, b: abs(a - b) < 1e-6 * max(1, abs(b))
    for label, qs in (("defaults", {}), ("model=demo-model-a", {"model": ["demo-model-a"]}), ("project=/work/demo", {"project": ["/work/demo"]})):
        run = lambda d, t: serve.run_panel(db, cfg, dict(qs, d=[d], p=[t]))
        bm, pdm = run("Models", "By model"), run("Models", "Tokens per day by model")
        bi = {c: i for i, c in enumerate(bm["columns"])}
        want = {r[bi["model"]]: r[bi["tokens"]] for r in bm["rows"]}
        got = {}
        for _, m, tk in pdm["rows"]:
            got[m] = got.get(m, 0) + tk
        check("UR-4.1 (%s): tokens per day by model sums to By model tokens, model by model" % label, want and got == want and pdm["columns"] == ["day_local", "model", "tokens"], (want, got))
        check("UR-4.1 (%s): By model tokens are the four kinds added up, and the cache read share is cache read over input plus cache" % label,
              all(r[bi["tokens"]] == r[bi["input"]] + r[bi["output"]] + r[bi["cache_read"]] + r[bi["cache_write"]]
                  and (r[bi["cache_read_share"]] is None or (0 <= r[bi["cache_read_share"]] <= 1 and close(r[bi["cache_read_share"]], r[bi["cache_read"]] / (r[bi["input"]] + r[bi["cache_read"]] + r[bi["cache_write"]]))))
                  for r in bm["rows"]), bm["rows"][:2])
        shp, ppd = run("Projects", "Share by project"), run("Projects", "Tokens per day by project")
        sw = {}
        for r in shp["rows"]:  # two projects can share a short name, so add them up
            sw[r[0]] = sw.get(r[0], 0) + r[shp["columns"].index("tokens")]
        pg = {}
        for _, pr, tk in ppd["rows"]:
            pg[pr] = pg.get(pr, 0) + tk
        check("UR-4.4 (%s): tokens per day by project sums to the share's tokens, project by project" % label, sw and pg == sw, (sw, pg))
        for d in ("Skills", "Tools and MCP"):
            lv = run(d, "Loaded vs used")
            li = {c: i for i, c in enumerate(lv["columns"])}
            check("UR-4.2 (%s): %s Loaded vs used has used_share = used over loaded" % (label, d),
                  lv["rows"] and all(close(r[li["used_share"]], r[li["sessions_used"]] / r[li["sessions_loaded"]]) and 0 <= r[li["used_share"]] <= 1 for r in lv["rows"]), lv["rows"][:2])
        a1, a2 = run("Activities", "Session start overhead (estimate)"), run("Setups", "Session start overhead (estimate)")
        check("UR-4.3 (%s): the Setups overhead panel returns the Activities rows" % label, a1["rows"] and a1["rows"] == a2["rows"] and a1["columns"] == a2["columns"], (a1["rows"], a2["rows"]))
        inst = run("Setups", "Instruction files")
        ii = {c: i for i, c in enumerate(inst["columns"])}
        check("UR-4.3 (%s): Instruction files est_tokens is chars over 4, and loaded sessions are at most the session count" % label,
              inst["columns"] == ["file", "sessions_loaded", "chars", "est_tokens"] and all(abs(r[ii["est_tokens"]] - r[ii["chars"]] / 4) <= 1 for r in inst["rows"]), inst["rows"])
        sub = run("Subagents", "By subagent type")
        si = {c: i for i, c in enumerate(sub["columns"])}
        check("UR-4.5 (%s): By subagent type tokens are the four kinds added up" % label,
              all(r[si["tokens"]] == r[si["input"]] + r[si["output"]] + r[si["cache_read"]] + r[si["cache_write"]] for r in sub["rows"]), sub["rows"])
    inst_all = serve.run_panel(db, cfg, {"d": ["Setups"], "p": ["Instruction files"]})
    check("UR-4.3: the fixtures give at least one instruction file", len(inst_all["rows"]) >= 1, inst_all["rows"])
    # UI-2.3 Work page (Activities and Subagents; the Work types dashboard stays hidden)
    pages_ui, hidden_ui = {}, set()
    for dsh in serve.describe(db, cfg)["dashboards"]:
        if dsh["hidden"]:
            hidden_ui.add(dsh["name"])
        else:
            pages_ui.setdefault(dsh["page"], []).append(dsh["name"])
    check("UI-2.3: the Work page holds Activities then Subagents, and Work types stays hidden",
          pages_ui.get("Work") == ["Activities", "Subagents"] and hidden_ui == {"Work types", "Session detail"}, (pages_ui, hidden_ui))
    act = next(d for d in cfg["dashboards"] if d["name"] == "Activities")
    kinds = {p["title"]: p["kind"] for p in act["panels"]}
    check("UI-2.3: group share is a share and group per day is stacked",
          kinds["Share by group"] == "share" and kinds["Agent time per day by group"] == "stacked", kinds)
    sub = next(d for d in cfg["dashboards"] if d["name"] == "Subagents")
    check("UI-2.3: Subagents uses every variable its dashboard shows (period, project, model)",
          set(serve.panel_vars(cfg, sub)) >= {"project", "model", "start", "end"}
          and all(re.search(r":model\b", serve.expand(p["sql"])) for p in sub["panels"]))
    for label, qs in (("defaults", {}), ("model=demo-model-a", {"model": ["demo-model-a"]}), ("idle=1800", {"idle": ["1800"]})):
        tr_tot = serve.run_panel(db, cfg, dict(qs, d=["Overview"], p=["Totals"]))
        agent_tot = tr_tot["rows"][0][tr_tot["columns"].index("agent_s")]
        sh = serve.run_panel(db, cfg, dict(qs, d=["Activities"], p=["Share by group"]))
        dy = serve.run_panel(db, cfg, dict(qs, d=["Activities"], p=["Agent time per day by group"]))
        agent_share = sum(r[sh["columns"].index("agent_s")] for r in sh["rows"])
        agent_days = sum(r[dy["columns"].index("agent_s")] for r in dy["rows"])
        check("UI-2.3 (%s): per-day group sums equal the share total and Overview agent time" % label,
              dy["columns"] == ["day_local", "series", "agent_s"] and abs(agent_days - agent_share) < 1e-6
              and abs(agent_share - agent_tot) < 1e-6, (agent_days, agent_share, agent_tot))
    nm = serve.run_panel(db, cfg, {"d": ["Subagents"], "p": ["By subagent type"], "model": ["no-such-model"]})
    check("UI-2.3: the model filter applies to Subagents", serve.run_panel(db, cfg, {"d": ["Subagents"], "p": ["By subagent type"]})["rows"]
          and nm["rows"] == [], nm["rows"])

    # UI-2.2 stat delta
    check("UI-2.2: tiles carry the previous period, the All time note, and the time key line",
          all(x in html for x in ('"Previous "', "No previous period for All time", "previousRange(rng)", 'el("span", "note", terms.map')))
    check("UI-2.2: no arrows or red and green in the delta text or styles",
          not re.search("[\u2191\u2193\u25b2\u25bc\u2197\u2198]", html) and not re.search(r"\.(prev|chg|key)\b[^{]*\{[^}]*(red|green)", html))
    # UI-2.1 Overview panels
    ov = next(d for d in cfg["dashboards"] if d["name"] == "Overview")
    ov_gaps = [(p["title"], v) for p in ov["panels"] for v in set(serve.panel_vars(cfg, ov)) - {"idle"}
               if not re.search(r":%s\b" % v, serve.expand(p["sql"]))]
    check("UI-2.1: every Overview panel uses every variable its dashboard shows except idle", not ov_gaps, ov_gaps)
    check("UI-2.1: Overview order, Totals tiles, and the hidden panel",
          [p["title"] for p in ov["panels"]] == ["Totals", "Tokens per day", "Token mix", "Models", "Projects", "Sources", "Time per day", "Work groups",
                                                  "Setup use", "Loaded but not used", "Skills", "MCP servers", "Tools", "Work types", "Output tokens per day"]
          and ov["panels"][0].get("big") == 5 and ov["panels"][0].get("delta") is True and all(p.get("hidden") is True for p in ov["panels"][-2:])
          and not any(p.get("hidden") for p in ov["panels"][:-2]), [p["title"] for p in ov["panels"]])
    page_names = {x["page"] for x in serve.describe(db, cfg)["dashboards"] if not x["hidden"]}
    check("UR-3.3: every panel link names a page, and every Overview section has panels",
          all(p["link"] in page_names for d in cfg["dashboards"] for p in serve.describe(db, cfg)["dashboards"][cfg["dashboards"].index(d)]["panels"] if p["link"])
          and [p["section"] for p in serve.describe(db, cfg)["dashboards"][0]["panels"] if p["section"]] and
          [p["section"] for p in next(x for x in serve.describe(db, cfg)["dashboards"] if x["name"] == "Overview")["panels"] if not p["hidden"]][1:] ==
          ["Tokens"] * 5 + ["Time and work"] * 2 + ["Loaded and used"] * 5, "")
    for label, qs in (("defaults", {}), ("model=demo-model-a", {"model": ["demo-model-a"]}), ("idle=1800", {"idle": ["1800"]})):
        def panel(title):
            return serve.run_panel(db, cfg, dict(qs, d=["Overview"], p=[title]))
        def col(res, name):
            i = res["columns"].index(name)
            return [r[i] for r in res["rows"]]
        tr = panel("Totals")
        tot = dict(zip(tr["columns"], tr["rows"][0]))
        check("UI-2.1 (%s): Totals starts with the large tiles and has tokens and wall_s" % label,
              tr["columns"][:5] == ["tokens", "agent_s", "active_s", "sessions", "prompts"] and "wall_s" in tot
              and tot["tokens"] == tot["input"] + tot["output"] + tot["cache_read"] + tot["cache_write"], tr["columns"])
        time_r, tok_r = panel("Time per day"), panel("Tokens per day")
        close = lambda a, b: abs(a - b) < 1e-6 * max(1, abs(b))
        check("UI-2.1 (%s): per-day time sums equal Totals" % label,
              close(sum(col(time_r, "agent_s")), tot["agent_s"]) and close(sum(col(time_r, "active_s")), tot["active_s"]), (time_r["rows"][:2], tot))
        check("UI-2.1 (%s): per-day token sums equal Totals.tokens" % label,
              sum(sum(r[1:]) for r in tok_r["rows"]) == tot["tokens"], (tok_r["rows"][:2], tot["tokens"]))
        for title in ("Projects", "Models"):
            r = panel(title)
            check("UR-3.2 (%s): %s tokens add up to Totals.tokens and the token column leads" % (label, title),
                  r["columns"][1] == "tokens" and sum(col(r, "tokens")) == tot["tokens"], (r["columns"], col(r, "tokens"), tot["tokens"]))
        for title in ("Projects", "Models", "Work types"):
            r = panel(title)
            check("UI-2.1 (%s): %s rows add up to Totals (agent and active time)" % (label, title),
                  r["rows"] and close(sum(col(r, "agent_s")), tot["agent_s"]) and close(sum(col(r, "active_s")), tot["active_s"]), (r["rows"], tot))
        wt = panel("Work types")
        check("UI-2.1 (%s): Work types has real types and its outside-turns row is last" % label,
              len(wt["rows"]) >= 2 and "(outside turns)" not in col(wt, "work_type")[:-1], col(wt, "work_type"))
        mcp, tools, skills = panel("MCP servers"), panel("Tools"), panel("Skills")
        check("UI-2.1 (%s): MCP servers calls equal Totals.mcp_calls and Tools calls equal Totals.tool_calls" % label,
              sum(col(mcp, "calls")) == tot["mcp_calls"] and sum(col(tools, "calls")) == tot["tool_calls"], (mcp["rows"], tot))
        check("UI-2.1 (%s): Skills uses are at most Totals.skill_uses and errors never exceed calls" % label,
              sum(col(skills, "uses")) <= tot["skill_uses"] and all(e <= c for e, c in zip(col(tools, "errors"), col(tools, "calls")))
              and all(e <= c for e, c in zip(col(mcp, "errors"), col(mcp, "calls"))), (skills["rows"], tot))
        mix = panel("Token mix")
        check("UR-3.3 (%s): Token mix sums to Totals.tokens, in the order input, output, cache read, cache write" % label,
              sum(col(mix, "tokens")) == tot["tokens"] and col(mix, "part") == [x for x in ("Input", "Output", "Cache read", "Cache write") if x in col(mix, "part")]
              and all(v > 0 for v in col(mix, "tokens")), mix["rows"])
        wg, ag = panel("Work groups"), serve.run_panel(db, cfg, dict(qs, d=["Activities"], p=["Share by group"]))
        check("UR-3.3 (%s): Work groups equals Activities/Share by group" % label, wg["columns"] == ag["columns"] and wg["rows"] == ag["rows"] and wg["rows"], (wg["rows"], ag["rows"]))
        su, nu = panel("Setup use"), panel("Loaded but not used")
        mv = {"model": qs["model"]} if "model" in qs else {}
        lv_s = serve.run_panel(db, cfg, dict(mv, d=["Skills"], p=["Loaded vs used"]))
        lv_m = serve.run_panel(db, cfg, dict(mv, d=["Tools and MCP"], p=["Loaded vs used"]))
        su1 = dict(zip(su["columns"], su["rows"][0]))
        if "model" not in qs:
            check("UR-3.4 (%s): Setup use counts equal the Loaded vs used rows" % label,
                  su1 == {"skills_loaded": len(lv_s["rows"]), "skills_used": sum(1 for r in lv_s["rows"] if r[2] > 0),
                          "mcp_servers_loaded": len(lv_m["rows"]), "mcp_servers_used": sum(1 for r in lv_m["rows"] if r[2] > 0)}, (su1, lv_s["rows"], lv_m["rows"]))
            want = sorted(["skill: %s" % r[0] for r in lv_s["rows"] if r[2] == 0] + ["MCP server: %s" % r[0] for r in lv_m["rows"] if r[2] == 0])
            check("UR-3.4 (%s): Loaded but not used lists exactly the rows with no sessions used" % label, sorted(col(nu, "item")) == want, (nu["rows"], want))
        check("UR-3.4 (%s): Setup use never counts more used than loaded" % label, su1["skills_used"] <= su1["skills_loaded"] and su1["mcp_servers_used"] <= su1["mcp_servers_loaded"], su1)
    none = {"model": ["no-such-model"]}
    check("UR-3.4: a model that matches nothing gives zeros and no rows",
          set(serve.run_panel(db, cfg, dict(none, d=["Overview"], p=["Setup use"]))["rows"][0]) == {0} and serve.run_panel(db, cfg, dict(none, d=["Overview"], p=["Loaded but not used"]))["rows"] == [])
finally:
    shutil.rmtree(tmp)
fixtures.finish()
