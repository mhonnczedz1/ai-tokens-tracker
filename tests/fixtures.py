"""Builds a synthetic transcript tree. Generic text only; nothing here comes from real logs."""
import json
import os
from datetime import datetime, timezone

T0 = datetime(2026, 1, 1, 10, 0, 0, tzinfo=timezone.utc).timestamp()
TB = T0 + 10000  # session B starts later
TD = T0 + 20000
SECRET = "FIXTURE-SECRET-TEXT"

# Hand-computed from the lines written below (see comments in build()).
EXPECTED = {
    "projects": {"/work/demo": 2},
    "sessions": 3,
    "A": {
        "prompts": 2, "wall_s": 1335,
        "active_300": 135, "agent_300": 125,
        "active_1800": 1335, "agent_1800": 125,
        "input": 152, "output": 124, "cache_read": 2600, "cache_write": 200,
        "messages": 9, "tool_calls": 7, "mcp_calls": 2, "skill_uses": 2,
    },
    "B": {"prompts": 1, "wall_s": 9, "active_300": 9, "agent_300": 9, "input": 4, "output": 4},
    "models": {"demo-model-a": 6 + 2, "demo-model-b": 3},  # message counts (A: 6, B: 2, sub and workflow: 3)
    "skipped": 4,  # unknown type, malformed line, non-numeric usage, attachment that is a string; known metadata types are ignored silently
    "D": {"prompts": 2, "bash_heads": ["curl", "run.sh"]},
    "lines": 0,  # filled in by build()
}


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def usage(i, o, cr=0, cw=0, w5=0, w1=0, think=None):
    u = {"input_tokens": i, "output_tokens": o, "cache_read_input_tokens": cr,
            "cache_creation_input_tokens": cw,
            "cache_creation": {"ephemeral_5m_input_tokens": w5, "ephemeral_1h_input_tokens": w1},
            "server_tool_use": {"web_search_requests": 0, "web_fetch_requests": 0}, "service_tier": "standard"}
    if think is not None:
        u["output_tokens_details"] = {"thinking_tokens": think}
    return u


