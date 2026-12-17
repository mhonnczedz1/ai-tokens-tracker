#!/usr/bin/env python3
"""Checks step classification: rules file, call matching, proxies, token labels, time, DB writes, and the import hint.

Run from the repo root: python3 -I tracker/tests/test_steps.py
"""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile

here = os.path.dirname(os.path.abspath(__file__))
src_dir = os.path.join(here, "..", "src")
sys.path[:0] = [here, src_dir]
import fixtures
import ingest
import queries
import serve
import steps
from classify import RulesError
from fixtures import SECRET, T0, Writer, check, text, use, usage

tmp = tempfile.mkdtemp()
NOFILE = os.path.join(tmp, "absent.toml")
os.environ["TRACKER_ACTIVITIES"] = NOFILE  # never read the developer's own file
os.environ["TRACKER_DASHBOARDS"] = os.path.join(tmp, "absent_dash.toml")
CFG = steps.load_rules()

# ---- rules file -----------------------------------------------------------------------------------------------
check("shipped file loads: 5 groups, 20 activities, names as in the taxonomy",
      len(CFG["groups"]) == 5 and len(CFG["activities"]) == 20 and CFG["activities"]["4.4"] == "Root-Cause Debugging"
      and CFG["activities"]["5.2"] == "Version Control (Git)" and len(CFG["rules"]) >= 21)

BASE = ('[groups]\n"1" = "G1"\n"2" = "G2"\n"4" = "G4"\n"5" = "G5"\n[activities]\n'
        + "".join('"%s" = "n"\n' % a for a in steps.REQUIRED))


def rules_file(extra="", base=BASE):
    p = os.path.join(tmp, "u%d.toml" % len(os.listdir(tmp)))
    open(p, "w").write(base + '[[rules]]\nactivity = "1.1"\ntools = ["Read"]\n' + extra)
    return p


user = rules_file()
check("a user file replaces the shipped one (path argument and env)",
      len(steps.load_rules(user)["rules"]) == 1 and steps.load_rules(NOFILE) == CFG)
os.environ["TRACKER_ACTIVITIES"] = user
check("env TRACKER_ACTIVITIES selects the user file", len(steps.load_rules()["rules"]) == 1)
os.environ["TRACKER_ACTIVITIES"] = NOFILE

bad = [
    ("unknown key", rules_file('[[rules]]\nactivity = "1.1"\npaths = ["x"]\nextension = ["py"]\n'), 'activity rule 2 (1.1): unknown key "extension"'),
    ("unknown activity id", rules_file('[[rules]]\nactivity = "9.9"\ntools = ["x"]\n'), 'activity rule 2 (9.9): unknown activity "9.9"'),
    ("no conditions", rules_file('[[rules]]\nactivity = "1.1"\n'), "activity rule 2 (1.1): lists no conditions"),
    ("write = new", rules_file('[[rules]]\nactivity = "1.1"\ntools = ["Write"]\nwrite = ["new"]\n'), 'activity rule 2 (1.1): "write" may only list'),
    ("empty list", rules_file('[[rules]]\nactivity = "1.1"\ntools = []\n'), 'activity rule 2 (1.1): "tools" must be a non-empty list'),
    ("missing proxy id 2.1", rules_file(base=BASE.replace('"2.1" = "n"\n', "")), 'must define "2.1"'),
    ("group not in [groups]", rules_file(base=BASE + '"3.1" = "n"\n'), 'activity "3.1": group "3" is not in [groups]'),
    ("bad id", rules_file(base=BASE + '"x" = "n"\n'), 'activity "x"'),
    ("unparsable", rules_file(base="[groups\n"), "activities file:"),
]
for label, path, want in bad:
    try:
        steps.load_rules(path)
        got = "no error"
    except RulesError as e:
        got = str(e)
    check("rules error names the rule: " + label, want in got, got)

# ---- call matching ---------------------------------------------------------------------------------------------


def C(name, path=None, bash=None, head=None, skill=None, err=0):
    return dict(name=name, path=path, cmd=bash or head, skill=skill, err=err, write=None, coarse=name == "Bash" and bash is None and head is not None)


def S(i, ts, calls=(), chain=None, turn=0, inp=1, out=1, cr=0, cw=0, think=None):
    return dict(id=i, chain=chain, ts=ts, turn=turn, inp=inp, out=out, cr=cr, cw=cw, think=think, calls=list(calls))


