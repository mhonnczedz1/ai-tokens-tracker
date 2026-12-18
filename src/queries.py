"""Time math and report queries. Time is computed from stored activity timestamps at query time."""
import os
from collections import Counter

FILTER = """WITH f AS (SELECT * FROM sessions WHERE project IS NOT NULL
  AND (:since IS NULL OR started_at >= strftime('%s', 'now') - :since * 86400)
  AND (:start IS NULL OR started_at >= CAST(strftime('%s', :start, 'utc') AS INTEGER))
  AND (:end IS NULL OR started_at < COALESCE(CAST(strftime('%s', :end, '+1 day', 'utc') AS INTEGER), 9223372036854775807))
  AND (:project IS NULL OR project = :project OR project LIKE '%/' || :project)
  AND (:source IS NULL OR COALESCE(source, 'claude') = :source))"""

# One row per session: wall, active, and agent seconds plus token, tool, and skill totals.
SESSIONS = FILTER + """,
g AS (SELECT session_id, kind, ts - LAG(ts) OVER w AS gap, SUM(kind = 'prompt') OVER w AS np
  FROM activity WHERE session_id IN (SELECT session_id FROM f)
  WINDOW w AS (PARTITION BY session_id ORDER BY ts, rowid ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)),
t AS (SELECT session_id,
  (SELECT MAX(ts) - MIN(ts) FROM activity a WHERE a.session_id = g.session_id) AS wall_s,
  SUM(CASE WHEN gap <= :idle THEN gap ELSE 0 END) AS active_s,
  SUM(CASE WHEN gap <= :idle AND kind != 'prompt' AND np > 0 THEN gap ELSE 0 END) AS agent_s
  FROM g GROUP BY session_id),
tok AS (SELECT session_id, SUM(input_tokens) i, SUM(output_tokens) o, SUM(cache_read_tokens) cr,
  SUM(cache_write_tokens) cw FROM messages GROUP BY session_id),
tc AS (SELECT session_id, COUNT(*) n, SUM(kind = 'mcp') mcp FROM tool_calls GROUP BY session_id),
su AS (SELECT session_id, COUNT(*) n FROM skill_uses_shown GROUP BY session_id),
s AS (SELECT f.session_id, COALESCE(f.source, 'claude') AS source, f.project, f.started_at, f.n_prompts AS prompts,
  COALESCE(wall_s, 0) AS wall_s, COALESCE(active_s, 0) AS active_s, COALESCE(agent_s, 0) AS agent_s,
  COALESCE(i, 0) AS i, COALESCE(o, 0) AS o, COALESCE(cr, 0) AS cr, COALESCE(cw, 0) AS cw,
  COALESCE(tc.n, 0) AS calls, COALESCE(mcp, 0) AS mcp, COALESCE(su.n, 0) AS skills
  FROM f LEFT JOIN t USING (session_id) LEFT JOIN tok USING (session_id)
  LEFT JOIN tc USING (session_id) LEFT JOIN su USING (session_id))"""

# One row per counted agent-time gap, attributed to the step active at the end of the gap.
STEPS = FILTER + """,
fm AS MATERIALIZED (SELECT session_id FROM f WHERE (:model IS NULL OR EXISTS (SELECT 1 FROM messages x WHERE x.session_id = f.session_id AND x.model = :model))),
sg AS (SELECT session_id, ts, kind, ts - LAG(ts) OVER w AS gap, MAX(CASE WHEN kind = 'prompt' THEN ts END) OVER w AS turn_start
  FROM activity WHERE session_id IN (SELECT session_id FROM fm)
  WINDOW w AS (PARTITION BY session_id ORDER BY ts, rowid ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)),
so AS MATERIALIZED (SELECT session_id, gap, (SELECT sw.message_id FROM step_work sw WHERE sw.session_id = sg.session_id AND sw.turn_start = sg.turn_start
    AND sw.ts <= sg.ts ORDER BY sw.ts DESC, sw.message_id DESC LIMIT 1) AS owner
  FROM sg WHERE turn_start IS NOT NULL AND kind != 'prompt' AND gap <= :idle),
st AS (SELECT so.session_id, COALESCE(w.activity, '1.1') AS activity, COALESCE(w.basis, 'proxy') AS basis, so.gap AS agent_s
  FROM so LEFT JOIN step_work w ON w.message_id = so.owner)"""

