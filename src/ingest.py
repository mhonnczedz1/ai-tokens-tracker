"""Reads Claude Code, Gemini CLI, and Antigravity transcripts into SQLite, incrementally. Stores no prompt, reply, or tool output text."""
import hashlib
import json
import os
import re
import sqlite3
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlparse

SCHEMA = Path(__file__).with_name("schema.sql")
MIGRATIONS = {1: Path(__file__).with_name("schema_v2.sql")}  # additive scripts only: never drop data
SCHEMA3 = Path(__file__).with_name("schema_v3.sql")
V3_COLUMNS = (("messages", "thinking_tokens INTEGER"), ("tool_calls", "bash_cmd TEXT"))
V4_COLUMNS = (("sessions", "source TEXT"),)
LISTINGS = {"skill_listing", "deferred_tools_delta", "mcp_instructions_delta", "agent_listing_delta"}
# Subcommands kept in tool_calls.bash_cmd: only these fixed words are ever stored after the command name.
SUBCOMMANDS = {
    "git": "status diff add commit log show branch checkout switch push pull fetch merge rebase stash reset restore rm mv tag worktree remote clone init blame cherry-pick revert",
    "gh": "pr issue run api repo release auth",
    "npm yarn pnpm": "install i ci add remove uninstall update test run exec",
    "npx": "tsc jest vitest eslint prettier playwright mocha",
    "uv": "add remove sync lock pip run venv tool init",
    "pip pip3": "install uninstall",
    "poetry": "add remove install update lock run",
    "cargo": "add remove update build test check clippy fmt run install",
    "go": "get mod build test vet run install fmt",
    "make": "test build lint check all clean install",
    "brew": "install upgrade uninstall",
    "docker": "build run compose ps exec logs",
    "swift": "build test run",
    "node": "--test",
}
SUBCOMMANDS = {h: set(v.split()) for k, v in SUBCOMMANDS.items() for h in k.split()}
PY_MODULES = {"pytest", "unittest", "pip", "venv", "mypy", "ruff"}
CD_LIKE = {"cd", "pushd", "popd", "export", "source", ".", "set", "unset", "true"}
KNOWN = {"assistant", "user", "attachment", "system"}
# Metadata line types we know and deliberately ignore; anything else is counted as skipped.
IGNORED = {"last-prompt", "mode", "permission-mode", "queue-operation", "file-history-snapshot",
           "file-history-delta", "tools-used", "pr-link", "cost-state", "fork-context-ref",
           "ai-title", "continued-in", "agent-name", "atis-latch"}
FILE_TOOLS = {"Read", "Edit", "Write", "NotebookEdit"}
GEMINI_FILE_TOOLS = {"read_file", "read_many_files", "write_file", "replace"}
AGY_FILE_TOOLS = {"read_file", "write_file", "edit_file"}
AGY_KNOWN = {"USER_INPUT", "PLANNER_RESPONSE", "GENERIC", "CHECKPOINT", "SYSTEM_MESSAGE", "ERROR_MESSAGE"}
GEMINI_KNOWN = {"user", "gemini", "info", "error", "warning"}
WORKTREE = re.compile(r"/(\.claude/worktrees|\.worktrees)/[^/]+(/.*)?$")
SLASH = re.compile(r"<command-name>\s*/?([^<\s]+)")
NOT_PROMPT = ("<local-command", "[Request interrupted", "<bash-")
TABLES = ("messages", "tool_calls", "skill_uses", "activity", "context_items")