def one(*calls):
    r = steps.classify_steps(CFG, [S("x", 1, calls)])[0]
    return r["activity"], r["basis"], r["coarse"]


def acts(*step_list):
    return [r["activity"] for r in steps.classify_steps(CFG, list(step_list))]


EDIT = lambda p: C("Edit", p)
table = [
    ([C("AskUserQuestion")], "1.5"), ([C("ExitPlanMode")], "2.2"), ([C("EnterPlanMode")], "2.2"),
    ([EDIT("/w/docs/plan-v1.md")], "2.2"), ([C("Write", "/w/adr/0001-x.md")], "2.2"), ([EDIT("/w/decisions/notes.txt")], "2.2"),
    ([EDIT("/w/tests/a.py")], "4.2"), ([EDIT("/w/src/test_a.py")], "4.2"), ([EDIT("/w/src/a.test.ts")], "4.2"), ([EDIT("/w/conftest.py")], "4.2"),
    ([EDIT("/w/Dockerfile")], "3.3"), ([EDIT("/w/config.yaml")], "3.3"), ([EDIT("/w/db/migrations/001.py")], "3.3"), ([EDIT("/w/.gitignore")], "3.3"),
    ([EDIT("/w/README.md")], "5.4"),
    ([C("Write", "/w/src/new.py")], "3.1"), ([EDIT("/w/src/a.py")], "3.2"), ([C("NotebookEdit", "/w/n.ipynb")], "3.2"),
    ([C("Bash", bash="npm install")], "3.4"), ([C("Bash", bash="pip3 install")], "3.4"), ([C("Bash", bash="python3 -m pip")], "3.4"), ([C("Bash", bash="uv add")], "3.4"),
    ([C("Bash", bash="pytest")], "4.3"), ([C("Bash", bash="npm run")], "4.3"), ([C("Bash", bash="make test")], "4.3"), ([C("Bash", bash="python3 -m pytest")], "4.3"),
    ([C("Bash", bash="git status")], "5.2"), ([C("Bash", bash="gh pr")], "5.2"), ([C("Bash", bash="git")], "5.2"),
    ([C("Grep")], "1.2"), ([C("LS")], "1.2"), ([C("Bash", bash="grep")], "1.2"), ([C("Bash", bash="ls")], "1.2"),
    ([C("Read", "/w/CLAUDE.md")], "1.1"), ([C("Read", "/w/a.py")], "1.3"), ([C("NotebookRead")], "1.3"), ([C("Bash", bash="cat")], "1.3"), ([C("Bash", bash="sed")], "1.3"),
    ([C("WebFetch")], "1.4"), ([C("mcp__srv__tool")], "1.4"), ([C("ReadMcpResourceTool")], "1.4"),
    ([C("Skill", skill="x")], "5.1"), ([C("ToolSearch")], "5.1"), ([C("Agent")], "2.3"), ([C("TodoWrite")], "2.3"),
    ([C("SendMessage")], "5.4"), ([C("SubagentHandback")], "5.4"),
    ([C("Bash", bash="echo")], "5.3"), ([C("Monitor")], "5.3"), ([C("CronCreate")], "5.3"),
    ([C("Read", "/w/a.py"), EDIT("/w/src/a.py")], "3.2"), ([C("Read", "/w/a.py"), C("AskUserQuestion")], "1.5"),
    ([C("Bash", bash="git status"), C("Bash", bash="pytest")], "4.3"),  # earliest rule in file order wins: 4.3 is rule 10, git rule 11
]
wrong = [(c[0]["name"], c[0].get("cmd"), one(*c)[0], want) for c, want in table if one(*c)[0] != want]
check("call table: every rule row and priority cases (%d)" % len(table), not wrong, wrong)
check("Write to a path read earlier is 3.2, to a new path 3.1",
      acts(S("a", 1, [C("Read", "/w/x.py")]), S("b", 2, [C("Write", "/w/x.py")]), S("c", 3, [C("Write", "/w/y.py")]), S("d", 4, [C("Write", "/w/y.py")]))
      == ["1.3", "3.2", "3.1", "3.2"])
