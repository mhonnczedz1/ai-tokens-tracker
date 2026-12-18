"""Work type per turn (a human prompt up to the next one) from rules in work_types.toml. First match wins."""
import bisect
import fnmatch
import hashlib
import json
import os
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
EDIT_TOOLS = {"Edit", "Write", "NotebookEdit", "edit_file", "write_file", "replace"}
VERSION = 2  # raise when classification code changes meaning, so old turns are reclassified
KEYS = {"name", "tools", "only_tools", "paths", "skills", "bash"}


class RulesError(ValueError):
    pass


def load_rules(path=None):
    """Rules from the user file if it exists (env TRACKER_WORK_TYPES), else the shipped list. Raises RulesError."""
    user = path or os.environ.get("TRACKER_WORK_TYPES") or os.path.expanduser("~/.claude/tracker/work_types.toml")
    f = Path(user) if os.path.exists(user) else HERE / "work_types.toml"
    try:
        rules = tomllib.loads(f.read_text()).get("types")
    except (tomllib.TOMLDecodeError, OSError) as e:
        raise RulesError("work types file: %s" % e)
    if not isinstance(rules, list) or not rules:
        raise RulesError("work types file has no [[types]] rules")
    for i, r in enumerate(rules):
        who = 'work type rule "%s"' % (r.get("name", i + 1) if isinstance(r, dict) else i + 1)
        if not isinstance(r, dict) or not isinstance(r.get("name"), str):
            raise RulesError(who + ": needs a text name")
        bad = sorted(set(r) - KEYS)
        if bad:
            raise RulesError("%s: unknown key %s (allowed: %s)" % (who, ", ".join('"%s"' % k for k in bad), ", ".join(sorted(KEYS))))
        if not set(r) - {"name"}:
            raise RulesError(who + ": lists no conditions")
        for k in set(r) - {"name"}:
            if not (isinstance(r[k], list) and r[k] and all(isinstance(x, str) for x in r[k])):
                raise RulesError('%s: "%s" must be a non-empty list of text' % (who, k))
    return rules


def rules_hash(rules):
    return hashlib.sha1(json.dumps([VERSION, rules], sort_keys=True).encode()).hexdigest()[:10]


def hit(globs, values):
    """A glob without "/" matches only the last path component (the file name), so "test_*" skips "latest_x.py"."""
    return any(fnmatch.fnmatchcase((os.path.basename(v) if "/" not in g else v).lower(), g.lower()) for v in values if v for g in globs)


def work_type(rules, calls, edits, skills, heads):
    """calls: tool names in the turn; edits: edited file paths; skills: skill names; heads: Bash first words."""
    for r in rules:
        if ("tools" in r and not hit(r["tools"], calls)) or ("paths" in r and not hit(r["paths"], edits)) \
                or ("skills" in r and not hit(r["skills"], skills)) or ("bash" in r and not hit(r["bash"], heads)) \
                or ("only_tools" in r and not (calls and all(hit(r["only_tools"], [c]) for c in calls))):
            continue
        return r["name"]
    return "other"


def stale_sessions(conn, rhash):
    """Sessions with prompts that have no classified turns, were classified by other rules, or whose files
    were imported again since (per-session watermark, so a crash between import and classify catches up)."""
    return [r[0] for r in conn.execute(
        """SELECT session_id FROM sessions s WHERE n_prompts > 0 AND (
             NOT EXISTS (SELECT 1 FROM turn_work t WHERE t.session_id = s.session_id)
             OR EXISTS (SELECT 1 FROM turn_work t WHERE t.session_id = s.session_id
                        AND (t.rules_hash != ? OR t.wm IS NOT (SELECT MAX(imported_at) FROM files WHERE session_id = s.session_id))))""",
        (rhash,))]


def classify(conn, rules, sessions=None):
    """Delete and rewrite turn_work for the given sessions (default all). Returns the number of turns written."""
    rh, n = rules_hash(rules), 0
    ids = list(sessions) if sessions is not None else [r[0] for r in conn.execute("SELECT session_id FROM sessions")]
    with conn:
        for sid in ids:
            wm = conn.execute("SELECT MAX(imported_at) FROM files WHERE session_id=?", (sid,)).fetchone()[0]
            starts = [r[0] for r in conn.execute(
                "SELECT DISTINCT ts FROM activity WHERE session_id=? AND kind='prompt' ORDER BY ts", (sid,))]
            turns = [dict(calls=[], edits=[], skills=[], heads=[]) for _ in starts]
            def turn(ts):
                i = bisect.bisect_right(starts, ts) - 1
                return turns[i] if i >= 0 else None
            for ts, name, path, skill, head in conn.execute(
                    "SELECT ts, name, file_path, skill, bash_head FROM tool_calls WHERE session_id=?", (sid,)):
                t = turn(ts)
                if t:
                    t["calls"].append(name)
                    t["edits"] += [path] if name in EDIT_TOOLS and path else []
                    t["skills"] += [skill] if skill else []
                    t["heads"] += [head] if head else []
            for ts, skill in conn.execute("SELECT ts, skill FROM skill_uses_shown WHERE session_id=? AND via='slash'", (sid,)):
                t = turn(ts)
                if t:
                    t["skills"].append(skill)
            conn.execute("DELETE FROM turn_work WHERE session_id=?", (sid,))
            for ts, t in zip(starts, turns):
                conn.execute("INSERT INTO turn_work VALUES (?,?,?,?,?)", (sid, ts, work_type(rules, **t), rh, wm))
                n += 1
    return n