def connect(db):
    os.makedirs(os.path.dirname(os.path.abspath(db)), exist_ok=True)
    conn = sqlite3.connect(db, timeout=30)
    conn.execute("PRAGMA busy_timeout=30000")
    for attempt in range(60):  # switching to WAL can fail with "locked" even with a busy handler, so retry
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            break
        except sqlite3.OperationalError:
            if attempt == 59:
                raise
            time.sleep(0.25)
    v = conn.execute("PRAGMA user_version").fetchone()[0]
    if v < 2:  # one transaction per upgrade; scripts are idempotent, so a process that waited on the lock redoes nothing
        script = (SCHEMA.read_text() if v == 0 else "") + MIGRATIONS[1].read_text()
        try:
            conn.executescript("BEGIN IMMEDIATE;\n" + script + "\nCOMMIT;")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    if v < 3:  # version 3 is its own transaction: re-read the version under the lock, add missing columns, then the script
        conn.execute("BEGIN IMMEDIATE")
        try:
            if conn.execute("PRAGMA user_version").fetchone()[0] < 3:
                for table, col in V3_COLUMNS:  # ADD COLUMN has no IF NOT EXISTS
                    if col.split()[0] not in [r[1] for r in conn.execute("PRAGMA table_info(%s)" % table)]:
                        conn.execute("ALTER TABLE %s ADD COLUMN %s" % (table, col))
                sql = "\n".join(l for l in SCHEMA3.read_text().splitlines() if not l.lstrip().startswith("--"))
                for stmt in re.split(r";[ \t]*\n", sql):  # not executescript: it commits first
                    if stmt.strip().rstrip(";"):
                        conn.execute(stmt)
                conn.execute("PRAGMA user_version = 3")
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    if v < 4:  # version 4 adds sessions.source and backfills existing rows as 'claude'
        conn.execute("BEGIN IMMEDIATE")
        try:
            if conn.execute("PRAGMA user_version").fetchone()[0] < 4:
                for table, col in V4_COLUMNS:
                    if col.split()[0] not in [r[1] for r in conn.execute("PRAGMA table_info(%s)" % table)]:
                        conn.execute("ALTER TABLE %s ADD COLUMN %s" % (table, col))
                conn.execute("UPDATE sessions SET source = 'claude' WHERE source IS NULL")
                conn.execute("PRAGMA user_version = 4")
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    return conn


def parse_ts(s):
    try:
        t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp()


def project_of(cwd):
    return WORKTREE.sub("", cwd)