check("a Read that failed does not make a later Write an update",
      acts(S("a", 1, [C("Read", "/w/x.py", err=1)]), S("b", 2, [C("Write", "/w/x.py")]))[1] == "3.1")
check("Bash with only bash_head: git is 5.2 (coarse), cd is 5.3", one(C("Bash", head="git")) == ("5.2", "rule", 1) and one(C("Bash", head="cd")) == ("5.3", "rule", 1))
check("Bash with bash_cmd is not coarse", one(C("Bash", bash="git status"))[2] == 0)
check("unknown tool is unclassified with basis none", one(C("FooBar")) == ("unclassified", "none", 0))
check("skills condition and case-insensitive globs", steps.matches({"skills": ["demo-*"]}, C("Skill", skill="Demo-X")) and steps.matches({"tools": ["bash"]}, C("Bash")))

# Documentation edits (user decision 2): plan-like files stay 2.2, other docs are 5.4, both sides of the boundary.
plan_like = ["PLAN.md", "docs/plan-v2.md", "SPEC.md", "docs/design-notes.md", "ROADMAP.md", "TODO.md", "docs/adr/0001-x.md", "docs/decisions/x.txt", "rfc-12.md", "docs/todo.txt"]
other_docs = ["README.md", "docs/guide.md", "CHANGELOG.md", "notes.txt", "docs/api.rst", "page.mdx", "docs/plans/README.md", "docs/spec.txt", "docs/specs/guide.rst"]
check("plan-like files stay 2.2", [p for p in plan_like if one(EDIT("/w/" + p))[0] != "2.2"] == [], [(p, one(EDIT("/w/" + p))) for p in plan_like])
check("other documentation files are 5.4", [p for p in other_docs if one(EDIT("/w/" + p))[0] != "5.4"] == [], [(p, one(EDIT("/w/" + p))) for p in other_docs])
check("code, test, and config files next to docs keep their activity",
      [one(EDIT("/w/" + p))[0] for p in ("planner.py", "tests/README.md", "config.json", "docs/plan.yaml")] == ["3.2", "4.2", "3.3", "3.3"])

# ---- proxies, labels, attribution (pure) ----------------------------------------------------------------------
W = [S("A", 20, [C("Read", "/w/src/a.py")], turn=10, inp=3, cr=10000, cw=5000, out=200, think=80),
     S("B", 40, [C("Bash", bash="pytest")], turn=10, inp=2, cr=15003, cw=900, out=60, think=0),
     S("C", 110, [EDIT("/w/src/a.py")], turn=10, inp=2, cr=15905, cw=2500, out=300, think=120),
     S("D", 125, [], turn=10, inp=1, cr=18407, cw=400, out=90, think=30),
     S("E", 810, [], turn=800, inp=2, cr=0, cw=19000, out=40, think=0)]
W[1]["calls"][0]["err"] = 1
# id: activity, basis, input_activity, input_basis, input, output, reasoning, cached, est_tools
WORKED = {"A": ("1.3", "rule", "1.1", "proxy", 5003, 120, 80, 10000, 1000), "B": ("4.3", "rule", "1.3", "rule", 902, 60, 0, 15003, 0),
          "C": ("4.4", "proxy", "4.3", "rule", 2502, 180, 120, 15905, 0), "D": ("5.4", "proxy", "4.4", "proxy", 401, 60, 30, 18407, 0),
          "E": ("5.4", "proxy", "1.1", "proxy", 194, 40, 0, 18808, 0)}
res = steps.classify_steps(CFG, W, [(0, 4000)])
got = {s["id"]: tuple(r[k] for k in ("activity", "basis", "input_activity", "input_basis", "label_input", "label_output",
                                    "label_reasoning", "label_cached", "est_tools")) for s, r in zip(W, res)}
check("worked example: per-step table, exactly", got == WORKED, got)
tot = [sum(r[k] for r in res) for k in ("label_input", "label_output", "label_reasoning", "label_cached")]
check("worked example: labels sum to the message totals", tot[0] + tot[3] == 10 + 59315 + 27800 and tot[1] + tot[2] == 690, tot)

