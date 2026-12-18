"""Local dashboard server. Binds 127.0.0.1 only; every query runs on a read-only connection."""
import datetime
import json
import os
import re
import sqlite3
import sys
import time
import tomllib
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import queries

HERE = Path(__file__).resolve().parent
MAX_ROWS = 5000
MAX_BODY = 1_000_000
TIMEOUT_S = 30
# Only plain reads: this rejects DELETE, ATTACH, PRAGMA, and everything else that is not a SELECT.
ALLOWED = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}


def query(db, sql, params=None):
    """Runs one read-only statement; returns {columns, rows, truncated}. Raises sqlite3.Error."""
    conn = sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    try:
        conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 10_000_000)  # blobs and strings cannot balloon
        conn.execute("PRAGMA query_only=ON")
        queries.add_functions(conn)
        conn.set_authorizer(lambda action, *a: sqlite3.SQLITE_OK if action in ALLOWED else sqlite3.SQLITE_DENY)
        deadline = time.time() + TIMEOUT_S
        conn.set_progress_handler(lambda: time.time() > deadline, 100000)
        cur = conn.execute(sql, params or {})  # more than one statement raises ProgrammingError
        rows = cur.fetchmany(MAX_ROWS + 1)
        return {"columns": [d[0] for d in cur.description or []], "rows": [list(r) for r in rows[:MAX_ROWS]],
                "truncated": len(rows) > MAX_ROWS}
    finally:
        conn.close()


KINDS = ("table", "bar", "stat", "trend", "stacked", "share")
WIDTHS = ("full", "half", "third")


def bad_dashboard(d):
    """Why a dashboard entry is unusable, or None. Messages name the dashboard and panel."""
    if not isinstance(d, dict) or not isinstance(d.get("name"), str):
        return "dashboard without a text name"
    panels = d.get("panels")
    if not isinstance(panels, list) or not panels:
        return 'dashboard "%s": no panels' % d["name"]
    if "page" in d and not (isinstance(d["page"], str) and d["page"].strip()):
        return 'dashboard "%s": page must be non-empty text' % d["name"]
    if "hidden" in d and not isinstance(d["hidden"], bool):
        return 'dashboard "%s": hidden must be true or false' % d["name"]
    for i, p in enumerate(panels):
        who = 'dashboard "%s" panel "%s"' % (d["name"], p.get("title", i + 1) if isinstance(p, dict) else i + 1)
        if not isinstance(p, dict):
            return who + ": not a table"
        if not isinstance(p.get("title"), str):
            return who + ": missing title"
        if not isinstance(p.get("sql"), str):
            return who + ": missing sql"
        if p.get("kind", "table") not in KINDS:
            return who + ": kind must be one of " + ", ".join(KINDS)
        if p.get("width", "full") not in WIDTHS:
            return who + ": width must be one of " + ", ".join(WIDTHS)
        if "help" in p and not isinstance(p["help"], str):
            return who + ": help must be text"
        for k in ("hidden", "delta"):
            if k in p and not isinstance(p[k], bool):
                return who + ": %s must be true or false" % k
        if "big" in p and not (isinstance(p["big"], int) and not isinstance(p["big"], bool) and p["big"] >= 1):
            return who + ": big must be a whole number of at least 1"
        for k in ("section", "link"):
            if k in p and not (isinstance(p[k], str) and p[k].strip()):
                return who + ": %s must be text" % k
        if "pct" in p and not (isinstance(p["pct"], list) and all(isinstance(c, str) for c in p["pct"])):
            return who + ": pct must be a list of column names"
    return None


def bad_var(name, v):
    if not isinstance(v, dict):
        return 'var "%s": not a table' % name
    if not (isinstance(v.get("options_sql"), str) or isinstance(v.get("options"), list)):
        return 'var "%s": needs options or options_sql' % name
    return None


