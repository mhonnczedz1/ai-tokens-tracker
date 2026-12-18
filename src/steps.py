"""Activity per step (one assistant message plus its tool calls) and its four token labels. Rules: activities.toml.
Stores no text: only ids, counts, and labels."""
import bisect
import hashlib
import json
import os
import re
import tomllib
from pathlib import Path

from classify import RulesError, hit

HERE = Path(__file__).resolve().parent
VERSION = 2  # raise when classification code changes meaning, so old steps are reclassified
KEYS = {"activity", "tools", "paths", "bash", "skills", "write"}
REQUIRED = ("1.1", "2.1", "4.1", "4.4", "5.1", "5.4")
ID = re.compile(r"[0-9]+\.[0-9]+")
DEBUG_FROM = {"1.2", "1.3", "3.1", "3.2", "4.3", "5.3"}  # rule activities that a failed command can turn into 4.4
SEEN_TOOLS = {"Edit", "Write", "NotebookEdit", "edit_file", "write_file", "replace"}
WRITE_TOOLS = {"Write", "write_file"}
READ_TOOLS = {"Read", "read_file", "read_many_files"}
SHELL_TOOLS = {"Bash", "run_command", "run_shell_command"}


def load_rules(path=None):
    """Rules from the user file if it exists (env TRACKER_ACTIVITIES), else the shipped file. Raises RulesError naming the rule."""
    user = path or os.environ.get("TRACKER_ACTIVITIES") or os.path.expanduser("~/.claude/tracker/activities.toml")
    f = Path(user) if os.path.exists(user) else HERE / "activities.toml"
    try:
        cfg = tomllib.loads(f.read_text())
    except (tomllib.TOMLDecodeError, OSError) as e:
        raise RulesError("activities file: %s" % e)
    groups, acts, rules = cfg.get("groups"), cfg.get("activities"), cfg.get("rules")
    if not (isinstance(groups, dict) and isinstance(acts, dict) and isinstance(rules, list) and rules):
        raise RulesError("activities file needs [groups], [activities], and [[rules]]")
    for a, name in list(groups.items()) + list(acts.items()):
        if not isinstance(name, str):
            raise RulesError('activities file: "%s" needs a text name' % a)
    for a in acts:
        if not ID.fullmatch(a):
            raise RulesError('activity "%s": ids look like 1.2' % a)
        if a.split(".")[0] not in groups:
            raise RulesError('activity "%s": group "%s" is not in [groups]' % (a, a.split(".")[0]))
    for a in REQUIRED:
        if a not in acts:
            raise RulesError('activities file must define "%s" (a fixed proxy uses it)' % a)
    for i, r in enumerate(rules, 1):
        who = "activity rule %d%s" % (i, " (%s)" % r["activity"] if isinstance(r, dict) and isinstance(r.get("activity"), str) else "")
        if not isinstance(r, dict) or not isinstance(r.get("activity"), str):
            raise RulesError(who + ": needs an activity id")
        bad = sorted(set(r) - KEYS)
        if bad:
            raise RulesError("%s: unknown key %s (allowed: %s)" % (who, ", ".join('"%s"' % k for k in bad), ", ".join(sorted(KEYS))))
        if r["activity"] not in acts:
            raise RulesError('%s: unknown activity "%s"' % (who, r["activity"]))
        if not set(r) - {"activity"}:
            raise RulesError(who + ": lists no conditions")
        for k in set(r) - {"activity"}:
            if not (isinstance(r[k], list) and r[k] and all(isinstance(x, str) for x in r[k])):
                raise RulesError('%s: "%s" must be a non-empty list of text' % (who, k))
        if set(r.get("write", [])) - {"create", "update"}:
            raise RulesError('%s: "write" may only list "create" and "update"' % who)
    return cfg


def rules_hash(cfg):
    return hashlib.sha1(json.dumps([VERSION, cfg], sort_keys=True).encode()).hexdigest()[:10]


def matches(r, c):
    """One rule against one call dict: name, path, cmd (bash_cmd, else bash_head), skill, write."""
    return not (("tools" in r and not hit(r["tools"], [c["name"]])) or ("paths" in r and not hit(r["paths"], [c["path"]]))
                or ("bash" in r and not hit(r["bash"], [c["cmd"]])) or ("skills" in r and not hit(r["skills"], [c["skill"]]))
                or ("write" in r and c["write"] not in r["write"]))