check("subagent chains: first step sends Input to 1.1, interleaved chains do not cross-attribute",
      (lambda r: (r[0]["input_activity"], r[1]["input_activity"], r[2]["input_activity"], r[3]["input_activity"]))(steps.classify_steps(CFG, [
          S("a1", 1, [C("Read", "/w/a")], chain="x1", cr=100), S("b1", 2, [C("Bash", bash="pytest")], chain="x2", cr=100),
          S("a2", 3, [C("Grep")], chain="x1", cr=200), S("b2", 4, [C("Agent")], chain="x2", cr=200)])) == ("1.1", "1.1", "1.3", "4.3"))
r = steps.classify_steps(CFG, [S("p", 1, [C("Read", "/w/a")], inp=0, cr=1000, cw=500), S("q", 2, [C("Read", "/w/a")], inp=0, cr=100, cw=300)])
check("a shrinking prompt gives Input 0, the write counts as Cached", (r[1]["label_input"], r[1]["label_cached"]) == (0, 400), r[1])
r = steps.classify_steps(CFG, [S("p", 1, [C("Read", "/w/a")], out=50, think=None), S("q", 2, [C("Read", "/w/a")], out=50, think=70)])
check("think NULL gives Reasoning NULL and Output = output; think above output is capped",
      (r[0]["label_reasoning"], r[0]["label_output"]) == (None, 50) and (r[1]["label_reasoning"], r[1]["label_output"]) == (50, 0), r)
check("a failed grep does not trigger 4.4, a failed test run does, only one step",
      acts(S("a", 1, [dict(C("Bash", bash="grep"), err=1)]), S("b", 2, [C("Read", "/w/a")]))[1] == "1.3"
      and acts(S("a", 1, [dict(C("Bash", bash="pytest"), err=1)]), S("b", 2, [C("Read", "/w/a")]), S("c", 3, [C("Read", "/w/a")]))[1:] == ["4.4", "1.3"]
      and acts(S("a", 1, [dict(C("Bash", bash="pytest"), err=1)]), S("b", 2, [C("Agent")]))[1] == "2.3")
check("4.4 reaches a text-only step that is not the last of the turn",
      acts(S("a", 1, [dict(C("Bash", bash="make"), err=1)]), S("b", 2), S("c", 3, [C("Bash", bash="make")]))[1] == "4.4")
check("4.4 does not cross turns", acts(S("a", 1, [dict(C("Bash", bash="pytest"), err=1)], turn=0), S("b", 2, [C("Read", "/w/a")], turn=5))[1] == "1.3")
rt = lambda p: C("Read", p)
check("a test Read followed by a test Edit in the turn gives 4.1",
      acts(S("a", 1, [rt("/w/tests/test_a.py")]), S("b", 2, [EDIT("/w/tests/test_a.py")]))[0] == "4.1"
      and acts(S("a", 1, [rt("/w/tests/test_a.py")]), S("b", 2, [rt("/w/src/a.py")]))[0] == "1.3"
      and acts(S("a", 1, [rt("/w/tests/test_a.py")], turn=0), S("b", 2, [EDIT("/w/tests/test_a.py")], turn=5))[0] == "1.3"
      and acts(S("a", 1, [rt("/w/tests/test_a.py"), rt("/w/src/a.py")]), S("b", 2, [EDIT("/w/tests/test_a.py")]))[0] == "1.3")
check("text-only: last step of a turn is 5.4, earlier ones 2.1 (user decision 3)",
      acts(S("a", 1))== ["5.4"] and acts(S("a", 1), S("b", 2, [C("Read", "/w/a")]), S("c", 3)) == ["2.1", "1.3", "5.4"]
      and acts(S("a", 1, chain="x1"), S("b", 2, chain="x1")) == ["2.1", "5.4"])
check("Agent launch is 2.3, MCP call 1.4 (user decision 4)", one(C("Agent"))[0] == "2.3" and one(C("mcp__any__x"))[0] == "1.4")

