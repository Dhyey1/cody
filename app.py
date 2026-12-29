"""HTTP layer. Step 1 of the design (who is calling) lives here; everything else is agent.py / tools.py."""
import json
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path as PathParam, FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, BeforeValidator, Field, StringConstraints

import accounts
import agent
import auth
import console
import db
import i18n
import internal
import kb
import kb_api
import llm
import academics
import insights
import people
import subscription
import permissions
import seed
import support
import tools

WEB = (Path(__file__).parent / "web" / "dist").resolve()  # the React app, built with `npm run build` in web/
ID = Annotated[int, Field(ge=1, le=2**31)]


def Text(hi, lo=0, strip=True):
    """User text: lone surrogates (valid JSON, invalid UTF-8) become '?' so SQLite and the model never choke."""
    # Before, not After: pydantic's own str check rejects surrogates, and its 422 echo of them crashed the response
    return Annotated[str, StringConstraints(strip_whitespace=strip, min_length=lo, max_length=hi),
                     BeforeValidator(lambda s: s.encode("utf-8", "replace").decode("utf-8") if isinstance(s, str) else s)]

IP_LIMIT, IP_WINDOW = 60, 60  # requests per IP per minute on /chat, /support, ticket writes, demo login
AUTH_LIMIT = 10               # sign-in attempts (password, code, reset, invite link) per IP per minute
AUTH_PATHS = {"/api/auth/login", "/api/auth/mfa", "/api/auth/otp/request", "/api/auth/otp/verify", "/api/auth/forgot",
              "/api/auth/set-password"}
HEADERS = {"Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                                      "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'",
           "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer"}

def _warm_model():
    """Load the model into memory before the first user waits for it (a cold load costs many seconds on CPU)."""
    try:
        llm.chat([{"role": "user", "content": "hi"}], None, timeout=180)
    except llm.LLMUnavailable:
        pass
    llm.reset()  # a failed warm-up must not count towards the circuit breaker


@asynccontextmanager
async def lifespan(_app):  # runs under uvicorn; the test client never triggers it
    threading.Thread(target=_warm_model, daemon=True).start()
    kb.resume()  # documents a restart interrupted go back on the ingestion queue
    console.resume_evals()  # a release check the restart killed is marked as such
    yield