TOTALS = "SUM(prompts), SUM(active_s), SUM(agent_s), SUM(i), SUM(o), SUM(cr), SUM(cw), SUM(calls), SUM(mcp), SUM(skills)"
HEAD = ["sessions", "prompts", "active", "agent", "input", "output", "cache read", "cache write",
        "tool calls", "MCP calls", "skill uses"]
TOK = ["input", "output", "cache read", "cache write"]

SECTIONS = [
    ("By project", ["project"] + HEAD,
     SESSIONS + " SELECT project, COUNT(*), " + TOTALS + " FROM s GROUP BY project ORDER BY SUM(o) DESC"),
    ("Latest sessions", ["session", "project"] + HEAD[1:],
     SESSIONS + " SELECT substr(session_id, 1, 8), project, prompts, active_s, agent_s, i, o, cr, cw, calls, mcp, skills"
     " FROM s ORDER BY started_at DESC LIMIT 20"),
    ("By model", ["model", "messages", "sessions"] + TOK + ["tool calls", "MCP calls"],
     FILTER + """, tcm AS (SELECT message_id, COUNT(*) n, SUM(kind = 'mcp') mcp FROM tool_calls GROUP BY message_id)
     SELECT m.model, COUNT(*), COUNT(DISTINCT m.session_id), SUM(input_tokens), SUM(output_tokens),
       SUM(cache_read_tokens), SUM(cache_write_tokens), SUM(COALESCE(n, 0)), SUM(COALESCE(mcp, 0))
     FROM messages m JOIN f USING (session_id) LEFT JOIN tcm USING (message_id)
     GROUP BY m.model ORDER BY SUM(output_tokens) DESC"""),
    ("By tool", ["tool", "calls", "errors"],
     FILTER + """ SELECT name, COUNT(*), SUM(COALESCE(is_error, 0)) FROM tool_calls JOIN f USING (session_id)
     GROUP BY name ORDER BY COUNT(*) DESC LIMIT 30"""),
    ("MCP calls", ["server", "tool", "calls", "errors"],
     FILTER + """ SELECT mcp_server, mcp_tool, COUNT(*), SUM(COALESCE(is_error, 0)) FROM tool_calls
     JOIN f USING (session_id) WHERE kind = 'mcp' GROUP BY mcp_server, mcp_tool ORDER BY COUNT(*) DESC"""),
    ("Skills", ["skill", "via tool", "via slash"],
     FILTER + """ SELECT skill, SUM(via = 'tool'), SUM(via = 'slash') FROM skill_uses_shown JOIN f USING (session_id)
     GROUP BY skill ORDER BY COUNT(*) DESC"""),
    ("Subagents", ["type", "runs"] + TOK,
     FILTER + """, a AS (SELECT agent_id, COALESCE(agent_type, '?') AS agent_type FROM agents WHERE session_id IN (SELECT session_id FROM f)),
     tk AS (SELECT agent_id, SUM(input_tokens) i, SUM(output_tokens) o, SUM(cache_read_tokens) cr,
       SUM(cache_write_tokens) cw FROM messages WHERE agent_id IS NOT NULL GROUP BY agent_id)
     SELECT agent_type, COUNT(*), SUM(COALESCE(i, 0)), SUM(COALESCE(o, 0)), SUM(COALESCE(cr, 0)), SUM(COALESCE(cw, 0))
     FROM a LEFT JOIN tk USING (agent_id) GROUP BY agent_type ORDER BY COUNT(*) DESC"""),
    ("By source", ["source"] + HEAD,
     SESSIONS + " SELECT CASE source WHEN 'claude' THEN 'Claude Code' WHEN 'gemini' THEN 'Gemini CLI' WHEN 'antigravity' THEN 'Antigravity' ELSE source END,"
     " COUNT(*), " + TOTALS + " FROM s GROUP BY source ORDER BY SUM(o) DESC"),
]


