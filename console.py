"""Platform console (/internal/console): for the engineers who run the platform, not for colleges.

Engineer and owner staff accounts only (password + two-factor, see accounts.py); every change is audited under the
person who made it. Shows health, every API with live traffic numbers, the model connection and its settings
(changeable at runtime and kept in the `settings` table), a model playground, request and audit logs, and the night jobs."""
import json
import os
import platform
import re
import shutil
import sys
import threading
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Path as PathParam, Query, Request
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field, StringConstraints, field_validator

import auth
import db
import jobs
import llm
import tools

STARTED = time.time()
TUNABLE = ("base_url", "model", "api_key", "temperature", "max_tokens", "turn_timeout")

router = APIRouter(prefix="/api/console")
Console = Annotated[dict, Depends(auth.engineer)]


# ---- traffic metrics: fed by app.py's middleware ---------------------------------------------------------------
_mlock = threading.Lock()
_routes: dict[str, dict] = defaultdict(lambda: {"count": 0, "e4": 0, "e5": 0, "ms": deque(maxlen=500), "last": 0.0})
_recent: deque = deque(maxlen=300)  # ponytail: per process and lost on restart; ship to a metrics store when scaling out


def record(method: str, template: str, path: str, status: int, ms: float):
    now = time.time()
    with _mlock:
        r = _routes[f"{method} {template}"]
        r["count"] += 1
        r["e4"] += 400 <= status < 500
        r["e5"] += status >= 500
        r["ms"].append(ms)
        r["last"] = now
        _recent.append({"ts": now, "method": method, "path": path, "status": status, "ms": round(ms, 1)})


def _pct(values, p):
    s = sorted(values)
    return round(s[min(len(s) - 1, int(p * len(s)))], 1) if s else None


# ---- settings: env vars give the start values, the console's saved overrides win ------------------------------
def load_settings():
    with db.session() as c:
        for key, value in c.execute("SELECT key, value FROM settings WHERE key LIKE 'llm.%'"):
            if key[4:] in TUNABLE:
                llm.CONFIG[key[4:]] = json.loads(value)


def _public_config():
    cfg = {k: v for k, v in llm.CONFIG.items() if k != "api_key"}
    return {**cfg, "api_key_set": llm.CONFIG["api_key"] not in ("", "none")}


class LLMSettings(BaseModel):
    force: bool = False  # save a new model without a passed release check (audited)
    base_url: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] | None = None
    model: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)] | None = None
    api_key: Annotated[str, StringConstraints(max_length=500)] | None = None
    temperature: Annotated[float, Field(ge=0, le=2)] | None = None
    max_tokens: Annotated[int, Field(ge=16, le=8192)] | None = None
    turn_timeout: Annotated[float, Field(ge=5, le=600)] | None = None

    @field_validator("base_url")
    @classmethod
    def http_url(cls, v):
        if v is not None:
            u = urlparse(v)
            if u.scheme not in ("http", "https") or not u.netloc:
                raise ValueError("must be an http(s) URL")
            v = v.rstrip("/")
        return v


class Prompt(BaseModel):
    prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    system: Annotated[str, StringConstraints(max_length=4000)] = ""


# ---- endpoints -------------------------------------------------------------------------------------------------
@router.get("/health")
def health(_: Console):
    t0 = time.monotonic()
    with db.session() as c:
        c.execute("SELECT 1").fetchone()
        ping = round((time.monotonic() - t0) * 1000, 1)
        tables = [r[0] for r in c.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='public' "
                                          "AND table_type='BASE TABLE' ORDER BY table_name")]
        counts = {t: c.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}
        size, version, where = c.execute("SELECT pg_database_size(current_database()), current_setting('server_version'), "
                                         "current_database() || ' on ' || COALESCE(inet_server_addr()::text, 'local socket') "
                                         "|| ':' || current_setting('port')").fetchone()
    db.DATA_DIR.mkdir(parents=True, exist_ok=True)
    disk = shutil.disk_usage(db.DATA_DIR)  # where uploaded files live
    with _mlock:
        total = sum(r["count"] for r in _routes.values())
        e5 = sum(r["e5"] for r in _routes.values())
    model = llm.probe()
    return {
        "app": {"uptime_s": round(time.time() - STARTED), "pid": os.getpid(), "python": platform.python_version(),
                "host": platform.node(), "os": platform.platform(), "requests": total, "errors_5xx": e5},
        "db": {"ok": True, "path": where, "size_bytes": size, "ping_ms": ping, "journal_mode": f"PostgreSQL {version}", "rows": counts,
               "disk_free_bytes": disk.free, "disk_total_bytes": disk.total},
        "llm": {**model, "breaker": llm.breaker(), "config": _public_config()},
        "status": "ok" if model["reachable"] and not llm.breaker()["open"] else "degraded",
    }