# ---- database: the worked example inside a larger fixture tree ------------------------------------------------
root = os.path.join(tmp, "projects")
fixtures.build(root)
listing = {"type": "skill_listing", "content": ""}
listing["content"] = "x" * (4000 - len(json.dumps(listing, sort_keys=True)))
assert len(json.dumps(listing, sort_keys=True)) == 4000
w = Writer(T0 + 50000, "sessW", "/work/w")
w.line("attachment", 0, attachment=listing)
w.user(10, SECRET + " prompt", origin={"kind": "human"})
w.line("attachment", 12, attachment={"type": "date_change", "text": SECRET})
w.asst(20, "wA", [use("wa", "Read", file_path="/work/w/src/a.py")], usage(3, 200, 10000, 5000, think=80))
w.results(30, "wa")
w.asst(40, "wB", [use("wb", "Bash", command="cd /work/w && pytest -q " + SECRET)], usage(2, 60, 15003, 900, think=0))
w.results(100, "wb", errors=("wb",))
w.asst(110, "wC", [use("wc", "Edit", file_path="/work/w/src/a.py")], usage(2, 300, 15905, 2500, think=120))
w.results(115, "wc")
w.asst(125, "wD", [text(SECRET + " reply")], usage(1, 90, 18407, 400, think=30))
w.user(800, "second prompt", origin={"kind": "human"})
w.asst(810, "wE", [text()], usage(2, 40, 0, 19000, think=0))
w.save(os.path.join(root, "-work-w", "sessW.jsonl"))

env = dict(os.environ, TRACKER_DB=os.path.join(tmp, "t.db"), TRACKER_SOURCE=root, TRACKER_ACTIVITIES=NOFILE,
           TRACKER_WORK_TYPES=os.path.join(tmp, "wt.toml"))
tr = lambda *a, e=None: subprocess.run([sys.executable, os.path.join(src_dir, "tracker.py"), *a], capture_output=True, text=True, env=e or env)
db = env["TRACKER_DB"]
r = tr("import")
check("import succeeds", r.returncode == 0, r.stderr)
conn = sqlite3.connect(db)
q = lambda sql, *a: conn.execute(sql, a).fetchall()
n_msgs = q("SELECT COUNT(*) FROM messages")[0][0]
check("import fills step_work for every message", q("SELECT COUNT(*) FROM step_work")[0][0] == n_msgs and n_msgs > 0
      and q("SELECT COUNT(*) FROM messages m WHERE NOT EXISTS (SELECT 1 FROM step_work w WHERE w.message_id = m.message_id)")[0][0] == 0)
rows = {r[0]: r[1:] for r in q("SELECT message_id, activity, basis, input_activity, input_basis, label_input, label_output,"
                               " label_reasoning, label_cached, est_tools FROM step_work WHERE session_id='sessW'")}
check("DB: worked example per-step table, exactly", rows == {"w" + k: v for k, v in WORKED.items()}, rows)
check("work_activities holds 20 activities and unclassified", q("SELECT COUNT(*) FROM work_activities")[0][0] == 21
      and q("SELECT grp_name FROM work_activities WHERE id='4.4'") == [("Testing & Verification",)])
per = {r[0]: r[1:] for r in q("SELECT activity, SUM(label_input), SUM(label_output), SUM(label_reasoning), SUM(label_cached) FROM step_tokens"
                              " WHERE session_id='sessW' GROUP BY activity")}
want = {"1.1": (4197, 0, 0, 0), "5.1": (1000, 0, 0, 0), "1.3": (902, 120, 80, 10000), "4.3": (2502, 60, 0, 15003),
        "4.4": (401, 180, 120, 15905), "5.4": (0, 100, 30, 37215)}
check("worked example: tokens per activity from step_tokens", per == want, per)
grp = {r[0]: r[1:] for r in q("SELECT g.grp, SUM(label_input), SUM(label_output), SUM(label_reasoning), SUM(label_cached)"
                              " FROM step_tokens t JOIN work_activities g ON g.id = t.activity WHERE session_id='sessW' GROUP BY g.grp")}
check("worked example: tokens per group", grp == {"1": (5099, 120, 80, 10000), "4": (2903, 240, 120, 30908), "5": (1000, 100, 30, 37215)}, grp)
m = q("SELECT SUM(input_tokens + cache_read_tokens + cache_write_tokens), SUM(output_tokens) FROM messages WHERE session_id='sessW'")[0]
s = q("SELECT SUM(label_input + label_cached), SUM(label_output + COALESCE(label_reasoning, 0)) FROM step_tokens WHERE session_id='sessW'")[0]
check("worked example: Input + Cached = in + cr + cw = 87,125 and Output + Reasoning = 690", m == s == (87125, 690), (m, s))
t300 = {}
for a, b, secs in steps.step_time(conn, "sessW", 300):
    t300[a] = t300.get(a, 0) + secs