class Writer:
    def __init__(self, base, sid, cwd, agent=None):
        self.base, self.sid, self.cwd, self.agent = base, sid, cwd, agent
        self.lines = []

    def line(self, typ, t, **kw):
        d = {"type": typ, "sessionId": self.sid, "cwd": self.cwd, "version": "1.0.0", "timestamp": iso(self.base + t)}
        if self.agent:
            d.update(isSidechain=True, agentId=self.agent)
        d.update(kw)
        self.lines.append(json.dumps(d))

    def user(self, t, content, **kw):
        self.line("user", t, message={"role": "user", "content": content}, **kw)

    def results(self, t, *ids, errors=()):
        self.user(t, [{"type": "tool_result", "tool_use_id": i, "content": "ok", "is_error": i in errors} for i in ids])

    def asst(self, t, mid, blocks, u, model="demo-model-a", **kw):
        self.line("assistant", t, requestId="req_" + mid,
                  message={"id": mid, "role": "assistant", "model": model, "content": blocks, "usage": u}, **kw)

    def save(self, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write("\n".join(self.lines) + "\n")
        return len(self.lines)


def use(i, name, **inp):
    return {"type": "tool_use", "id": i, "name": name, "input": inp}


def text(s="reply"):
    return {"type": "text", "text": s}


def build(root):
    """Writes the tree under root and returns EXPECTED with the line count filled in."""
    total = 0
    da = os.path.join(root, "-work-demo")
    db = os.path.join(root, "-work-demo--claude-worktrees-feat")
    dc = os.path.join(root, "-work-other")

    # Session A. Sorted activity times: 0 0 0 10(P) 20 22 25 30 40 41 50 55 60 70 80 85 90 95 100 110 115 120 1320(P) 1330 1335
    w = Writer(T0, "sessA", "/work/demo")
    w.line("attachment", 0, attachment={"type": "skill_listing", "names": ["demo-skill", "other-skill"], "skillCount": 2})
    w.line("attachment", 0, attachment={"type": "instructions", "files": [{"path": "/work/demo/CLAUDE.md", "content": "x" * 40}]})
    w.line("attachment", 0, attachment={"type": "deferred_tools_delta", "addedNames": ["mcp__demo_server__search", "mcp__solo"]})
    w.user(10, SECRET + " please read the file", origin={"kind": "human"})
    # one response streamed over 3 lines with the same id: thinking, text, tool_use
    u1 = usage(100, 50, 1000, 200, 150, 50)
    w.asst(20, "msg_1", [{"type": "thinking", "thinking": "hmm"}], u1)
    w.asst(22, "msg_1", [text()], u1)
    w.asst(25, "msg_1", [use("tu_read", "Read", file_path="/work/demo/a.py")], u1)
    w.results(30, "tu_read")
    u2 = usage(10, 20, 1500)
    w.asst(40, "msg_2", [use("tu_mcp", "mcp__demo_server__search", q="x"), use("tu_solo", "mcp__solo")], u2)
    w.asst(41, "msg_2", [use("tu_skill", "Skill", skill="demo-skill")], u2)
    w.results(50, "tu_mcp", "tu_solo", "tu_skill", errors=("tu_mcp",))
    w.asst(60, "msg_syn", [text("synthetic")], usage(0, 0), model="<synthetic>")
    w.asst(55, "msg_3", [text()], usage(5, 5))  # out of order: written after t=60
    w.line("system", 70, subtype="turn_duration", durationMs=60000)
    w.asst(80, "msg_4", [use("tu_agent", "Agent", subagent_type="explorer", description="look")], usage(20, 30))
    w.results(110, "tu_agent")
    w.asst(120, "msg_5", [text(), use("tu_bash", "Bash", command="pytest -q tests")], usage(1, 1))
    # 20 minute idle gap, then a slash-command prompt (no origin field)
    w.user(1320, "<command-name>/demo-cmd</command-name>\n<command-args></command-args>")
    w.asst(1330, "msg_6", [text()], usage(2, 2))
    w.user(1335, "background task finished", origin={"kind": "task-notification"})
    w.lines.append(json.dumps({"type": "cost-state", "totalDuration": 1}))
    w.lines.append(json.dumps({"type": "cost-state", "totalDuration": 2}))
    w.lines.append(json.dumps({"type": "mystery-type", "x": 1}))
    w.lines.append("{not json")
    total += w.save(os.path.join(da, "sessA.jsonl"))

    sub = os.path.join(da, "sessA", "subagents")
    s = Writer(T0, "sessA", "/work/demo", agent="x1")
    s.asst(20, "msg_1", [text()], u1)  # forked copy of a parent message: counted once, in the main file
    s.user(85, "do the task")
    s.asst(90, "msg_sub1", [use("tu_sub_read", "Read", file_path="/work/demo/b.py")], usage(7, 8, 100), model="demo-model-b")
    s.results(95, "tu_sub_read")
    s.asst(100, "msg_sub2", [text()], usage(3, 4), model="demo-model-b")
    total += s.save(os.path.join(sub, "agent-x1.jsonl"))
    meta = {"agentType": "explorer", "model": "demo-model-b", "effort": "low", "toolUseId": "tu_agent", "spawnDepth": 1, "finished": True}
    json.dump(meta, open(os.path.join(sub, "agent-x1.meta.json"), "w"))

    wf = os.path.join(sub, "workflows", "wf_1")
    k = Writer(T0, "sessA", "/work/demo", agent="w1")
    k.asst(115, "msg_wf1", [text()], usage(4, 4), model="demo-model-b")
    total += k.save(os.path.join(wf, "agent-w1.jsonl"))
    meta = dict(meta, agentType="worker", toolUseId="tu_wf")
    json.dump(meta, open(os.path.join(wf, "agent-w1.meta.json"), "w"))

    # Session B: launched in a worktree, later works in a subdirectory
    b = Writer(TB, "sessB", "/work/demo/.claude/worktrees/feat")
    b.user(0, "start", origin={"kind": "human"})
    b.cwd = "/work/demo/.claude/worktrees/feat/sub"
    b.asst(5, "msg_b1", [text()], usage(3, 3))
    b.asst(9, "msg_b2", [text()], usage(1, 1))
    total += b.save(os.path.join(db, "sessB.jsonl"))

    # Session C: metadata lines only
    os.makedirs(dc)
    with open(os.path.join(dc, "sessC.jsonl"), "w") as f:
        f.write(json.dumps({"type": "last-prompt", "sessionId": "sessC"}) + "\n")
        f.write(json.dumps({"type": "mode", "sessionId": "sessC"}) + "\n")
    total += 2

    # Session D: lines of unexpected shape and lines that look like prompts but are not
    d = Writer(TD, "sessD", "/work/extra")
    d.line("attachment", 0, attachment={"type": "skill_listing", "names": ["d-skill"]})
    d.user(1, "start", origin={"kind": "human"})
    d.user(2, "<local-command-stdout>out</local-command-stdout>")
    d.user(3, "[Request interrupted by user]")
    d.user(4, "<bash-input>ls</bash-input>")
    d.user(5, "a compacted summary", isCompactSummary=True)
    d.user(6, "hello there")  # no origin: a real prompt
    d.asst(10, "msg_d1", [
        use("tu_d_bash", "Bash", command="API_KEY=hunter2 curl x"),
        use("tu_d_bash2", "Bash", command="sudo ./bin/run.sh a"),
        {"type": "tool_use", "name": "Read", "input": {"file_path": "/work/extra/z.py"}},  # no id: skipped
        use("tu_d_badpath", "Read", file_path=5),
        use("tu_d_badskill", "Skill", skill=5)], usage(1, 1))
    d.asst(11, "msg_d2", [text()], usage(1, "abc"))  # non-numeric usage: whole line skipped
    d.line("attachment", 12, attachment="not an object")
    d.asst(13, "msg_d3", [text()], usage(1, 1), perTurnEffort="high", attributionMcpTool="demo_tool")
    d.lines.append(json.dumps({"type": "atis-latch"}))
    total += d.save(os.path.join(os.path.join(root, "-work-extra"), "sessD.jsonl"))
    e = Writer(TD, "sessD", "/work/extra", agent="d1")
    e.line("attachment", 0, attachment={"type": "skill_listing", "names": ["d-skill"]})  # copied from the parent
    total += e.save(os.path.join(root, "-work-extra", "sessD", "subagents", "agent-d1.jsonl"))

    # Not transcripts: must never be imported
    bad = json.dumps({"type": "assistant", "sessionId": "sessA", "timestamp": iso(T0 + 5),
                      "message": {"id": "msg_bad", "model": "demo-model-a", "content": [], "usage": usage(999, 999)}}) + "\n"
    for p in (os.path.join(da, "some-plugin", "log.jsonl"), os.path.join(wf, "journal.jsonl")):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w").write(bad)
    os.makedirs(os.path.join(da, "memory"), exist_ok=True)
    open(os.path.join(da, "memory", "MEMORY.md"), "w").write("notes\n")

    expected = json.loads(json.dumps(EXPECTED))
    expected["lines"] = total
    return expected


failures = []


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else "  " + str(detail)))
    if not cond:
        failures.append(name)


def finish():
    import sys
    print("\n%s" % ("all passed" if not failures else "%d failed" % len(failures)))
    sys.exit(1 if failures else 0)
