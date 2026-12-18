#!/usr/bin/env python3
"""Writes a fake Claude Code transcript tree, to try the dashboard or reproduce the screenshots.

    python3 tools/make_demo.py OUT_DIR [--end YYYY-MM-DD] [--days 60]
    TRACKER_SOURCE=OUT_DIR TRACKER_DB=/tmp/demo.db python3 src/tracker.py serve

Everything is invented (projects, files, commands); nothing comes from real logs.
The same arguments always give the same files.
"""
import argparse
import functools
import json
import os
import random
import sys
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tests"))
from fixtures import Writer, text, usage, use  # noqa: E402

# name, model weights (opus, sonnet, haiku), effort, tool mix, files
PROJECTS = [
    ("webshop", (5, 4, 1), "high",
     dict(Read=5, Edit=5, Write=1, Grep=3, Bash=4, Skill=2, Agent=1, mcp=2),
     ["src/cart.py", "src/checkout.py", "src/api/orders.py", "tests/test_cart.py", "tests/test_checkout.py", "docs/api.md"]),
    ("mobile-app", (2, 6, 2), "medium",
     dict(Read=5, Edit=6, Write=2, Grep=2, Bash=3, Skill=1, Agent=1, mcp=3),
     ["app/screens/Home.tsx", "app/screens/Profile.tsx", "app/lib/api.ts", "app/lib/api.test.ts", "README.md"]),
    ("data-pipeline", (1, 7, 2), "medium",
     dict(Read=6, Edit=4, Write=1, Grep=4, Bash=6, Skill=1, Agent=2, mcp=0),
     ["etl/load.py", "etl/transform.py", "etl/schema.sql", "tests/test_transform.py", "docs/runbook.md"]),
    ("docs-site", (0, 3, 7), "low",
     dict(Read=6, Edit=5, Write=3, Grep=2, Bash=1, Skill=3, Agent=0, mcp=1),
     ["content/intro.md", "content/guide.md", "content/faq.md", "site/config.yaml", "README.md"]),
]
MODELS = ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"]
SKILLS = ["brainstorming", "test-driven-development", "code-review", "write-docs", "systematic-debugging",
          "release-notes", "db-migrations", "pdf-tools"]
USED_SKILLS = SKILLS[:5]
MCP_TOOLS = ["mcp__github__create_pr", "mcp__github__search_issues", "mcp__browser__navigate",
             "mcp__browser__screenshot", "mcp__figma__get_frame"]
USED_MCP = MCP_TOOLS[:4]
BASH = ["git status", "git diff", "pytest -q tests", "npm run build", "npm test", "ls -la", "python3 etl/load.py"]
SUBAGENTS = ["explorer", "code-reviewer", "test-runner"]


def setup_for(day_index, days):
    """Two setups: the second half of the period adds skills, an MCP server, and a longer CLAUDE.md."""
    late = day_index >= days // 2
    return dict(version="2.2.0" if late else "2.1.0",
                skills=SKILLS if late else SKILLS[:5],
                tools=MCP_TOOLS if late else MCP_TOOLS[:3],
                claude_md=5200 if late else 1800)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--end", default=date.today().isoformat())
    ap.add_argument("--days", type=int, default=60)
    a = ap.parse_args()
    rng = random.Random(7)
    end = date.fromisoformat(a.end)
    n = [0]

    def nid(p):
        n[0] += 1
        return "%s_%d" % (p, n[0])

    sessions = 0
    for d in range(a.days):
        day = end - timedelta(days=a.days - 1 - d)
        if day.weekday() >= 5 and rng.random() < 0.8:
            continue
        setup = setup_for(d, a.days)
        for _ in range(rng.randint(1, 4)):
            name, mw, effort, mix, files = rng.choice(PROJECTS)
            cwd = "/work/" + name
            model = rng.choices(MODELS, mw)[0]
            start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp() + rng.randint(2, 9) * 3600 + rng.randint(0, 3599)
            sid = nid("sess")
            w = Writer(start, sid, cwd)
            w.line = functools.partial(w.line, version=setup["version"])  # every line carries the Claude Code version
            w.line("attachment", 0, attachment={"type": "skill_listing", "names": setup["skills"], "skillCount": len(setup["skills"])})
            w.line("attachment", 0, attachment={"type": "instructions", "files": [{"path": cwd + "/CLAUDE.md", "content": "x" * setup["claude_md"]}]})
            w.line("attachment", 0, attachment={"type": "deferred_tools_delta", "addedNames": setup["tools"]})
            t = 0
            subs = []
            for _p in range(rng.randint(2, 7)):
                t += rng.choice([20, 45, 90, 150, 300, 1500]) if rng.random() < .95 else 2400
                w.user(t, "demo prompt", origin={"kind": "human"})
                for _s in range(rng.randint(2, 8)):
                    t += rng.randint(4, 40)
                    kind = rng.choices(list(mix), list(mix.values()))[0]
                    tid, mid = nid("tu"), nid("msg")
                    path = rng.choice(files)
                    if kind == "mcp":
                        blk = use(tid, rng.choice(USED_MCP), q="demo")
                    elif kind == "Skill":
                        blk = use(tid, "Skill", skill=rng.choice(USED_SKILLS))
                    elif kind == "Agent":
                        blk = use(tid, "Agent", subagent_type=rng.choice(SUBAGENTS), description="demo")
                        subs.append((tid, t))
                    elif kind == "Bash":
                        blk = use(tid, "Bash", command=rng.choice(BASH))
                    elif kind == "Grep":
                        blk = use(tid, "Grep", pattern="demo")
                    else:
                        blk = use(tid, kind, file_path=cwd + "/" + path)
                    big = 3 if kind in ("Write", "Agent") else 1
                    u = usage(rng.randint(2, 40), rng.randint(80, 900) * big, rng.randint(20000, 140000),
                              rng.choice([0, 0, 800, 4000, 12000]), think=rng.choice([None, 120, 600]))
                    w.asst(t, mid, [text(), blk], u, model=model, perTurnEffort=effort)
                    t += rng.randint(1, 12)
                    w.results(t, tid)
                w.asst(t + 3, nid("msg"), [text()], usage(5, rng.randint(150, 700), rng.randint(30000, 140000)), model=model, perTurnEffort=effort)
                t += 3
            base = os.path.join(a.out, "-work-" + name)
            os.makedirs(base, exist_ok=True)
            w.save(os.path.join(base, sid + ".jsonl"))
            for i, (tuid, st) in enumerate(subs):
                aid = "a%d" % i
                sw = Writer(start, sid, cwd, agent=aid)
                sw.user(st + 1, "do the task")
                sw.asst(st + 6, nid("msg"), [use(nid("tu"), "Read", file_path=cwd + "/" + files[0])],
                        usage(6, rng.randint(100, 500), rng.randint(5000, 40000)), model=MODELS[2])
                sw.asst(st + 14, nid("msg"), [text()], usage(4, rng.randint(100, 600), rng.randint(5000, 40000)), model=MODELS[2])
                sub = os.path.join(base, sid, "subagents")
                sw.save(os.path.join(sub, "agent-%s.jsonl" % aid))
                meta = dict(agentType=rng.choice(SUBAGENTS), model=MODELS[2], effort="low", toolUseId=tuid, spawnDepth=1, finished=True)
                with open(os.path.join(sub, "agent-%s.meta.json" % aid), "w") as f:
                    json.dump(meta, f)
            sessions += 1
    print("wrote %d sessions under %s" % (sessions, a.out))


if __name__ == "__main__":
    main()