check("worked example: time per activity at idle 300", t300 == {"1.1": 2, "1.3": 18, "4.3": 70, "4.4": 15, "5.4": 20}, t300)
t30 = steps.step_time(conn, "sessW", 30)
check("worked example: idle 30 drops the 60 s gap (total 65, 4.3 time 10)", sum(x[2] for x in t30) == 65 and sum(x[2] for x in t30 if x[0] == "4.3") == 10, t30)
by = {}
for a, b, secs in steps.step_time(conn, "sessW", 300):
    by[b] = by.get(b, 0) + secs
check("worked example: basis shares (rule 88 s, proxy 37 s)", by == {"rule": 88, "proxy": 37}, by)
check("coarse is 0 for steps imported with bash_cmd", q("SELECT SUM(coarse) FROM step_work")[0][0] == 0)

for idle in (300, 30):
    agent = dict(conn.execute(queries.SESSIONS + " SELECT session_id, agent_s FROM s", {"since": None, "project": None, "idle": idle}).fetchall())
    mine = {sid: sum(x[2] for x in steps.step_time(conn, sid, idle)) for sid in agent}
    check("step time sums to agent_s for every session at idle %d" % idle, mine == agent and len(agent) == 4, (mine, agent))
tk = q("SELECT SUM(label_input + label_cached), SUM(label_output + COALESCE(label_reasoning, 0)) FROM step_tokens")[0]
mt = q("SELECT SUM(input_tokens + cache_read_tokens + cache_write_tokens), SUM(output_tokens) FROM messages")[0]
check("all four labels sum exactly to the message totals, all sessions", tk == mt, (tk, mt))

# privacy: nothing from synthetic prompt, reply, command, or attachment text reaches the database
dump = "\n".join(conn.iterdump())
check("privacy: synthetic text is absent from the whole database", SECRET not in dump)
okwords = set(w for v in ingest.SUBCOMMANDS.values() for w in v)
cmds = [r[0] for r in q("SELECT DISTINCT bash_cmd FROM tool_calls WHERE bash_cmd IS NOT NULL")]
check("privacy: stored command words are a command name plus an allowlisted word only",
      all(len(c.split()) == 1 or c.split()[-1] in okwords or c.split()[1] == "-m" for c in cmds), cmds)
check("privacy: step_work and work_activities hold only ids, labels, and numbers",
      all(isinstance(v, (int, float, type(None))) or (isinstance(v, str) and len(v) <= 40) for r in q("SELECT * FROM step_work") for v in r))

# classify re-runs with identical rows; a changed user file reclassifies old steps; a bad file leaves rows alone
before = q("SELECT * FROM step_work ORDER BY message_id")
r = tr("classify")
check("classify re-runs with identical rows and prints turns and steps",
      r.returncode == 0 and "classified" in r.stdout and ", %d steps" % n_msgs in r.stdout and q("SELECT * FROM step_work ORDER BY message_id") == before, r.stdout + r.stderr)
mine_file = os.path.join(tmp, "mine.toml")
open(mine_file, "w").write(BASE + '[[rules]]\nactivity = "1.1"\ntools = ["Read", "Edit"]\n[[rules]]\nactivity = "5.1"\ntools = ["Bash"]\n')
e2 = dict(env, TRACKER_ACTIVITIES=mine_file)
r = tr("report", e=e2)
check("a changed user rules file reclassifies old steps on the next command",
      r.returncode == 0 and q("SELECT activity FROM step_work WHERE message_id='wA'") == [("1.1",)] and q("SELECT activity FROM step_work WHERE message_id='wB'") == [("5.1",)], r.stderr)
keep = q("SELECT * FROM step_work ORDER BY message_id")
open(mine_file, "w").write(BASE + '[[rules]]\nactivity = "1.1"\npaths = ["x"]\nextension = ["py"]\n')
r = tr("import", e=e2)
check("a bad rules file exits 1 naming the rule, says the import was saved, leaves rows alone",
      r.returncode == 1 and "activity rule 1 (1.1)" in r.stderr and "unknown key" in r.stderr and "import was saved" in r.stderr
      and "files new" in r.stdout and q("SELECT * FROM step_work ORDER BY message_id") == keep, (r.stdout, r.stderr))
