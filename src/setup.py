"""Setup snapshot per session, derived from context_items and messages. Re-derivable at any time."""
import hashlib
from collections import Counter


def h(parts):
    return hashlib.sha1("\n".join(parts).encode()).hexdigest()[:10]


def mode(values):
    """Most common non-null value; ties go to the smaller one."""
    c = Counter(v for v in values if v)
    return min(c, key=lambda v: (-c[v], v)) if c else None


WM = "(SELECT MAX(imported_at) FROM files WHERE session_id = %s)"


def stale(conn):
    """Sessions with no setup row, or whose files were imported again since the row was derived."""
    return [r[0] for r in conn.execute(
        "SELECT s.session_id FROM sessions s LEFT JOIN session_setup ss USING (session_id) WHERE ss.session_id IS NULL"
        " OR ss.wm IS NOT " + WM % "s.session_id")]


def derive(conn, sessions=None):
    """Rewrite session_setup for the given session ids, or for all sessions. A session with several listings
    (resumed or compacted) has the union of all items, because context_items keeps each distinct item once.
    The model and effort are the most common ones on main-conversation messages."""
    ids = list(sessions) if sessions is not None else [r[0] for r in conn.execute("SELECT session_id FROM sessions")]
    with conn:
        for sid in ids:
            items = {k: sorted(i for kk, i in conn.execute(
                "SELECT kind, item FROM setup_items WHERE session_id=?", (sid,)) if kk == k) for k in ("skill", "mcp", "instructions")}
            msgs = conn.execute("SELECT model, effort FROM messages WHERE session_id=? AND is_sidechain=0", (sid,)).fetchall()
            model, effort = mode(m[0] for m in msgs), mode(m[1] for m in msgs)
            version = (conn.execute("SELECT version FROM sessions WHERE session_id=?", (sid,)).fetchone() or [None])[0]
            hs = [h(items[k]) for k in ("skill", "mcp", "instructions")]
            setup_id = h(hs + [model or "", effort or "", version or ""])
            conn.execute("INSERT OR REPLACE INTO session_setup VALUES (?,?,?,?,?,?,?,?,?,?,?,%s)" % (WM % "?"),
                         (sid, setup_id, *hs, model, effort, version,
                          len(items["skill"]), len(items["mcp"]), len(items["instructions"]), sid))