def rule_index(rules, calls):
    """Index of the earliest rule that any call matches, else None."""
    best = None
    for c in calls:
        for i, r in enumerate(rules[:best]):
            if matches(r, c):
                best = i
                break
    return best


def mark_writes(steps):
    """Write is an update when the same path appeared earlier in the session (read without error, edited, or written)."""
    seen = set()
    for s in steps:
        for c in s["calls"]:
            if c["name"] in WRITE_TOOLS:
                c["write"] = "update" if c["path"] in seen else "create"
            if c["path"] and (c["name"] in SEEN_TOOLS or (c["name"] in READ_TOOLS and not c["err"])):
                seen.add(c["path"])


def classify_steps(cfg, steps, listing=()):
    """steps: dicts (id, chain, ts, turn, inp, out, cr, cw, think, calls) in (ts, id) order; listing: (ts, chars) pairs.
    Returns one dict per step: activity, basis, coarse, input_activity, input_basis, label_*, est_tools."""
    rules, n = cfg["rules"], len(steps)
    mark_writes(steps)
    key = lambda s: (s["chain"], s["turn"])
    last = {key(s): i for i, s in enumerate(steps)}
    before, cur = [], {}
    for i, s in enumerate(steps):
        before.append(cur.get(s["chain"]))
        cur[s["chain"]] = i
    ri = [rule_index(rules, s["calls"]) for s in steps]
    rule_act = [rules[r]["activity"] if r is not None else "unclassified" if s["calls"] else None for r, s in zip(ri, steps)]
    act = list(rule_act)
    basis = ["rule" if r is not None else "none" if s["calls"] else "proxy" for r, s in zip(ri, steps)]
    # 4.4: the one step right after a failed command that is not a search or read
    for i, s in enumerate(steps):
        p = before[i]
        if p is None or steps[p]["turn"] != s["turn"]:
            continue
        failed = any(c["name"] in SHELL_TOOLS and c["err"] and
                     (lambda k: k is None or rules[k]["activity"] not in ("1.2", "1.3"))(rule_index(rules, [c])) for c in steps[p]["calls"])
        if failed and (rule_act[i] in DEBUG_FROM or (rule_act[i] is None and last[key(s)] != i)):
            act[i], basis[i] = "4.4", "proxy"
    # 4.1: a read of test files, when a later step of the chain and turn writes tests
    test_globs = [r["paths"] for r in rules if r["activity"] == "4.2" and "paths" in r]
    later = set()
    for i in range(n - 1, -1, -1):
        reads = [c for c in steps[i]["calls"] if c["name"] in READ_TOOLS]
        if rule_act[i] == "1.3" and act[i] == "1.3" and key(steps[i]) in later and reads \
                and all(any(hit(g, [c["path"]]) for g in test_globs) for c in reads):
            act[i], basis[i] = "4.1", "proxy"
        if rule_act[i] == "4.2":
            later.add(key(steps[i]))
    # text-only steps: the last step of its chain and turn reports (5.4), earlier ones reason (2.1)
    for i, s in enumerate(steps):
        if act[i] is None:
            act[i] = "5.4" if last[key(s)] == i else "2.1"
    out, first_main = [], True
    for i, s in enumerate(steps):
        p = before[i]
        fresh = s["inp"] + s["cw"]
        total = fresh + s["cr"]
        inp = fresh if p is None else min(fresh, max(0, total - steps[p]["total"]))
        s["total"] = total
        think = None if s["think"] is None else min(s["think"], s["out"])
        est = 0
        if p is None and s["chain"] is None and first_main:  # the session's first main step
            est = min(inp, sum(ch for t, ch in listing if t <= s["ts"] and ch) // 4)
        first_main = first_main and s["chain"] is not None
        to = ("1.1", "proxy") if p is None or steps[p]["turn"] != s["turn"] else (act[p], basis[p])
        out.append(dict(
            activity=act[i], basis=basis[i], coarse=int(any(c["coarse"] for c in s["calls"])),
            input_activity=to[0], input_basis=to[1], label_input=inp, label_output=s["out"] - (think or 0),
            label_reasoning=think, label_cached=s["cr"] + fresh - inp, est_tools=est))
    return out


def stale_sessions(conn, rhash):
    """Sessions with messages that have no step rows, were classified by other rules, or whose files were imported again."""
    return [r[0] for r in conn.execute(
        """SELECT session_id FROM sessions s WHERE EXISTS (SELECT 1 FROM messages m WHERE m.session_id = s.session_id) AND (
             NOT EXISTS (SELECT 1 FROM step_work w WHERE w.session_id = s.session_id)
             OR EXISTS (SELECT 1 FROM step_work w WHERE w.session_id = s.session_id
                        AND (w.rules_hash != ? OR w.wm IS NOT (SELECT MAX(imported_at) FROM files WHERE session_id = s.session_id))))""",
        (rhash,))]


def classify(conn, cfg, sessions=None):
    """Delete and rewrite step_work (and work_activities) for the given sessions (default all). Returns the step count."""
    rh, n = rules_hash(cfg), 0
    ids = list(sessions) if sessions is not None else [r[0] for r in conn.execute("SELECT session_id FROM sessions")]
    with conn:
        conn.execute("DELETE FROM work_activities")
        conn.executemany("INSERT INTO work_activities VALUES (?,?,?,?)",
                         [(a, nm, a.split(".")[0], cfg["groups"][a.split(".")[0]]) for a, nm in cfg["activities"].items()]
                         + [("unclassified", "Unclassified", "unclassified", "Unclassified")])
        for sid in ids:
            wm = conn.execute("SELECT MAX(imported_at) FROM files WHERE session_id=?", (sid,)).fetchone()[0]
            prompts = [r[0] for r in conn.execute("SELECT DISTINCT ts FROM activity WHERE session_id=? AND kind='prompt' ORDER BY ts", (sid,))]
            calls = {}
            for mid, name, path, cmd, head, skill, err in conn.execute(
                    "SELECT message_id, name, file_path, bash_cmd, bash_head, skill, is_error FROM tool_calls WHERE session_id=? ORDER BY rowid", (sid,)):
                calls.setdefault(mid, []).append(dict(name=name, path=path, cmd=cmd or head, skill=skill, err=err, write=None,
                                                      coarse=name in SHELL_TOOLS and cmd is None and head is not None))
            steps = []
            for mid, agent, ts, i, o, cr, cw, think in conn.execute(
                    "SELECT message_id, agent_id, ts, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, thinking_tokens"
                    " FROM messages WHERE session_id=? ORDER BY ts, message_id", (sid,)):
                k = bisect.bisect_right(prompts, ts) - 1
                steps.append(dict(id=mid, chain=agent, ts=ts, turn=prompts[k] if k >= 0 else None, inp=i, out=o, cr=cr, cw=cw,
                                  think=think, calls=calls.get(mid, [])))
            listing = conn.execute("SELECT ts, chars FROM context_items WHERE session_id=? AND kind='listing'", (sid,)).fetchall()
            conn.execute("DELETE FROM step_work WHERE session_id=?", (sid,))
            for s, r in zip(steps, classify_steps(cfg, steps, listing)):
                conn.execute("INSERT INTO step_work VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                             (s["id"], sid, s["chain"], s["ts"], s["turn"], r["activity"], r["basis"], r["coarse"], r["input_activity"],
                              r["input_basis"], r["label_input"], r["label_output"], r["label_reasoning"], r["label_cached"],
                              r["est_tools"], rh, wm))
                n += 1
    return n


def step_time(conn, sid, idle=300):
    """[(activity, basis, seconds)], one per counted gap (the gaps behind agent_s). A gap goes to the latest step of its turn
    that started at or before the gap's end; a gap with no step goes to 1.1 (proxy). The CL-3 SQL does the same."""
    acts = conn.execute("SELECT ts, kind FROM activity WHERE session_id=? ORDER BY ts, rowid", (sid,)).fetchall()
    by_turn = {}
    for ts, turn, act, basis in conn.execute("SELECT ts, turn_start, activity, basis FROM step_work WHERE session_id=? ORDER BY ts, message_id", (sid,)):
        by_turn.setdefault(turn, ([], []))[0].append(ts)
        by_turn[turn][1].append((act, basis))
    out, turn, prev = [], None, None
    for ts, kind in acts:
        if kind == "prompt":
            turn = ts
        elif prev is not None and turn is not None and ts - prev <= idle:
            tss, owners = by_turn.get(turn, ([], []))
            i = bisect.bisect_right(tss, ts) - 1
            out.append((*owners[i], ts - prev) if i >= 0 else ("1.1", "proxy", ts - prev))
        prev = ts
    return out