def load_config():
    """Shipped dashboards.toml, then the user file: same var or dashboard name replaces, new names append.
    A bad user entry is skipped and listed in cfg["errors"]; the rest keeps working."""
    with open(HERE / "dashboards.toml", "rb") as f:
        cfg = tomllib.load(f)
    cfg["errors"] = []
    user = os.environ.get("TRACKER_DASHBOARDS") or os.path.expanduser("~/.claude/tracker/dashboards.toml")
    if os.path.exists(user):
        try:
            with open(user, "rb") as f:
                extra = tomllib.load(f)
        except (tomllib.TOMLDecodeError, OSError) as e:
            cfg["errors"].append("user dashboards file: %s" % e)
            return cfg
        for n, v in (extra.get("vars") or {}).items():
            err = bad_var(n, v)
            cfg["errors"].append(err) if err else cfg["vars"].__setitem__(n, v)
        by_name = {d["name"]: d for d in cfg["dashboards"]}
        for d in extra.get("dashboards") or []:
            err = bad_dashboard(d)
            cfg["errors"].append(err) if err else by_name.__setitem__(d["name"], d)
        cfg["dashboards"] = list(by_name.values())
    return cfg


def expand(sql):
    return sql.replace("{filter}", queries.FILTER).replace("{sessions}", queries.SESSIONS).replace("{steps}", queries.STEPS)


def one_value(name, val):
    """since is 'all' or whole days (a trailing 'd' is dropped); idle is whole seconds; start and end are 'all' or a
    YYYY-MM-DD date; session and setup are 'all' or an id; other variables: digits are ints."""
    if name in ("start", "end") and val != "all":
        try:
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", val):
                raise ValueError
            datetime.date.fromisoformat(val)
        except ValueError:
            raise ValueError('%s must be a real date as YYYY-MM-DD (or "all"), got "%s"' % (name, val[:40])) from None
    if name in ("session", "setup") and val != "all":
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", val):
            raise ValueError('%s must be an id of letters, digits, and - _ . :, got "%s"' % (name, val[:40]))
        return val  # ids stay text, so an all-digit or zero-padded id still matches what is stored
    if name == "since":
        val = val[:-1] if val.endswith("d") else val
    if name in ("since", "idle"):
        if not (re.fullmatch(r"[0-9]{1,9}", val) or (name == "since" and val == "all")):
            raise ValueError('%s must be %s, got "%s"' % (name, 'a whole number of days such as 7 (or "all")' if name == "since"
                                                          else "a whole number of seconds such as 300", val[:40]))
    return None if val == "all" else int(val) if re.fullmatch(r"[0-9]{1,18}", val) else val


def bind(cfg, given):
    """Named parameters for every variable: given value or default. Raises ValueError for a malformed since or idle."""
    return {name: one_value(name, str(given.get(name, [v.get("default", "all")])[0])) for name, v in cfg["vars"].items()}


def panel_vars(cfg, d):
    sql = " ".join(expand(p["sql"]) for p in d["panels"])
    return [n for n in cfg["vars"] if re.search(r":%s\b" % n, sql)]


def short(db):
    conn = sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        return queries.short_names(conn)
    finally:
        conn.close()


def describe(db, cfg):
    names = short(db)
    vars_, errors = {}, list(cfg["errors"])
    for n, v in cfg["vars"].items():
        try:  # options_sql returns a value, or a value and a label
            rows = [["all"]] + [r for r in query(db, v["options_sql"])["rows"] if r[0] is not None] if "options_sql" in v else [[o] for o in v["options"]]
        except sqlite3.Error as e:
            errors.append('var "%s": %s' % (n, e))
            rows = [["all"]]
        vars_[n] = {"label": str(v.get("label", n)), "default": str(v.get("default", "all")),
                    "options": [{"value": str(r[0]), "label": str(r[1]) if len(r) > 1 and r[1] is not None else names.get(r[0], str(r[0]))} for r in rows]}
    canon = {}  # page names that differ only by case or outer spaces are one page, spelled like the first one
    page = lambda d: canon.setdefault(str(d.get("page", d["name"])).strip().lower(), str(d.get("page", d["name"])).strip())
    return {"errors": errors, "vars": vars_, "dashboards": [
        {"name": d["name"], "page": page(d), "hidden": d.get("hidden", False), "vars": panel_vars(cfg, d),
         "panels": [{"title": p["title"], "kind": p.get("kind", "table"), "width": p.get("width", "full"),
                     "hidden": p.get("hidden", False), "help": p.get("help", ""), "big": p.get("big"),
                     "delta": p.get("delta", False), "pct": p.get("pct"), "section": p.get("section", ""), "link": p.get("link", ""),
                     "limited": bool(re.search(r"\bLIMIT\b", p["sql"], re.I))} for p in d["panels"]]}
        for d in cfg["dashboards"]]}