open(env["TRACKER_WORK_TYPES"], "w").write('[[types]]\nname = "x"\nfoo = ["y"]\n')
open(mine_file, "w").write(BASE + '[[rules]]\nactivity = "5.1"\ntools = ["Read"]\n')
r = tr("import", e=e2)
check("a bad work types file does not block step classification (and the reverse)",
      r.returncode == 1 and "work types:" in r.stderr and q("SELECT activity FROM step_work WHERE message_id='wA'") == [("5.1",)], r.stderr)
os.remove(env["TRACKER_WORK_TYPES"])
tr("import")  # shipped rules again

# ---- CL-3.1 & CL-3.2: {steps}, queries.STEPS, Activities dashboard -------------------------------------------
def run_steps_sql(idle=300, project=None, model=None):
    p = {"since": None, "project": project, "model": model, "idle": idle}
    return conn.execute(queries.STEPS + " SELECT activity, SUM(agent_s) FROM st GROUP BY activity", p).fetchall()

check("CL-3.1: queries.STEPS matches sessW at idle 300 and idle 30",
      dict(run_steps_sql(300, "/work/w")) == {"1.1": 2, "1.3": 18, "4.3": 70, "4.4": 15, "5.4": 20}
      and sum(dict(run_steps_sql(30, "/work/w")).values()) == 65
      and dict(run_steps_sql(30, "/work/w")).get("4.3") == 10, (run_steps_sql(300, "/work/w"), run_steps_sql(30, "/work/w")))
st_all = dict(conn.execute(queries.STEPS + " SELECT session_id, SUM(agent_s) FROM st GROUP BY session_id",
                           {"since": None, "project": None, "model": None, "idle": 300}).fetchall())
sess_all = dict(conn.execute(queries.SESSIONS + " SELECT session_id, agent_s FROM s", {"since": None, "project": None, "idle": 300}).fetchall())
check("CL-3.1: {steps} agent_s equals {sessions} agent_s for every session", st_all == sess_all, (st_all, sess_all))

cfg_d = serve.load_config()
check("CL-3.2: shipped dashboards.toml has no errors", not cfg_d["errors"], cfg_d["errors"])
act_d = next(d for d in cfg_d["dashboards"] if d["name"] == "Activities")
gaps = [(p["title"], v) for p in act_d["panels"] for v in set(serve.panel_vars(cfg_d, act_d)) - {"idle"}
        if not re.search(r":%s\b" % v, serve.expand(p["sql"]))]
check("CL-3.2: every Activities panel uses every variable except idle", not gaps, gaps)

for label, qs in (("defaults", {}), ("model=demo-model-a", {"model": ["demo-model-a"]})):
    tot_r = serve.run_panel(db, cfg_d, dict(qs, d=["Overview"], p=["Totals"]))
    tot = dict(zip(tot_r["columns"], tot_r["rows"][0]))
    tot_tokens = tot["input"] + tot["output"] + tot["cache_read"] + tot["cache_write"]
    grp_r = serve.run_panel(db, cfg_d, dict(qs, d=["Activities"], p=["Share by group"]))
    act_r = serve.run_panel(db, cfg_d, dict(qs, d=["Activities"], p=["Time and tokens by activity"]))
    day_r = serve.run_panel(db, cfg_d, dict(qs, d=["Activities"], p=["Agent time per day by group"]))
    rsn_r = serve.run_panel(db, cfg_d, dict(qs, d=["Activities"], p=["Reasoning by group"]))
    bas_r = serve.run_panel(db, cfg_d, dict(qs, d=["Activities"], p=["How steps were labeled"]))
    ovh_r = serve.run_panel(db, cfg_d, dict(qs, d=["Activities"], p=["Session start overhead (estimate)"]))
    check("CL-3.2 (%s): all 6 Activities panels return rows" % label,
          all(r["rows"] for r in (grp_r, act_r, day_r, rsn_r, bas_r, ovh_r)))
    check("CL-3.2 (%s): group and activity agent_s and tokens match Overview/Totals" % label,
          sum(r[1] for r in grp_r["rows"]) == tot["agent_s"]
          and sum(r[2] for r in grp_r["rows"]) == tot_tokens
          and sum(r[3] for r in act_r["rows"]) == tot["agent_s"]
          and sum(r[4] + r[5] + r[6] + r[7] for r in act_r["rows"]) == tot_tokens
          and sum(r[2] for r in day_r["rows"]) == tot["agent_s"], (tot, grp_r["rows"], act_r["rows"]))