def _gemini_projects_map(root):
    """Reverse map {slug: project_path} from projects.json beside root (e.g. ~/.gemini/projects.json)."""
    for cand in (root.parent / "projects.json", root / "projects.json"):
        try:
            data = json.loads(cand.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        projs = data.get("projects") if isinstance(data, dict) else None
        if isinstance(projs, dict):
            return {slug: path for path, slug in projs.items() if isinstance(slug, str) and isinstance(path, str)}
    return {}


def _gemini_slug_hint(slug_dir, proj_map):
    try:
        raw = (slug_dir / ".project_root").read_text(encoding="utf-8").strip()
        if raw:
            return raw
    except OSError:
        pass
    return proj_map.get(slug_dir.name)


def _discover_gemini_slug(slug_dir, proj_map):
    chats = slug_dir / "chats"
    if not chats.is_dir():
        return []
    hint = _gemini_slug_hint(slug_dir, proj_map)
    return [("gemini", f, f.stem, None, hint)
            for f in sorted(chats.glob("session-*.json")) if f.is_file() and not f.name.endswith(".meta.json")]


def _discover_gemini(root):
    if not root.is_dir():
        return []
    proj_map = _gemini_projects_map(root)
    if (root / "chats").is_dir():
        return _discover_gemini_slug(root, proj_map)
    out = []
    for d in sorted(p for p in root.iterdir() if p.is_dir()):
        out.extend(_discover_gemini_slug(d, proj_map))
    return out


def _parse_uri_path(uris):
    if not isinstance(uris, list):
        return None
    for u in uris:
        if isinstance(u, str) and u:
            p = unquote(urlparse(u).path) if u.startswith("file://") else u
            if p:
                return p
    return None


def _agy_workspace_hints(root):
    hints = {}
    cs_db = root / "conversation_summaries.db"
    if cs_db.is_file():
        try:
            ro = sqlite3.connect("file:%s?mode=ro" % cs_db, uri=True, timeout=1.0)
            try:
                for sid, raw_uris in ro.execute("SELECT conversation_id, workspace_uris FROM conversation_summaries WHERE workspace_uris != ''"):
                    try:
                        p = _parse_uri_path(json.loads(raw_uris))
                        if p:
                            hints[sid] = p
                    except ValueError:
                        pass
            finally:
                ro.close()
        except sqlite3.Error:
            pass
    meta_path = root / "cache" / "conversation_metadata.json"
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return hints
    convs = meta.get("conversations") if isinstance(meta, dict) else None
    if not isinstance(convs, dict):
        return hints
    for sid, entry in convs.items():
        if not isinstance(entry, dict):
            continue
        summary = entry.get("summary")
        p = _parse_uri_path(summary.get("WorkspaceURIs") if isinstance(summary, dict) else None)
        if p and sid not in hints:
            hints[sid] = p
    return hints


def _discover_antigravity(root):
    brain = root / "brain"
    if not brain.is_dir():
        return []
    hints = _agy_workspace_hints(root)
    out = []
    for p in sorted(brain.glob("*/.system_generated/logs/transcript.jsonl")):
        if p.is_file():
            sid = p.parents[2].name
            out.append(("antigravity", p, sid, None, hints.get(sid)))
    return out


def _discover_claude(root):
    mains, subs = [], []
    if not root.is_dir():
        return []
    has_brain = (root / "brain").is_dir()
    for d in sorted(p for p in root.iterdir() if p.is_dir()):
        if has_brain and d.name == "brain":
            continue
        if (d / "chats").is_dir() and not any(d.glob("*.jsonl")):
            continue
        for m in sorted(d.glob("*.jsonl")):
            mains.append(("claude", m, m.stem, None, None))
        for sd in sorted(d.glob("*/subagents")):
            for a in sorted(sd.rglob("agent-*.jsonl")):
                subs.append(("claude", a, sd.parent.name, a.stem[len("agent-"):], None))
    return mains + subs


def discover_sources(source):
    """Discover transcript files as (kind, path, session_id, agent_id, project_hint).
    Accepts a directory path (auto-detects Claude, Gemini CLI, and Antigravity layouts),
    a dict {kind: path}, or a list/tuple of paths or (kind, path) pairs."""
    if isinstance(source, dict):
        out = []
        for kind, root in source.items():
            if not root:
                continue
            r = Path(root)
            if kind == "claude":
                out.extend(_discover_claude(r))
            elif kind == "gemini":
                out.extend(_discover_gemini(r))
            elif kind == "antigravity":
                out.extend(_discover_antigravity(r))
        return out
    if isinstance(source, (list, tuple)):
        out = []
        for item in source:
            if isinstance(item, tuple) and len(item) == 2:
                out.extend(discover_sources({item[0]: item[1]}))
            else:
                out.extend(discover_sources(item))
        return out
    root = Path(source)
    if not root.is_dir():
        return []
    return _discover_claude(root) + _discover_gemini(root) + _discover_antigravity(root)


def discover(source):
    """Main files first, then their subagent files. Everything else under source is ignored."""
    return [(p, sid, agent) for _, p, sid, agent, _ in discover_sources(source)]


class Ctx:
    def __init__(self, src, session_id, agent_id, counts):
        self.src, self.sid, self.agent, self.counts = src, session_id, agent_id, counts
        self.cwd = self.version = self.entrypoint = None  # first seen in this chunk


def num(x):
    """Token counts: missing means 0, anything non-numeric makes the whole line skipped."""
    if x is None:
        return 0
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        raise TypeError("non-numeric usage")
    return x


def txt(x):
    return x if isinstance(x, str) else None


def head_rest(seg):
    """(command name, following words) of one shell segment; name is None if it still looks like NAME=value."""
    w = seg.split()
    i = 0
    while i < len(w) and (re.match(r"\w+=", w[i]) or w[i] in ("sudo", "env")):
        i += 1
    if i == len(w):
        return None, []
    h = os.path.basename(w[i])
    return (None if "=" in h else h), w[i + 1:]


def bash_head(cmd):
    return head_rest(str(cmd or ""))[0]


def bash_cmd(cmd):
    """First real command word of a Bash command (cd-like segments skipped) plus an allowlisted subcommand.
    shortcut: splits on operators even inside quotes, so a quoted "a && b" can end a segment early; harmless, only allowlisted words are kept."""
    cmd = str(cmd or "")
    for seg in re.split(r"&&|\|\||[;|\n]", cmd):
        if seg.split()[:1] and seg.split()[0] in CD_LIKE:
            continue
        h, rest = head_rest(seg)
        if not h:
            continue
        if h == "git":
            while rest and rest[0].startswith("-"):
                rest = rest[2:] if rest[0] in ("-C", "-c") else rest[1:]
        if re.fullmatch(r"python3?", h):
            return "%s -m %s" % (h, rest[1]) if rest[:1] == ["-m"] and rest[1:2] and rest[1] in PY_MODULES else h
        return "%s %s" % (h, rest[0]) if rest and rest[0] in SUBCOMMANDS.get(h, ()) else h
    return bash_head(cmd)


def activity(conn, c, ts, kind="other"):
    conn.execute("INSERT INTO activity VALUES (?,?,?,?,?)", (c.src, c.sid, c.agent, ts, kind))


def handle(conn, c, d, fn=None):
    """One line, all or nothing: an unexpected shape rolls the line back and counts it as skipped."""
    conn.execute("SAVEPOINT line")
    try:
        (fn or handle_line)(conn, c, d)
    except (TypeError, ValueError, AttributeError, sqlite3.Error):
        conn.execute("ROLLBACK TO line")
        skip(c, d.get("type"))
    conn.execute("RELEASE line")


def skip(c, typ):
    c.counts["skipped"] += 1
    c.counts["skipped_types"]["?" if not isinstance(typ, str) else typ] += 1


def handle_line(conn, c, d):
    typ = d.get("type")
    if typ in IGNORED:
        return
    ts = parse_ts(d.get("timestamp"))
    if typ not in KNOWN or ts is None:
        skip(c, typ)
        return
    c.cwd = c.cwd or d.get("cwd")
    c.version = c.version or d.get("version")
    c.entrypoint = c.entrypoint or d.get("entrypoint")
    msg = d.get("message") if isinstance(d.get("message"), dict) else {}
    content = msg.get("content")
    blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
    side = 1 if c.agent or d.get("isSidechain") else 0

    if typ == "assistant":
        mid = msg.get("id")
        if msg.get("model") == "<synthetic>" or not mid:
            return activity(conn, c, ts)
        prev = conn.execute("SELECT src FROM messages WHERE message_id=?", (mid,)).fetchone()
        if prev and prev[0] != c.src:  # forked copy of a message already imported from another file
            return
        u = msg.get("usage") if isinstance(msg.get("usage"), dict) else {}
        cc = u.get("cache_creation") if isinstance(u.get("cache_creation"), dict) else {}
        st = u.get("server_tool_use") if isinstance(u.get("server_tool_use"), dict) else {}
        think = (u.get("output_tokens_details") or {}).get("thinking_tokens") if isinstance(u.get("output_tokens_details"), dict) else None
        think = think if isinstance(think, (int, float)) and not isinstance(think, bool) else None
        conn.execute(
            """INSERT INTO messages VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(message_id) DO UPDATE SET
                 input_tokens=MAX(input_tokens, excluded.input_tokens),
                 output_tokens=MAX(output_tokens, excluded.output_tokens),
                 cache_read_tokens=MAX(cache_read_tokens, excluded.cache_read_tokens),
                 cache_write_tokens=MAX(cache_write_tokens, excluded.cache_write_tokens),
                 cache_write_5m=MAX(cache_write_5m, excluded.cache_write_5m),
                 cache_write_1h=MAX(cache_write_1h, excluded.cache_write_1h),
                 web_search=MAX(web_search, excluded.web_search),
                 web_fetch=MAX(web_fetch, excluded.web_fetch),
                 thinking_tokens=COALESCE(MAX(thinking_tokens, excluded.thinking_tokens), thinking_tokens, excluded.thinking_tokens)""",
            (txt(mid) or str(mid), c.src, c.sid, c.agent, side, ts, txt(d.get("requestId")), txt(msg.get("model")),
             num(u.get("input_tokens")), num(u.get("output_tokens")),
             num(u.get("cache_read_input_tokens")), num(u.get("cache_creation_input_tokens")),
             num(cc.get("ephemeral_5m_input_tokens")), num(cc.get("ephemeral_1h_input_tokens")),
             num(st.get("web_search_requests")), num(st.get("web_fetch_requests")),
             txt(u.get("service_tier")), txt(u.get("speed")), txt(d.get("effort") or d.get("perTurnEffort")),
             txt(d.get("cwd")), txt(d.get("gitBranch")), txt(d.get("version")),
             txt(d.get("attributionSkill")), txt(d.get("attributionPlugin")),
             txt(d.get("attributionMcpServer")), txt(d.get("attributionAgent")), txt(d.get("attributionMcpTool")), think))
        activity(conn, c, ts)
        for b in blocks:
            if b.get("type") == "tool_use":
                tool_use(conn, c, mid, ts, b)
    elif typ == "user":
        results = [b for b in blocks if b.get("type") == "tool_result"]
        for b in results:
            conn.execute("UPDATE tool_calls SET result_ts=?, is_error=? WHERE tool_use_id=?",
                         (ts, 1 if b.get("is_error") else 0, b.get("tool_use_id")))
        text = content if isinstance(content, str) else " ".join(txt(b.get("text")) or "" for b in blocks if b.get("type") == "text")
        text = text.lstrip()
        origin = d.get("origin")
        if isinstance(origin, dict):
            human = origin.get("kind") == "human"
        else:
            human = not (d.get("isMeta") or results or d.get("isCompactSummary") or text.startswith(NOT_PROMPT))
        human = human and not side
        activity(conn, c, ts, "prompt" if human else "other")
        m = SLASH.match(text) if human and not text.startswith("<local-command") else None
        if m:
            conn.execute("INSERT INTO skill_uses VALUES (?,?,?,?,?,?)", (c.src, c.sid, c.agent, ts, m.group(1), "slash"))
    else:
        activity(conn, c, ts)
        if typ == "attachment":
            attachment(conn, c, ts, d.get("attachment"))


def _insert_message(conn, c, mid, side, ts, model, inp, out, cr, cw, think=None,
                    req_id=None, c5=0, c1=0, ws=0, wf=0, tier=None, speed=None, effort=None,
                    cwd=None, branch=None, version=None, a_sk=None, a_pl=None, a_ms=None, a_ag=None, a_mt=None):
    conn.execute(
        """INSERT INTO messages VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(message_id) DO UPDATE SET
             input_tokens=MAX(input_tokens, excluded.input_tokens),
             output_tokens=MAX(output_tokens, excluded.output_tokens),
             cache_read_tokens=MAX(cache_read_tokens, excluded.cache_read_tokens),
             cache_write_tokens=MAX(cache_write_tokens, excluded.cache_write_tokens),
             cache_write_5m=MAX(cache_write_5m, excluded.cache_write_5m),
             cache_write_1h=MAX(cache_write_1h, excluded.cache_write_1h),
             web_search=MAX(web_search, excluded.web_search),
             web_fetch=MAX(web_fetch, excluded.web_fetch),
             thinking_tokens=COALESCE(MAX(thinking_tokens, excluded.thinking_tokens), thinking_tokens, excluded.thinking_tokens)""",
        (mid, c.src, c.sid, c.agent, side, ts, req_id, model, inp, out, cr, cw, c5, c1, ws, wf,
         tier, speed, effort, cwd, branch, version, a_sk, a_pl, a_ms, a_ag, a_mt, think))


def _insert_tool_call(conn, c, tid, mid, ts, name, kind, server, tool, skill, sub, path, head, cmd,
                      res_ts=None, is_err=None):
    cur = conn.execute("INSERT OR IGNORE INTO tool_calls VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (tid, c.src, mid, c.sid, c.agent, ts, name, kind, server, tool, skill, sub, path, head, res_ts, is_err, cmd))
    if cur.rowcount and kind == "skill" and skill:
        conn.execute("INSERT INTO skill_uses VALUES (?,?,?,?,?,?)", (c.src, c.sid, c.agent, ts, skill, "tool"))


def tool_use(conn, c, mid, ts, b):
    if not txt(b.get("id")):
        return
    name = txt(b.get("name")) or ""
    inp = b.get("input") if isinstance(b.get("input"), dict) else {}
    kind, server, tool, skill, sub, path, head, cmd = "builtin", None, None, None, None, None, None, None
    if name.startswith("mcp__"):
        parts = name.split("__")
        kind, server, tool = "mcp", parts[1], "__".join(parts[2:])
    elif name == "Skill":
        kind, skill = "skill", txt(inp.get("skill"))
    elif name in ("Agent", "Task"):
        kind, sub = "agent", txt(inp.get("subagent_type"))
    if name in FILE_TOOLS:
        path = txt(inp.get("file_path") or inp.get("notebook_path"))
    if name == "Bash":
        head, cmd = bash_head(inp.get("command")), bash_cmd(inp.get("command"))
    _insert_tool_call(conn, c, b.get("id"), mid, ts, name, kind, server, tool, skill, sub, path, head, cmd)


def _split_mcp(name):
    if name.startswith("mcp__"):
        parts = name.split("__")
        return "mcp", parts[1], "__".join(parts[2:])
    if "__" in name:
        server, tool = name.split("__", 1)
        return "mcp", server, tool
    return "builtin", None, None


def handle_antigravity_line(conn, c, d):
    typ = d.get("type")
    ts = parse_ts(d.get("created_at"))
    if typ not in AGY_KNOWN or ts is None:
        skip(c, typ)
        return
    c.entrypoint = c.entrypoint or "cli"
    step_idx = d.get("step_index")
    if typ == "USER_INPUT":
        human = d.get("source") == "USER_EXPLICIT"
        activity(conn, c, ts, "prompt" if human else "other")
    elif typ == "PLANNER_RESPONSE":
        mid = "agy:%s:%s" % (c.sid, step_idx if step_idx is not None else ts)
        _insert_message(conn, c, mid, 0, ts, txt(d.get("model")),
                        num(d.get("input_tokens")), num(d.get("output_tokens")),
                        num(d.get("cache_read_tokens")), 0, think=None)
        activity(conn, c, ts, "other")
        tcalls = d.get("tool_calls") if isinstance(d.get("tool_calls"), list) else []
        for idx, tc in enumerate(tcalls):
            if not isinstance(tc, dict):
                continue
            name = txt(tc.get("name")) or ""
            tid = txt(tc.get("id")) or ("%s:%d" % (mid, idx))
            args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
            kind, server, tool = _split_mcp(name)
            skill = sub = path = head = cmd = None
            if name == "invoke_subagent":
                kind, sub = "agent", txt(args.get("TypeName") or args.get("Role"))
            if name in AGY_FILE_TOOLS:
                path = txt(args.get("Path") or args.get("file_path"))
            if name == "run_command":
                raw_cmd = args.get("CommandLine") or args.get("command")
                head, cmd = bash_head(raw_cmd), bash_cmd(raw_cmd)
            _insert_tool_call(conn, c, tid, mid, ts, name, kind, server, tool, skill, sub, path, head, cmd)
    elif typ == "CHECKPOINT":
        inp, out, cr = num(d.get("input_tokens")), num(d.get("output_tokens")), num(d.get("cache_read_tokens"))
        if inp or out or cr:
            mid = "agy:%s:%s" % (c.sid, step_idx if step_idx is not None else ts)
            _insert_message(conn, c, mid, 0, ts, txt(d.get("model")), inp, out, cr, 0, think=None)
        activity(conn, c, ts, "other")
    elif typ == "GENERIC":
        activity(conn, c, ts, "other")
        pending = conn.execute("SELECT tool_use_id FROM tool_calls WHERE src=? AND result_ts IS NULL ORDER BY rowid LIMIT 1",
                               (c.src,)).fetchone()
        if pending:
            st_val = txt(d.get("status"))
            ec = d.get("exit_code")
            err_code = isinstance(ec, int) and not isinstance(ec, bool) and ec != 0
            is_err = 1 if (st_val in ("ERROR", "INVALID") or err_code or bool(d.get("error"))) else 0
            conn.execute("UPDATE tool_calls SET result_ts=?, is_error=? WHERE tool_use_id=?", (ts, is_err, pending[0]))
    else:
        activity(conn, c, ts, "other")


def handle_gemini_message(conn, c, msg, idx=0, side=0):
    mtype = msg.get("type")
    ts = parse_ts(msg.get("timestamp"))
    if mtype not in GEMINI_KNOWN or ts is None:
        skip(c, mtype)
        return
    if mtype == "user":
        activity(conn, c, ts, "prompt" if not side else "other")
    elif mtype == "gemini":
        mid = "gem:%s:%s" % (c.sid, txt(msg.get("id")) or idx)
        u = msg.get("tokens") if isinstance(msg.get("tokens"), dict) else None
        tcalls = [tc for tc in (msg.get("toolCalls") or []) if isinstance(tc, dict)]
        if u is not None or tcalls:
            if u:
                raw_in, cached, tool_p, raw_out = num(u.get("input")), num(u.get("cached")), num(u.get("tool")), num(u.get("output"))
                th = u.get("thoughts")
                think = th if isinstance(th, (int, float)) and not isinstance(th, bool) else None
                inp = max(0, raw_in - cached) + tool_p
                out = raw_out + (think or 0)
                cr = cached
            else:
                inp = out = cr = 0
                think = None
            _insert_message(conn, c, mid, side, ts, txt(msg.get("model")), inp, out, cr, 0, think=think, cwd=c.cwd)
        activity(conn, c, ts, "other")
        for ti, tc in enumerate(tcalls):
            name = txt(tc.get("name")) or ""
            tid = txt(tc.get("id")) or ("%s:%d" % (mid, ti))
            args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
            kind, server, tool = _split_mcp(name)
            skill = sub = path = head = cmd = None
            if name == "activate_skill":
                kind, skill = "skill", txt(args.get("name") or args.get("skill"))
            elif name == "delegate_to_agent":
                kind, sub = "agent", txt(args.get("agent_name") or args.get("subagent_type") or args.get("name"))
            if name in GEMINI_FILE_TOOLS:
                path = txt(args.get("file_path") or args.get("path"))
                if not path and isinstance(args.get("paths"), list) and args["paths"]:
                    path = txt(args["paths"][0])
            if name == "run_shell_command":
                raw_cmd = args.get("command")
                head, cmd = bash_head(raw_cmd), bash_cmd(raw_cmd)
            st_val = txt(tc.get("status"))
            res_ts = parse_ts(tc.get("timestamp"))
            if res_ts is not None and res_ts != ts:
                activity(conn, c, res_ts, "other")
            elif res_ts is None and st_val in ("success", "ok", "done", "error", "cancelled", "failed"):
                res_ts = ts
            is_err = 1 if st_val in ("error", "cancelled", "failed") else 0 if st_val in ("success", "ok", "done") else None
            _insert_tool_call(conn, c, tid, mid, ts, name, kind, server, tool, skill, sub, path, head, cmd, res_ts, is_err)
    else:
        activity(conn, c, ts, "other")


def attachment(conn, c, ts, a):
    if not isinstance(a, dict):
        raise TypeError("attachment is not an object")
    def item(kind, name, content=None):
        h = hashlib.sha1(content.encode()).hexdigest() if content is not None else None
        conn.execute("INSERT OR IGNORE INTO context_items VALUES (?,?,?,?,?,?,?)",
                     (c.src, c.sid, ts, kind, name, h, len(content) if content is not None else None))
    t = a.get("type")
    if t == "skill_listing":
        for n in a.get("names") or []:
            item("skill", txt(n) or txt(n.get("name")))
    elif t == "deferred_tools_delta":
        for n in a.get("addedNames") or []:
            item("tool", txt(n))
    elif t == "instructions":
        for f in a.get("files") or []:
            item("instructions", txt(f.get("path")), txt(f.get("content")) or "")
    if t in LISTINGS:  # size only: the hash and length of the attachment, never its content
        item("listing", t, json.dumps(a, sort_keys=True))


def _finish_session(conn, c, sid, source_kind, encoded_dir):
    conn.execute("INSERT OR IGNORE INTO sessions(session_id, encoded_dir, source) VALUES (?,?,?)",
                 (sid, encoded_dir, source_kind))
    if not c.agent and c.cwd:
        conn.execute("UPDATE sessions SET first_cwd=?, project=? WHERE session_id=? AND first_cwd IS NULL",
                     (c.cwd, project_of(c.cwd), sid))
    conn.execute("UPDATE sessions SET source=COALESCE(source,:src), version=COALESCE(version,:v), entrypoint=COALESCE(entrypoint,:e),"
                 " started_at=(SELECT MIN(ts) FROM activity WHERE session_id=:s),"
                 " ended_at=(SELECT MAX(ts) FROM activity WHERE session_id=:s),"
                 " n_prompts=(SELECT COUNT(*) FROM activity WHERE session_id=:s AND kind='prompt')"
                 " WHERE session_id=:s", {"src": source_kind, "v": c.version, "e": c.entrypoint, "s": sid})


def import_file(conn, path, sid, agent, full, counts, kind="claude", project_hint=None):
    if kind == "gemini":
        return import_gemini_file(conn, path, sid, project_hint, full, counts)
    src = str(path)
    st = os.stat(path)
    row = conn.execute("SELECT offset, missing FROM files WHERE path=?", (src,)).fetchone()
    start, status = 0, "new"
    if row:
        if full or st.st_size < row[0]:
            status = "rewritten"
        # shortcut: a rewrite to the same size or larger looks like growth; upgrade by also hashing the first bytes
        elif st.st_size == row[0]:
            if row[1]:
                conn.execute("UPDATE files SET missing=0 WHERE path=?", (src,))
            if project_hint and not agent:
                conn.execute("UPDATE sessions SET first_cwd=?, project=? WHERE session_id=? AND first_cwd IS NULL",
                             (project_hint, project_of(project_hint), sid))
            return
        else:
            start, status = row[0], "grown"
    with open(path, "rb") as f:
        f.seek(start)
        data = f.read()
    end = data.rfind(b"\n") + 1  # a partial last line waits until its newline arrives
    if end == 0 and status != "rewritten":
        return
    if status == "rewritten":
        for t in TABLES:
            conn.execute("DELETE FROM %s WHERE src=?" % t, (src,))
    counts["files_" + status] += 1
    c = Ctx(src, sid, agent, counts)
    c.cwd = project_hint
    line_fn = handle_antigravity_line if kind == "antigravity" else handle_line
    for raw in data[:end].split(b"\n"):
        if not raw.strip():
            continue
        counts["lines"] += 1
        try:
            d = json.loads(raw)
        except ValueError:
            d = None
        if isinstance(d, dict):
            handle(conn, c, d, line_fn)
        else:
            skip(c, None)
    conn.execute("INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?,0,?)",
                 (src, sid, agent, st.st_size, st.st_mtime, start + end, time.time()))
    encoded_dir = path.parent.name if (kind == "claude" and not agent) else None
    _finish_session(conn, c, sid, kind, encoded_dir)


def import_gemini_file(conn, path, sid_hint, project_hint, full, counts):
    src = str(path)
    st = os.stat(path)
    row = conn.execute("SELECT offset, missing, size, mtime FROM files WHERE path=?", (src,)).fetchone()
    if row and not full and st.st_size == row[2] and st.st_mtime == row[3]:
        if row[1]:
            conn.execute("UPDATE files SET missing=0 WHERE path=?", (src,))
        return
    status = "rewritten" if row else "new"
    if status == "rewritten":
        for t in TABLES:
            conn.execute("DELETE FROM %s WHERE src=?" % t, (src,))
    counts["files_" + status] += 1
    try:
        data = json.loads(path.read_bytes())
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("messages"), list):
        c = Ctx(src, sid_hint or path.stem, None, counts)
        skip(c, None)
        conn.execute("INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?,0,?)",
                     (src, c.sid, None, st.st_size, st.st_mtime, st.st_size, time.time()))
        return
    sid = txt(data.get("sessionId")) or sid_hint or path.stem
    c = Ctx(src, sid, None, counts)
    c.entrypoint = "cli"
    raw_cwd = project_hint
    if not raw_cwd and isinstance(data.get("directories"), list) and data["directories"]:
        raw_cwd = txt(data["directories"][0])
    c.cwd = raw_cwd
    side = 1 if data.get("kind") == "subagent" else 0
    for idx, m in enumerate(data["messages"]):
        counts["lines"] += 1
        if isinstance(m, dict):
            conn.execute("SAVEPOINT line")
            try:
                handle_gemini_message(conn, c, m, idx=idx, side=side)
            except (TypeError, ValueError, AttributeError, sqlite3.Error):
                conn.execute("ROLLBACK TO line")
                skip(c, m.get("type"))
            conn.execute("RELEASE line")
        else:
            skip(c, None)
    conn.execute("INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?,0,?)",
                 (src, sid, None, st.st_size, st.st_mtime, st.st_size, time.time()))
    encoded_dir = path.parent.parent.name if path.parent.name == "chats" else path.parent.name
    _finish_session(conn, c, sid, "gemini", encoded_dir)


def load_meta(conn, path, sid, agent):
    try:
        m = json.loads(path.with_suffix(".meta.json").read_text())
        conn.execute("INSERT OR REPLACE INTO agents VALUES (?,?,?,?,?,?,?)",
                     (agent, sid, txt(m.get("toolUseId")), txt(m.get("agentType")), txt(m.get("model")),
                      txt(m.get("effort")), m.get("spawnDepth") if isinstance(m.get("spawnDepth"), int) else None))
    except (OSError, ValueError, AttributeError):
        pass


def run(conn, source, full=False):
    counts = dict.fromkeys(("files_new", "files_grown", "files_rewritten", "files_missing", "lines", "skipped"), 0)
    counts["skipped_types"] = Counter()
    seen = set()
    for kind, path, sid, agent, project_hint in discover_sources(source):
        seen.add(str(path))
        with conn:  # one transaction per file
            conn.execute("BEGIN")
            if agent and not conn.execute("SELECT 1 FROM agents WHERE agent_id=?", (agent,)).fetchone():
                load_meta(conn, path, sid, agent)
            import_file(conn, path, sid, agent, full, counts, kind=kind, project_hint=project_hint)
    with conn:
        for (p,) in conn.execute("SELECT path FROM files WHERE missing=0").fetchall():
            if p not in seen:
                conn.execute("UPDATE files SET missing=1 WHERE path=?", (p,))
                counts["files_missing"] += 1
    return counts