def schema_text():
    """SCHEMA.md as shipped, for the SQL page's schema guide and example buttons."""
    return (HERE / "SCHEMA.md").read_text(encoding="utf-8")


def panel_columns(db, cfg):
    """Every column a visible panel returns, with the panels that show it: {column: [[page, panel title], ...]}.
    Each panel is planned with LIMIT 0, so nothing is computed. A panel that fails is listed under "errors"."""
    cols, errors = {}, []
    for d in cfg["dashboards"]:
        if d.get("hidden") and d["name"] != "Session detail":
            continue
        page = "Sessions (detail)" if d["name"] == "Session detail" else str(d.get("page", d["name"])).strip()
        for p in d["panels"]:
            if p.get("hidden"):
                continue
            try:
                res = query(db, "SELECT * FROM (" + expand(p["sql"]) + "\n) LIMIT 0", bind(cfg, {}))  # the newline keeps a trailing -- comment from eating the bracket
            except (sqlite3.Error, ValueError) as e:
                errors.append('dashboard "%s" panel "%s": %s' % (d["name"], p["title"], e))
                continue
            for c in res["columns"]:
                cols.setdefault(c, [])
                if [page, p["title"]] not in cols[c]:
                    cols[c].append([page, p["title"]])
    return {"columns": cols, "errors": errors}


def find_panel(cfg, dname, title):
    """The (dashboard, panel) pair, or ValueError naming what is unknown and what exists."""
    d = next((d for d in cfg["dashboards"] if d["name"] == dname), None)
    if d is None:
        raise ValueError('unknown dashboard "%s"; known: %s' % (dname, ", ".join(x["name"] for x in cfg["dashboards"])))
    p = next((p for p in d["panels"] if p["title"] == title), None)
    if p is None:
        raise ValueError('unknown panel "%s" in dashboard "%s"; known: %s' % (title, dname, ", ".join(x["title"] for x in d["panels"])))
    return d, p


def run_panel(db, cfg, qs):
    """qs maps 'd' (dashboard), 'p' (panel title), and variable names to one-item lists (parse_qs shape)."""
    d, p = find_panel(cfg, qs["d"][0], qs["p"][0])
    res = query(db, expand(p["sql"]), bind(cfg, qs))
    if "project" in res["columns"]:
        i = res["columns"].index("project")
        names = short(db)
        for r in res["rows"]:
            r[i] = names.get(r[i], r[i])
    return dict(res, kind=p.get("kind", "table"))


def run_sql(db, cfg, sql, given):
    """Free SQL with {filter}/{sessions} placeholders and every variable bound (given maps name to a one-item list)."""
    return query(db, expand(sql), bind(cfg, given))


def _fold_top(totals, limit):
    ordered = [k for k, _ in sorted(totals.items(), key=lambda kv: (-kv[1], kv[0]))]
    kept = ordered[:limit]
    return kept + (["Other"] if len(ordered) > limit else []), set(kept)