ov_w = serve.run_panel(db, cfg_d, {"d": ["Activities"], "p": ["Share by group"], "project": ["/work/w"]})
check("CL-3.2: worked example group rows match by hand",
      ov_w["rows"] == [
          ["Discovery & Context", 20, 5099 + 120 + 80 + 10000, 1],
          ["Testing & Verification", 85, 2903 + 240 + 120 + 30908, 2],
          ["Operations & Meta", 20, 1000 + 100 + 30 + 37215, 2],
      ], ov_w["rows"])
ovh_w = serve.run_panel(db, cfg_d, {"d": ["Activities"], "p": ["Session start overhead (estimate)"], "project": ["/work/w"]})
check("CL-3.2: worked example overhead row matches by hand", ovh_w["rows"] == [[1, 1, 5003, 4003, 1000]], ovh_w["rows"])
wt_r = serve.run_panel(db, cfg_d, {"d": ["Work types"], "p": ["Time and tokens per work type"]})
check("CL-3.2: legacy Work types panel still runs", len(wt_r["rows"]) >= 1)
ql = subprocess.run([sys.executable, "-I", os.path.join(src_dir, "tracker.py"), "query", "--list"],
                    env=env, capture_output=True, text=True)
qids = {e["panel"] for e in json.loads(ql.stdout)}
check("CL-3.2: tracker query --list includes old and new ids",
      "Work types/Time and tokens per work type" in qids and "Activities/Time and tokens by activity" in qids, ql.stdout)

# a crash between ingest and classify catches up on the next import
w2 = Writer(T0 + 50000, "sessW", "/work/w")
w2.user(900, "third", origin={"kind": "human"})
w2.asst(910, "wF", [use("wf", "Grep", pattern="x")], usage(1, 5, 100, 10))
with open(os.path.join(root, "-work-w", "sessW.jsonl"), "a") as f:
    f.write("\n".join(w2.lines) + "\n")
raw = ingest.connect(db)
ingest.run(raw, root)
raw.close()
check("after ingest without classify the new step has no row", q("SELECT COUNT(*) FROM step_work WHERE message_id='wF'")[0][0] == 0)
tr("import")
check("the next import catches up", q("SELECT activity FROM step_work WHERE message_id='wF'") == [("1.2",)])

# the --full hint
HINT = "were read before reasoning tokens"
files_with_bash = sum(1 for dp, _, fs in os.walk(root) for f in fs if f.endswith(".jsonl") and '"name": "Bash"' in open(os.path.join(dp, f)).read()
                      and (f.startswith("agent-") or os.path.basename(dp).startswith("-work")))
conn.execute("UPDATE tool_calls SET bash_cmd = NULL")
conn.commit()
r = tr("import")
check("hint prints with the file count when bash_cmd values are missing",
      r.returncode == 0 and "%d transcripts %s" % (files_with_bash, HINT) in r.stdout and "tracker import --full" in r.stdout, (files_with_bash, r.stdout))
r = tr("import", "--full")
check("after import --full the hint is gone and bash_cmd is back",
      HINT not in r.stdout and q("SELECT COUNT(*) FROM tool_calls WHERE name='Bash' AND bash_cmd IS NULL AND bash_head IS NOT NULL")[0][0] == 0, r.stdout)
r = tr("import")
check("no hint on a plain import afterwards", HINT not in r.stdout)

# coarse flag from old rows
conn.close()
conn = sqlite3.connect(db)
conn.execute("UPDATE tool_calls SET bash_cmd = NULL WHERE tool_use_id = 'wb'")
conn.execute("UPDATE files SET imported_at = imported_at + 1 WHERE session_id = 'sessW'")  # the watermark moves, so the session is rederived
conn.commit()
conn.close()
tr("import")
conn = sqlite3.connect(db)
check("a Bash call without bash_cmd makes its step coarse, and falls back to bash_head (cd is 5.3)",
      conn.execute("SELECT coarse, activity FROM step_work WHERE message_id='wB'").fetchone() == (1, "5.3"))
conn.close()
shutil.rmtree(tmp)
fixtures.finish()