class Median:
    """SQL aggregate median(x): NULLs are ignored; an even count averages the two middle values."""
    def __init__(self):
        self.v = []

    def step(self, x):
        if x is not None:
            self.v.append(x)

    def finalize(self):
        v = sorted(self.v)
        return (v[(len(v) - 1) // 2] + v[len(v) // 2]) / 2 if v else None


def add_functions(conn):
    conn.create_aggregate("median", 1, Median)


def params(since="all", project=None, idle=300, source=None):
    days = None if since == "all" else int(since.rstrip("d"))
    return {"since": days, "start": None, "end": None, "project": project, "idle": idle, "source": source}


def session_times(conn, idle=300):
    """{session_id: (wall_s, active_s, agent_s)} for every session that has a project."""
    rows = conn.execute(SESSIONS + " SELECT session_id, wall_s, active_s, agent_s FROM s", params(idle=idle))
    return {r[0]: r[1:] for r in rows}


def short_names(conn):
    """{project path: display name}: last path component, last two when two projects share it."""
    paths = [r[0] for r in conn.execute("SELECT DISTINCT project FROM sessions WHERE project IS NOT NULL")]
    count = Counter(os.path.basename(p) for p in paths)
    return {p: "/".join(p.split("/")[-2 if count[os.path.basename(p)] > 1 else -1:]) for p in paths}


def report(conn, since="all", project=None, idle=300, source=None):
    """[(title, headers, rows)]. Project display names come from short_names."""
    out, names = [], short_names(conn)
    for title, heads, sql in SECTIONS:
        rows = [list(r) for r in conn.execute(sql, params(since, project, idle, source))]
        for r in rows:
            for i, h in enumerate(heads):
                if h == "project":
                    r[i] = names.get(r[i], r[i])
        out.append((title, heads, rows))
    return out


EXPLORE_DIMS = {
    "model": "Models",
    "source": "Sources",
    "tool": "Tools / MCP",
    "skill": "Skills",
    "subagent": "Subagents",
    "work_group": "Work Group",
    "work_activity": "Work Activity",
}


def _dim_cte(tag, dim):
    """Return CTE fragments assigning (message_id, val, w) for one axis, splitting multi-call steps evenly."""
    if dim == "model":
        return [f"d_{tag} AS (SELECT message_id, COALESCE(model, '(none)') AS val, 1.0 AS w FROM base_m)"]
    if dim == "source":
        return [f"d_{tag} AS (SELECT message_id, CASE source WHEN 'claude' THEN 'Claude Code' WHEN 'gemini' THEN 'Gemini CLI' "
                "WHEN 'antigravity' THEN 'Antigravity' ELSE source END AS val, 1.0 AS w FROM base_m)"]
    if dim == "subagent":
        return [f"d_{tag} AS (SELECT m.message_id, COALESCE(a.agent_type, '(main)') AS val, 1.0 AS w "
                "FROM base_m m LEFT JOIN agents a ON a.agent_id = m.agent_id)"]
    if dim == "work_group":
        return [f"d_{tag} AS (SELECT m.message_id, COALESCE(wa.grp_name, 'Unclassified') AS val, 1.0 AS w "
                "FROM base_m m LEFT JOIN step_work sw ON sw.message_id = m.message_id LEFT JOIN work_activities wa ON wa.id = sw.activity)"]
    if dim == "work_activity":
        return [f"d_{tag} AS (SELECT m.message_id, COALESCE(wa.id || ' ' || wa.name, 'unclassified Unclassified') AS val, 1.0 AS w "
                "FROM base_m m LEFT JOIN step_work sw ON sw.message_id = m.message_id LEFT JOIN work_activities wa ON wa.id = sw.activity)"]
    if dim == "tool":
        return [
            f"r_{tag} AS (SELECT m.message_id, CASE WHEN tc.tool_use_id IS NULL THEN '(no tool)' "
            "WHEN tc.kind = 'mcp' THEN COALESCE(tc.mcp_server, '') || '/' || COALESCE(tc.mcp_tool, '') "
            "ELSE tc.name END AS val FROM base_m m LEFT JOIN tool_calls tc ON tc.message_id = m.message_id)",
            f"c_{tag} AS (SELECT message_id, COUNT(*) AS n FROM r_{tag} GROUP BY message_id)",
            f"d_{tag} AS (SELECT r.message_id, r.val, 1.0 / c.n AS w FROM r_{tag} r JOIN c_{tag} c USING (message_id))",
        ]
    if dim == "skill":
        return [
            f"r_{tag} AS (SELECT m.message_id, CASE WHEN tc.tool_use_id IS NULL THEN '(no skill)' "
            "ELSE COALESCE(tc.skill, '(unknown)') END AS val "
            "FROM base_m m LEFT JOIN tool_calls tc ON tc.message_id = m.message_id AND tc.kind = 'skill')",
            f"c_{tag} AS (SELECT message_id, COUNT(*) AS n FROM r_{tag} GROUP BY message_id)",
            f"d_{tag} AS (SELECT r.message_id, r.val, 1.0 / c.n AS w FROM r_{tag} r JOIN c_{tag} c USING (message_id))",
        ]
    raise ValueError("unknown dimension: %s" % dim)


def explore3d_sql(x_dim, y_dim):
    """Read-only SQL returning (x, y, tokens, steps, agent_s) for any two EXPLORE_DIMS without double-counting."""
    ctes = [
        "fm AS MATERIALIZED (SELECT session_id, COALESCE(source, 'claude') AS source FROM f WHERE (:model IS NULL OR EXISTS (SELECT 1 FROM messages x WHERE x.session_id = f.session_id AND x.model = :model)))",
        "base_m AS MATERIALIZED (SELECT m.message_id, m.input_tokens + m.output_tokens + m.cache_read_tokens + m.cache_write_tokens AS tok, "
        "m.model, m.agent_id, fm.source FROM messages m JOIN fm USING (session_id))",
        "sg AS (SELECT session_id, ts, kind, ts - LAG(ts) OVER w AS gap, MAX(CASE WHEN kind = 'prompt' THEN ts END) OVER w AS turn_start "
        "FROM activity WHERE session_id IN (SELECT session_id FROM fm) "
        "WINDOW w AS (PARTITION BY session_id ORDER BY ts, rowid ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW))",
        "so AS MATERIALIZED (SELECT (SELECT sw.message_id FROM step_work sw WHERE sw.session_id = sg.session_id AND sw.turn_start = sg.turn_start "
        "AND sw.ts <= sg.ts ORDER BY sw.ts DESC, sw.message_id DESC LIMIT 1) AS message_id, gap "
        "FROM sg WHERE turn_start IS NOT NULL AND kind != 'prompt' AND gap <= :idle)",
        "mt AS (SELECT message_id, SUM(gap) AS agent_s FROM so WHERE message_id IS NOT NULL GROUP BY message_id)",
    ] + _dim_cte("x", x_dim) + _dim_cte("y", y_dim)
    return (
        FILTER + ",\n" + ",\n".join(ctes) + "\n"
        "SELECT d_x.val AS x, d_y.val AS y, SUM(base_m.tok * d_x.w * d_y.w) AS tokens, "
        "SUM(d_x.w * d_y.w) AS steps, SUM(COALESCE(mt.agent_s, 0) * d_x.w * d_y.w) AS agent_s "
        "FROM base_m LEFT JOIN mt USING (message_id) JOIN d_x USING (message_id) JOIN d_y USING (message_id) "
        "GROUP BY d_x.val, d_y.val ORDER BY tokens DESC"
    )