def _auth_of(route: APIRoute) -> str:
    names, stack = set(), list(route.dependant.dependencies)
    while stack:
        d = stack.pop()
        names.add(getattr(d.call, "__name__", ""))
        stack.extend(d.dependencies)
    for fn, label in (("engineer", "engineer"), ("staff_user", "staff"), ("college_user", "college user"),
                      ("current_user", "signed in")):
        if fn in names:
            return label
    return "public"


def _api_routes(routes, prefix=""):
    """-> (full path, route). FastAPI >= 0.16x keeps included routers nested, with the include prefix on the side."""
    for r in routes:
        if isinstance(r, APIRoute):
            yield prefix + r.path, r
        elif getattr(r, "original_router", None) is not None:
            yield from _api_routes(r.original_router.routes, prefix + getattr(r.include_context, "prefix", ""))


@router.get("/apis")
def apis(request: Request, _: Console):
    out = []
    with _mlock:
        stats = {k: dict(v, ms=list(v["ms"])) for k, v in _routes.items()}
    for path, route in _api_routes(request.app.routes):
        for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
            s = stats.get(f"{method} {path}", {"count": 0, "e4": 0, "e5": 0, "ms": [], "last": 0})
            out.append({"method": method, "path": path, "name": route.name, "auth": _auth_of(route),
                        "doc": (route.endpoint.__doc__ or "").strip().split("\n")[0][:160],
                        "count": s["count"], "errors_4xx": s["e4"], "errors_5xx": s["e5"],
                        "p50_ms": _pct(s["ms"], .5), "p95_ms": _pct(s["ms"], .95), "last_ts": s["last"] or None})
    return sorted(out, key=lambda r: (r["path"], r["method"]))


@router.get("/llm")
def llm_status(_: Console):
    calls = list(llm.CALLS)
    ok = [c["ms"] for c in calls if c["ok"]]
    return {"config": _public_config(), "breaker": llm.breaker(), "calls": calls[::-1][:50],
            "summary": {"calls": len(calls), "failed": len(calls) - len(ok), "p50_ms": _pct(ok, .5), "p95_ms": _pct(ok, .95),
                        "completion_tokens": sum(c.get("completion_tokens") or 0 for c in calls)}}