def run_explore3d(db, cfg, qs):
    """Return 3D grid data (x_labels, y_labels, cells, total_tokens) for any two EXPLORE_DIMS."""
    x_dim = qs.get("x", ["work_group"])[0]
    y_dim = qs.get("y", ["model"])[0]
    if x_dim not in queries.EXPLORE_DIMS or y_dim not in queries.EXPLORE_DIMS:
        raise ValueError("x and y must be one of: %s" % ", ".join(queries.EXPLORE_DIMS))
    lim_s = qs.get("limit", ["10"])[0]
    if not re.fullmatch(r"[0-9]{1,2}", lim_s) or not (1 <= int(lim_s) <= 50):
        raise ValueError("limit must be an integer between 1 and 50")
    limit = int(lim_s)
    res = query(db, queries.explore3d_sql(x_dim, y_dim), bind(cfg, qs))
    res["rows"] = [["(none)" if v is None else v for v in r[:2]] + list(r[2:]) for r in res["rows"]]  # a NULL label must not break the sort
    xtot, ytot = {}, {}
    for x, y, tok, _, _ in res["rows"]:
        xtot[x] = xtot.get(x, 0.0) + (tok or 0.0)
        ytot[y] = ytot.get(y, 0.0) + (tok or 0.0)
    x_labels, x_keep = _fold_top(xtot, limit)
    y_labels, y_keep = _fold_top(ytot, limit)
    xi_map = {k: i for i, k in enumerate(x_labels)}
    yi_map = {k: i for i, k in enumerate(y_labels)}
    grid = {}
    total_tok = 0.0
    total_sec = 0.0
    for x, y, tok, stp, sec in res["rows"]:
        tok = tok or 0.0
        stp = stp or 0.0
        sec = sec or 0.0
        total_tok += tok
        total_sec += sec
        key = (xi_map[x if x in x_keep else "Other"], yi_map[y if y in y_keep else "Other"])
        prev = grid.get(key)
        grid[key] = (prev[0] + tok, prev[1] + stp, prev[2] + sec) if prev else (tok, stp, sec)
    cells = [[xi, yi, round(t), round(s, 2), round(a, 1)] for (xi, yi), (t, s, a) in sorted(grid.items()) if t > 0 or a > 0]
    return {
        "x_dim": x_dim, "y_dim": y_dim, "dims": queries.EXPLORE_DIMS, "limit": limit,
        "x_labels": x_labels, "y_labels": y_labels, "cells": cells,
        "total_tokens": round(total_tok), "total_agent_s": round(total_sec, 1),
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Security-Policy", "default-src 'self' 'unsafe-inline'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def handle_any(self, post):
        # Reject other Host or Origin values so a web page cannot reach the server (DNS rebinding, cross-site).
        port = self.server.server_address[1]
        origin = self.headers.get("Origin")
        if self.headers.get("Host", "").rsplit(":", 1)[0] not in ("127.0.0.1", "localhost") or (
                origin is not None and origin not in ("http://127.0.0.1:%d" % port, "http://localhost:%d" % port)):
            return self.send(403, {"error": "forbidden host or origin"})
        url, db = urlparse(self.path), self.server.db
        try:
            if not post and url.path == "/":
                return self.send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
            if not post and url.path == "/api/dashboards":
                return self.send(200, describe(db, load_config()))
            if not post and url.path == "/api/panel":
                return self.send(200, run_panel(db, load_config(), parse_qs(url.query)))
            if not post and url.path == "/api/columns":
                return self.send(200, panel_columns(db, load_config()))
            if not post and url.path == "/api/schema":
                return self.send(200, {"text": schema_text()})
            if not post and url.path == "/api/explore3d":
                return self.send(200, run_explore3d(db, load_config(), parse_qs(url.query)))
            if post and url.path == "/api/sql":
                if self.headers.get("Content-Type") != "application/json":
                    return self.send(415, {"error": "Content-Type must be application/json"})
                n = int(self.headers.get("Content-Length") or 0)
                if not 0 <= n <= MAX_BODY:
                    return self.send(413, {"error": "request body too large"})
                return self.send(200, query(db, json.loads(self.rfile.read(n))["sql"]))
            self.send(404, {"error": "not found"})
        except (sqlite3.Error, ValueError, KeyError, StopIteration, TypeError, OverflowError, OSError, AttributeError) as e:
            self.send(400, {"error": str(e) or type(e).__name__})

    do_GET = lambda self: self.handle_any(False)
    do_POST = lambda self: self.handle_any(True)


def make_server(db, port=0):
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.db = db
    return srv


def run(db, port=8799, open_browser=True):
    try:
        srv = make_server(db, port)
    except OSError:
        sys.exit("port %d is unavailable, try --port %d" % (port, port + 1))
    url = "http://127.0.0.1:%d/" % srv.server_address[1]
    print("dashboard at " + url + " (Ctrl+C to stop)")
    if open_browser:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