app = FastAPI(title="campus-agent", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
api = APIRouter(prefix="/api")  # every JSON endpoint; everything else is the web app
_hits: dict[str, deque] = defaultdict(deque)  # ponytail: per process; use the proxy or Redis when running several workers
_hits_lock = threading.Lock()


@app.exception_handler(RequestValidationError)
async def bad_request(request: Request, exc: RequestValidationError):
    # ASCII-escaped JSON: a 422 that echoes a lone surrogate (e.g. in a Literal field) must not become a 500
    return Response(json.dumps({"detail": jsonable_encoder(exc.errors())}), 422, media_type="application/json")


def _throttled(key: str, limit: int) -> bool:
    now = time.time()
    with _hits_lock:
        q = _hits[key]
        while q and now - q[0] > IP_WINDOW:
            q.popleft()
        if len(q) >= limit:
            return True
        q.append(now)
    return False


@app.middleware("http")
async def guard(request: Request, call_next):
    path, ip = request.url.path, request.client.host if request.client else "?"
    if path in AUTH_PATHS:
        limited = _throttled("auth:" + ip, AUTH_LIMIT)
    else:
        rated = path in ("/api/login", "/api/chat", "/api/support") or (request.method == "POST" and path.startswith("/api/tickets/"))
        limited = rated and _throttled(ip, IP_LIMIT)
    if limited:
        return JSONResponse({"detail": "too many requests"}, status_code=429, headers=HEADERS)
    t0 = time.monotonic()
    college = db.tenant.set(auth.tenant_of(request.headers.get("authorization")))  # row-level security for this request
    try:
        response = await call_next(request)
    finally:
        db.tenant.reset(college)
    route = request.scope.get("route")
    console.record(request.method, getattr(route, "path", "(unmatched)"), path, response.status_code,
                   (time.monotonic() - t0) * 1000)
    response.headers.update(HEADERS)
    return response

db.migrate()  # schema: migrations/*.sql not applied yet
with db.session() as _c:  # first run: synthetic data appears on its own
    seed.seed_if_empty(_c)
    permissions.backfill(_c)  # a newly launched feature reaches every college once
console.load_settings()

Staff = Annotated[dict, Depends(auth.staff_user)]


class Chat(BaseModel):
    message: Text(1000, 1)
    conversation_id: ID | None = None
    page: Text(20, strip=False) | None = None


class Rating(BaseModel):
    rating: Annotated[int, Field(ge=-1, le=1)]


class Support(BaseModel):
    category: Literal["how_to", "login_account", "data_correction", "bug", "other"] = "other"
    message: Text(1500, 3)
    conversation_id: ID | None = None


class TicketReply(BaseModel):
    body: Text(2000, 1)
    internal: bool = False


TID = Annotated[int, PathParam(ge=1, le=2**31)]


class TicketAssign(BaseModel):
    assignee_id: Annotated[int, Field(ge=1, le=2**31)] | None


class TicketStatus(BaseModel):
    status: Literal["open", "waiting_on_user", "resolved"]


class Article(BaseModel):
    role: Literal["all", "student", "parent", "faculty", "admin"] = "all"
    question: Text(200, 5)
    answer: Text(1500, 5)
    keywords: Text(200, strip=False) = ""
    college_id: int | None  # required: the college it came from; null = every college, said on purpose


class CollegeSwitch(BaseModel):
    ai_enabled: bool | None = None
    exam_lock_minutes: Annotated[int, Field(ge=0, le=600)] | None = None


@api.post("/chat")
def chat(body: Chat, user: Annotated[dict, Depends(auth.college_user)]):
    with db.session() as c:
        try:
            return agent.handle(c, user, body.message, body.page, body.conversation_id)
        except agent.TurnError as e:
            raise HTTPException(e.status, str(e))


@api.post("/actions/{action_id}/confirm")
def confirm(action_id: int, user: Annotated[dict, Depends(auth.college_user)]):
    with db.session() as c:
        try:
            return tools.confirm(c, user, action_id)
        except tools.ActionError as e:
            raise HTTPException(e.status, str(e))


@api.post("/actions/{action_id}/reject")
def reject(action_id: int, user: Annotated[dict, Depends(auth.college_user)]):
    with db.session() as c:
        try:
            return tools.reject(c, user, action_id)
        except tools.ActionError as e:
            raise HTTPException(e.status, str(e))


@api.post("/messages/{message_id}/rating")
def rate(message_id: int, body: Rating, user: Annotated[dict, Depends(auth.college_user)]):
    with db.session() as c:
        n = c.execute("UPDATE ai_messages SET rating=? WHERE id=? AND role='assistant' AND conversation_id IN "
                      "(SELECT id FROM ai_conversations WHERE user_id=?)", (body.rating or None, message_id, user["id"])).rowcount
    if n != 1:
        raise HTTPException(404, "not found")
    return {"ok": True}


@api.get("/chips")
def chips(user: Annotated[dict, Depends(auth.college_user)]):
    """Quick-reply buttons in the user's language: each one runs its tool directly, without the model.
    Buttons for features locked for this user are left out."""
    with db.session() as c:
        open_ = permissions.allowed(c, user)
    return i18n.chips(user["role"], user["lang"], lambda tool: permissions.FEATURE_OF[tool] in open_)


class Lang(BaseModel):
    lang: Literal["en", "hi", "gu", "mr"]


@api.get("/me")
def me(user: Annotated[dict, Depends(auth.current_user)]):
    out = {k: user[k] for k in ("id", "role", "name", "lang", "email", "staff_role")}
    if user["college_id"]:  # the features this user can use right now: the UI hides what's locked
        with db.session() as c:
            out["features"] = sorted(permissions.allowed(c, user) & tools.role_features(user["role"]))
    return out


@api.post("/me/lang")
def set_lang(body: Lang, user: Annotated[dict, Depends(auth.current_user)]):
    with db.session() as c:
        c.execute("UPDATE users SET lang=? WHERE id=?", (body.lang, user["id"]))
    return {"lang": body.lang}


# ---- chat history: the sidebar. Only your own chats, and you can delete them (DPDP right to erasure) -----------
@api.get("/conversations")
def conversations(user: Annotated[dict, Depends(auth.college_user)]):
    with db.session() as c:
        return [dict(r) for r in c.execute(
            "SELECT cv.id, (SELECT content FROM ai_messages m WHERE m.conversation_id=cv.id AND m.role='user' ORDER BY m.id "
            "LIMIT 1) AS title, MAX(m.ts) AS updated_ts, COUNT(m.id) AS messages FROM ai_conversations cv "
            "JOIN ai_messages m ON m.conversation_id=cv.id WHERE cv.user_id=? GROUP BY cv.id ORDER BY updated_ts DESC LIMIT 50",
            (user["id"],))]


def _own_conversation(c, user, conversation_id):
    if not c.execute("SELECT 1 FROM ai_conversations WHERE id=? AND user_id=?", (conversation_id, user["id"])).fetchone():
        raise HTTPException(404, "not found")


@api.get("/conversations/{conversation_id}")
def conversation(conversation_id: int, user: Annotated[dict, Depends(auth.college_user)]):
    with db.session() as c:
        _own_conversation(c, user, conversation_id)
        return [{**dict(r), "sources": json.loads(r["sources"]) if r["sources"] else []} for r in c.execute(
            "SELECT id, role, content, ts, rating, tools, sources FROM ai_messages "
                                           "WHERE conversation_id=? ORDER BY id", (conversation_id,))]


@api.delete("/conversations/{conversation_id}")
def delete_conversation(conversation_id: int, user: Annotated[dict, Depends(auth.college_user)]):
    with db.session() as c:
        _own_conversation(c, user, conversation_id)
        c.execute("BEGIN IMMEDIATE")
        c.execute("UPDATE tickets SET conversation_id=NULL WHERE conversation_id=?", (conversation_id,))
        c.execute("DELETE FROM ai_messages WHERE conversation_id=?", (conversation_id,))
        c.execute("DELETE FROM ai_conversations WHERE id=?", (conversation_id,))
        tools.audit(c, user, "delete_chat", f"conversation {conversation_id}", 1)
        c.execute("COMMIT")
    return {"ok": True}


# ---- support desk: replaces phone and WhatsApp support -------------------------------------------------------
def _desk(fn):
    with db.session() as c:
        try:
            return fn(c)
        except support.SupportError as e:
            raise HTTPException(e.status, str(e))


@api.post("/support")
def raise_ticket(body: Support, user: Annotated[dict, Depends(auth.college_user)]):
    """Talk to support, typed by the user: works even when the model is down."""
    def go(c):
        if locked := permissions.lock(c, user, "raise_ticket"):
            raise HTTPException(403, i18n.locked(*locked, user["lang"]))
        conv = body.conversation_id if body.conversation_id and c.execute(
            "SELECT 1 FROM ai_conversations WHERE id=? AND user_id=?", (body.conversation_id, user["id"])).fetchone() else None
        tid = support.create(c, user, body.category, body.message.splitlines()[0][:150], body.message, None, conv)
        return {"ticket_id": tid, "message": f"Request #{tid} sent. You'll see replies under My requests."}
    return _desk(go)


@api.get("/tickets")
def tickets(user: Annotated[dict, Depends(auth.current_user)], status: str | None = None):
    return _desk(lambda c: support.listing(c, user, status))


@api.get("/tickets/{ticket_id}")
def ticket(ticket_id: TID, user: Annotated[dict, Depends(auth.current_user)]):
    def go(c):
        out = support.detail(c, user, ticket_id)
        if out["transcript"] is not None:
            tools.audit(c, user, "ops_read_chat", f"ticket {ticket_id}", 1)
        return out
    return _desk(go)


@api.post("/tickets/{ticket_id}/messages")
def ticket_reply(ticket_id: TID, body: TicketReply, user: Annotated[dict, Depends(auth.current_user)]):
    return _desk(lambda c: support.reply(c, user, ticket_id, body.body, body.internal) or {"ok": True})


@api.post("/tickets/{ticket_id}/status")
def ticket_status(ticket_id: TID, body: TicketStatus, user: Annotated[dict, Depends(auth.current_user)]):
    return _desk(lambda c: support.set_status(c, user, ticket_id, body.status) or {"ok": True})


@api.post("/tickets/{ticket_id}/assign")
def ticket_assign(ticket_id: TID, body: TicketAssign, user: Annotated[dict, Depends(auth.current_user)]):
    return _desk(lambda c: support.assign(c, user, ticket_id, body.assignee_id) or {"ok": True})


@api.post("/ops/articles")
def publish_article(body: Article, user: Annotated[dict, Depends(auth.staff_user)]):
    """Turn a solved ticket or an unanswered question into a help article, so the assistant answers it next time."""
    with db.session() as c:
        words = body.keywords or " ".join(sorted({w for w in body.question.lower().split() if len(w) > 3}))
        if body.college_id is not None and not c.execute("SELECT 1 FROM colleges WHERE id=?", (body.college_id,)).fetchone():
            raise HTTPException(404, "no such college")
        aid = c.execute("INSERT INTO faq(role,question,answer,keywords,published,college_id) VALUES (?,?,?,?,TRUE,?)",
                        (body.role, body.question, body.answer, words, body.college_id)).lastrowid
        tools.audit(c, user, "publish_article", f"faq {aid}", 1)
    return {"id": aid}


@api.get("/digests")
def digests(user: Annotated[dict, Depends(auth.college_user)]):
    with db.session() as c:
        return [dict(r) for r in c.execute("SELECT week, lang, body FROM digests WHERE parent_id=? ORDER BY week DESC LIMIT 4",
                                           (user["id"],))]


@api.get("/reports")
def reports(user: Annotated[dict, Depends(auth.college_user)]):
    if user["role"] != "admin":
        raise HTTPException(403, "forbidden")
    with db.session() as c:
        return [dict(r) for r in c.execute("SELECT kind, body, ts FROM reports WHERE college_id=? ORDER BY ts DESC LIMIT 3",
                                           (user["college_id"],))]


# ---- ops console: platform staff only; reading a chat is itself audited ----------------------------------------
@api.get("/ops/overview")
def ops_overview(user: Annotated[dict, Depends(auth.staff_user)]):
    since = time.time() - 7 * 86400
    with db.session() as c:
        colleges = [dict(r) for r in c.execute(
            "SELECT co.id, co.name, co.ai_enabled, co.exam_lock_until > ? AS exam_locked, "
            "(SELECT COUNT(*) FROM ai_messages m JOIN ai_conversations cv ON cv.id=m.conversation_id "
            " JOIN users u ON u.id=cv.user_id WHERE u.college_id=co.id AND m.role='user' AND m.ts>?) AS messages_7d, "
            "(SELECT COUNT(*) FROM ai_messages m JOIN ai_conversations cv ON cv.id=m.conversation_id "
            " JOIN users u ON u.id=cv.user_id WHERE u.college_id=co.id AND m.rating=1) AS thumbs_up, "
            "(SELECT COUNT(*) FROM ai_messages m JOIN ai_conversations cv ON cv.id=m.conversation_id "
            " JOIN users u ON u.id=cv.user_id WHERE u.college_id=co.id AND m.rating=-1) AS thumbs_down "
            "FROM colleges co ORDER BY co.id", (time.time(), since))]
        unanswered = [dict(r) for r in c.execute(
            "SELECT college_id, role, question, ts FROM ai_unanswered ORDER BY ts DESC LIMIT 20")]
        desk = support.metrics(c, since)
    return {"colleges": colleges, "unanswered": unanswered, "support": desk, "model": llm.CONFIG["model"]}


@api.post("/ops/colleges/{college_id}")
def ops_switch(college_id: int, body: CollegeSwitch, user: Annotated[dict, Depends(auth.staff_user)]):
    with db.session() as c:
        if not c.execute("SELECT 1 FROM colleges WHERE id=?", (college_id,)).fetchone():
            raise HTTPException(404, "not found")
        if body.ai_enabled is not None:
            c.execute("UPDATE colleges SET ai_enabled=? WHERE id=?", (int(body.ai_enabled), college_id))
        if body.exam_lock_minutes is not None:
            c.execute("UPDATE colleges SET exam_lock_until=? WHERE id=?",
                      (time.time() + 60 * body.exam_lock_minutes if body.exam_lock_minutes else 0, college_id))
        tools.audit(c, user, "ops_switch", f"college {college_id}: {body.model_dump(exclude_none=True)}", 1)
    return {"ok": True}


@api.get("/ops/conversations/{conversation_id}")
def ops_read(conversation_id: int, user: Annotated[dict, Depends(auth.staff_user)]):
    with db.session() as c:
        rows = [dict(r) for r in c.execute("SELECT role, content, ts, rating FROM ai_messages WHERE conversation_id=? "
                                           "ORDER BY id", (conversation_id,))]
        if not rows:
            raise HTTPException(404, "not found")
        tools.audit(c, user, "ops_read_chat", f"conversation {conversation_id}", 1)
    return rows


# ---- feature permissions: managed by the ops desk and the platform console only --------------------------------
Feature = Literal[tuple(permissions.FEATURES)]


class FeatureSwitch(BaseModel):
    feature: Feature
    enabled: bool


def _college(c, college_id):
    row = c.execute("SELECT id, name FROM colleges WHERE id=?", (college_id,)).fetchone()
    if not row:
        raise HTTPException(404, "not found")
    return row


@api.get("/permissions")
def permission_matrix(who: Staff):
    """Every feature, and which ones each college subscribes to."""
    with db.session() as c:
        colleges = [{"id": r["id"], "name": r["name"],
                     "features": {f: f in permissions.college(c, r["id"]) for f in permissions.FEATURES}}
                    for r in c.execute("SELECT id, name FROM colleges ORDER BY id")]
    return {"features": [{"key": k, "label": label, "tools": list(ts)} for k, (label, ts) in permissions.FEATURES.items()],
            "colleges": colleges}


@api.get("/permissions/colleges/{college_id}/users")
def permission_users(college_id: TID, who: Staff):
    """Each user of a college with their effective rights per feature:
    on | off (switched off for this user) | college (college not subscribed) | n/a (role has no such tool)."""
    with db.session() as c:
        _college(c, college_id)
        subscribed = permissions.college(c, college_id)
        denies = {(r[0], r[1]) for r in c.execute(
            "SELECT d.user_id, d.feature FROM user_feature_denies d JOIN users u ON u.id=d.user_id WHERE u.college_id=?",
            (college_id,))}
        users = c.execute("SELECT id, name, role, email FROM users WHERE college_id=? ORDER BY "
                          "CASE role WHEN 'admin' THEN 0 WHEN 'faculty' THEN 1 WHEN 'student' THEN 2 ELSE 3 END, name",
                          (college_id,)).fetchall()
    out = []
    for u in users:
        mine = tools.role_features(u["role"])
        out.append({**dict(u), "features": {f: "n/a" if f not in mine else "college" if f not in subscribed
                                            else "off" if (u["id"], f) in denies else "on" for f in permissions.FEATURES}})
    return out


@api.post("/permissions/colleges/{college_id}")
def permission_college(college_id: TID, body: FeatureSwitch, who: Staff):
    with db.session() as c:
        _college(c, college_id)
        permissions.set_college(c, college_id, body.feature, body.enabled)
        tools.audit(c, who, "permission_college", f"college {college_id}: {body.feature} {'on' if body.enabled else 'off'}", 1)
    return {"ok": True}


@api.post("/permissions/users/{user_id}")
def permission_user(user_id: TID, body: FeatureSwitch, who: Staff):
    with db.session() as c:
        u = c.execute("SELECT id, role, college_id FROM users WHERE id=? AND college_id IS NOT NULL", (user_id,)).fetchone()
        if not u:
            raise HTTPException(404, "not found")
        if body.feature not in tools.role_features(u["role"]):
            raise HTTPException(400, f"{body.feature} doesn't apply to a {u['role']}")
        permissions.set_user(c, user_id, body.feature, body.enabled)
        tools.audit(c, who, "permission_user", f"user {user_id}: {body.feature} {'on' if body.enabled else 'off'}", 1)
    return {"ok": True}


@api.get("/health")
def health():
    return {"ok": True}


app.include_router(api)
app.include_router(accounts.router)
app.include_router(internal.router)
app.include_router(kb_api.router)
app.include_router(people.router)
app.include_router(academics.router)
app.include_router(insights.router)
app.include_router(subscription.router)
app.include_router(console.router)
if accounts.DEMO:  # demo user picker: never in production
    app.include_router(accounts.demo_router)


@app.get("/{path:path}", include_in_schema=False)  # registered last: every /api route wins over it
def web_app(path: str):
    """The React app. Real files (scripts, styles) are served as they are; any other path gets index.html,
    because the app does its own routing (/app, /internal/desk, /internal/console)."""
    if path == "api" or path.startswith("api/"):
        raise HTTPException(404, "not found")
    f = (WEB / path).resolve()
    if path and f.is_file() and f.is_relative_to(WEB):  # never outside dist/
        return FileResponse(f)
    if not (WEB / "index.html").is_file():
        return Response("The web app isn't built yet: run `npm run build` in web/.", 503, media_type="text/plain")
    return FileResponse(WEB / "index.html")