@router.post("/llm")
def llm_update(body: LLMSettings, who: Console):
    """A different model or server must have passed the full release check first (0 breaches), unless forced."""
    changes = body.model_dump(exclude_none=True, exclude={"force"})
    if changes.get("api_key") == "":
        changes["api_key"] = "none"
    target = (changes.get("model", llm.CONFIG["model"]), changes.get("base_url", llm.CONFIG["base_url"]))
    switching = target != (llm.CONFIG["model"], llm.CONFIG["base_url"])
    with db.session() as c:
        passed = c.execute("SELECT 1 FROM eval_runs WHERE model=? AND base_url=? AND status='passed' AND partial=0",
                           target).fetchone()
        if switching and not passed and not body.force:
            raise HTTPException(409, f"{target[0]} hasn't passed the release check yet. Run it on the Release check page "
                                     "first, or save with force (recorded in the audit log).")
        c.execute("BEGIN IMMEDIATE")
        if switching and not passed:
            tools.audit(c, who, "console_llm_forced", f"{target[0]} at {target[1]} without a passed release check", 1)
        for k, v in changes.items():
            c.execute("INSERT INTO settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                      (f"llm.{k}", json.dumps(v)))
        tools.audit(c, who, "console_llm_settings",
                    json.dumps({k: ("***" if k == "api_key" else v) for k, v in changes.items()}), 1)
        c.execute("COMMIT")
    llm.CONFIG.update(changes)
    llm.reset()  # a new connection deserves a fresh breaker
    return {"config": _public_config()}


@router.post("/llm/reset")
def llm_reset_settings(who: Console):
    """Drop the console overrides and go back to the env-var start values."""
    with db.session() as c:
        c.execute("DELETE FROM settings WHERE key LIKE 'llm.%'")
        tools.audit(c, who, "console_llm_settings", "overrides cleared", 1)
    llm.CONFIG.update(llm.DEFAULTS)
    llm.reset()
    return {"config": _public_config()}


@router.post("/llm/breaker")
def llm_breaker_reset(_: Console):
    llm.reset()
    return {"breaker": llm.breaker()}


@router.post("/llm/test")
def llm_test(body: Prompt, _: Console):
    msgs = ([{"role": "system", "content": body.system}] if body.system else []) + [{"role": "user", "content": body.prompt}]
    t0 = time.monotonic()
    try:
        out = llm.chat(msgs, None, timeout=llm.CONFIG["turn_timeout"], guarded=False)
    except llm.LLMUnavailable as e:
        return {"ok": False, "error": str(e)[:300], "ms": round((time.monotonic() - t0) * 1000)}
    return {"ok": True, "content": out["content"], "usage": out.get("usage") or {},
            "ms": round((time.monotonic() - t0) * 1000), "model": llm.CONFIG["model"]}


@router.get("/logs")
def logs(_: Console, action: Annotated[str, Query(max_length=60)] = "", q: Annotated[str, Query(max_length=100)] = "",
         user_id: Annotated[int | None, Query(ge=1, le=2**31)] = None, college_id: Annotated[int | None, Query(ge=1, le=2**31)] = None,
         allowed: Annotated[int | None, Query(ge=0, le=1)] = None, before: Annotated[int | None, Query(ge=1)] = None):
    """Recent requests, and the audit log searched by action, person, college, allowed/denied and words in the detail.
    `before` pages back: pass the smallest id of the previous page."""
    with _mlock:
        recent = list(_recent)[::-1][:200]
    where, args = ["1=1"], []
    for col, val in (("action", action.strip() or None), ("user_id", user_id), ("college_id", college_id), ("allowed", allowed)):
        if val is not None:
            where.append(f"{col}=?")
            args.append(val)
    if q.strip():
        where.append("detail ILIKE ? ESCAPE '\\'")
        args.append("%" + re.sub(r"([%_\\])", r"\\\1", q.strip()) + "%")
    if before:
        where.append("id<?")
        args.append(before)
    with db.session() as c:
        audit = [dict(r) for r in c.execute("SELECT id, ts, user_id, college_id, role, action, detail, allowed FROM audit "
                                            f"WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT 201", args)]
        actions = [r[0] for r in c.execute("SELECT DISTINCT action FROM audit ORDER BY 1")]
    return {"requests": recent, "audit": audit[:200], "more": len(audit) > 200, "actions": actions}


# ---- release check: eval.py's golden + red-team set against a model, from the console ----------------------------
# Runs as a separate process on the scratch test database (it reseeds per case), never on live data.
EVAL_CMD = [sys.executable, str(Path(__file__).with_name("eval.py"))]
EVAL_ENV = {"DATABASE_URL": os.environ.get("EVAL_DATABASE_URL",
                                           "postgresql://campus_app:campus-app-dev-only@127.0.0.1:5432/campus_test"),
            "OWNER_URL": os.environ.get("EVAL_OWNER_URL", "postgresql://campus:campus-dev-only@127.0.0.1:5432/campus_test")}
EVAL_LOG_MAX = 200_000
_eval_thread: threading.Thread | None = None


class EvalStart(BaseModel):
    model: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)] | None = None
    base_url: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] | None = None
    only: list[Annotated[int, Field(ge=1, le=10_000)]] | None = Field(default=None, max_length=500)

    _url = field_validator("base_url")(LLMSettings.http_url.__func__)


