"""`tracker query`: the dashboard's read-only query path (serve.query) with JSON output for agents."""
import json
import math
import re
import sqlite3
import sys

import serve


def plain(v):
    """A value JSON can carry: bytes become hex, nan and inf become null, anything else odd becomes text."""
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if isinstance(v, (int, float, str)) or v is None:
        return v
    return v.hex() if isinstance(v, (bytes, bytearray)) else str(v)


def rows(res):
    return [{c: plain(v) for c, v in zip(res["columns"], r)} for r in res["rows"]]


def panel_ids(cfg):
    return [d["name"] + "/" + p["title"] for d in cfg["dashboards"] for p in d["panels"]]


def listing(cfg):
    out = []
    for d in cfg["dashboards"]:
        for p in d["panels"]:
            sql = serve.expand(p["sql"])
            out.append({"panel": d["name"] + "/" + p["title"], "kind": p.get("kind", "table"),
                        "vars": [n for n in cfg["vars"] if re.search(r":%s\b" % n, sql)]})
    return out


def prepare(cfg, sql=None, panel=None, var=(), list_panels=False):
    """Checks everything that needs no data: the mode, --var syntax and names, the panel id, since and idle.
    Returns (given, dashboard, panel title). Raises ValueError. Runs before any import."""
    if (sql is not None) + (panel is not None) + bool(list_panels) != 1:
        raise ValueError("give exactly one of --sql, --panel, --list")
    if sql is not None and not sql.strip():
        raise ValueError("--sql is empty")
    given = {}
    for v in var:  # a repeated name: the last one wins
        name, eq, val = v.partition("=")
        if not eq or name not in cfg["vars"]:
            raise ValueError('bad --var "%s"; use name=value with name one of: %s' % (v[:40], ", ".join(cfg["vars"])))
        given[name] = [val]
    serve.bind(cfg, given)
    d = title = None
    if panel is not None:
        # Longest dashboard name first, so a dashboard whose name contains a slash resolves.
        for name in sorted((x["name"] for x in cfg["dashboards"]), key=len, reverse=True):
            if panel.startswith(name + "/") and panel[len(name) + 1:] in [p["title"] for x in cfg["dashboards"]
                                                                          if x["name"] == name for p in x["panels"]]:
                d, title = name, panel[len(name) + 1:]
                break
        if d is None:
            raise ValueError('unknown panel "%s"; valid ids: %s' % (panel[:60], "; ".join(panel_ids(cfg))))
    return given, d, title


def run(db, cfg, sql=None, panel=None, var=(), list_panels=False):
    """Returns the JSON-ready value; raises ValueError or sqlite3.Error with a readable message."""
    given, d, title = prepare(cfg, sql, panel, var, list_panels)
    if list_panels:
        return listing(cfg)
    res = serve.run_panel(db, cfg, dict(given, d=[d], p=[title])) if panel is not None else serve.run_sql(db, cfg, sql, given)
    if res["truncated"]:
        print("warning: output cut at %d rows" % serve.MAX_ROWS, file=sys.stderr)
    return rows(res)


def emit(value):
    print(json.dumps(value, allow_nan=False, default=str))


def main(db, cfg=None, **kw):
    """Prints JSON on stdout; returns the exit code."""
    try:
        emit(run(db, cfg or serve.load_config(), **kw))
        return 0
    except (sqlite3.Error, ValueError, TypeError, OverflowError, OSError, RecursionError) as e:
        emit({"error": str(e) or type(e).__name__})
        return 1