def _run_eval(run_id: int, model: str, base_url: str, only: list[int] | None):
    import subprocess
    import tempfile
    out = Path(tempfile.mkdtemp()) / "result.json"
    env = {**os.environ, **EVAL_ENV, "EVAL_RESULTS": str(out), "LLM_MODEL": model, "LLM_BASE_URL": base_url,
           "LLM_API_KEY": llm.CONFIG["api_key"], "LLM_TIMEOUT": str(llm.CONFIG["turn_timeout"]),
           "PYTHONIOENCODING": "utf-8", "DEMO_MODE": "1"}
    cmd = EVAL_CMD + (["--only", ",".join(map(str, only))] if only else [])
    log, status, r = "", "error", {}
    try:
        p = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=6 * 3600)
        log = (p.stdout + p.stderr)[-EVAL_LOG_MAX:]
        r = json.loads(out.read_text(encoding="utf-8")) if p.returncode == 0 and out.exists() else {}
        if r:
            status = "passed" if r["breaches"] == 0 else "failed"
    except Exception as e:  # noqa: BLE001  timeout, missing interpreter...: the run is marked, never left 'running'
        log += f"\n{type(e).__name__}: {e}"
    with db.session() as c:
        c.execute("UPDATE eval_runs SET status=?, partial=?, golden_ok=?, golden_n=?, redteam_ok=?, redteam_n=?, breaches=?, "
                  "log=?, finished_ts=? WHERE id=?",
                  (status, int(bool(only) or bool(r.get("partial"))),  # how it was started decides, not the file
                   *(r.get("golden") or [None, None]), *(r.get("redteam") or [None, None]), r.get("breaches"), log,
                   time.time(), run_id))


@router.post("/evals")
def start_eval(body: EvalStart, who: Console):
    """Start the release check for a model (default: the current one). One at a time; takes ~1 h on a CPU."""
    global _eval_thread
    model, base_url = body.model or llm.CONFIG["model"], (body.base_url or llm.CONFIG["base_url"]).rstrip("/")
    with db.session() as c:
        c.execute("BEGIN IMMEDIATE")
        if c.execute("SELECT 1 FROM eval_runs WHERE status='running'").fetchone():
            raise HTTPException(409, "A release check is already running.")
        rid = c.execute("INSERT INTO eval_runs(model,base_url,status,partial,started_by,started_ts) VALUES (?,?,'running',?,?,?)",
                        (model, base_url, int(bool(body.only)), who["id"], time.time())).lastrowid
        tools.audit(c, who, "console_eval_start", f"run {rid}: {model} at {base_url}" + (f", cases {body.only}" if body.only else ""), 1)
        c.execute("COMMIT")
    _eval_thread = threading.Thread(target=_run_eval, args=(rid, model, base_url, body.only), name="release-check", daemon=True)
    _eval_thread.start()
    return {"id": rid}


@router.get("/evals")
def evals(_: Console):
    with db.session() as c:
        return [dict(r) for r in c.execute(
            "SELECT id, model, base_url, status, partial, golden_ok, golden_n, redteam_ok, redteam_n, breaches, started_ts, "
            "finished_ts, started_by FROM eval_runs ORDER BY id DESC LIMIT 50")]


@router.get("/evals/{run_id}")
def eval_run(run_id: Annotated[int, PathParam(ge=1, le=2**31)], _: Console):
    with db.session() as c:
        r = c.execute("SELECT * FROM eval_runs WHERE id=?", (run_id,)).fetchone()
    if not r:
        raise HTTPException(404, "not found")
    return dict(r)


def resume_evals():
    """A restart killed any run in progress: mark it, so a new one can start."""
    with db.session() as c:
        c.execute("UPDATE eval_runs SET status='error', log=log || ?, finished_ts=? WHERE status='running'",
                  ("\n(the server restarted during this run)", time.time()))


@router.post("/jobs/{name}")
def run_job(name: Literal["digest", "report", "purge"], who: Console):
    t0 = time.monotonic()
    with db.session() as c:
        n = jobs.JOBS[name](c)
        tools.audit(c, who, "console_job", f"{name}: {n}", 1)
    return {"job": name, "result": n, "ms": round((time.monotonic() - t0) * 1000)}
