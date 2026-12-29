"""Accounts: sign-in, sessions, passwords, invites, resets, email sign-in codes and staff two-factor.

  Sign-in      email + password (argon2id). College users get a session at once. Staff (role 'ops') must also pass a
               TOTP code; on their first sign-in they enrol an authenticator app. A password alone never opens the
               internal tools.
  Sessions     a short access JWT (15 min, kept in memory by the web app) plus a refresh token in an httpOnly,
               SameSite=Strict cookie, scoped to /api/auth. Every refresh rotates it; presenting an older one (a stolen
               or replayed token) revokes the whole session. A 30 s grace covers two tabs refreshing at once.
  Codes        invite links (72 h), reset links (1 h) and 6-digit email sign-in codes (10 min, 5 tries) are random,
               single-use and stored only as hashes.
  Lockout      5 wrong passwords or codes lock the account for 15 minutes; per-IP limits sit in app.py's middleware.
  Privacy      forgot-password and email-code requests answer the same whether or not the account exists.
  Demo         DEMO_MODE=1 adds the demo user picker (/api/demo-users, /api/login by id). Never in production."""
import hashlib
import hmac
import os
import secrets
import time
from typing import Annotated, Literal

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, StringConstraints

import auth
import db
import mailer
import tools

DEMO = os.environ.get("DEMO_MODE") == "1"
APP_URL = os.environ.get("APP_URL", "http://localhost:8011").rstrip("/")
COOKIE_SECURE = APP_URL.startswith("https://")
ACCESS_TTL = 15 * 60
REFRESH_TTL = {"app": 30 * 86400, "staff": 12 * 3600}
INVITE_TTL, RESET_TTL, OTP_TTL, MFA_TTL = 72 * 3600, 3600, 600, 300
OTP_TRIES, LOCK_AFTER, LOCK_FOR, REUSE_GRACE = 5, 5, 15 * 60, 30
MIN_PASSWORD = 10

_ph = PasswordHasher()
_DUMMY = _ph.hash("not-a-real-password")  # unknown emails cost the same work: no timing hint that an account exists

router = APIRouter(prefix="/api/auth")
demo_router = APIRouter(prefix="/api")


def hash_password(password: str) -> str:
    return _ph.hash(password)


def _password_ok(stored: str | None, password: str) -> bool:
    try:
        return _ph.verify(stored or _DUMMY, password) and bool(stored)
    except (VerificationError, InvalidHashError):
        return False


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def _who(u) -> dict:
    return {"id": u["id"], "college_id": u["college_id"], "role": u["role"]} if u else {"id": None, "role": "anonymous"}


def _area(u) -> str:
    return "staff" if u["role"] == "ops" else "app"


def _link(u, token: str) -> str:
    return f"{APP_URL}/{'internal' if u['role'] == 'ops' else 'app'}/set-password?token={token}"


# ---- sessions --------------------------------------------------------------------------------------------------
def _cookie(response: Response, area: str, value: str | None):
    name = f"ca_refresh_{area}"
    if value is None:
        response.delete_cookie(name, path="/api/auth")
    else:
        response.set_cookie(name, value, max_age=REFRESH_TTL[area], httponly=True, secure=COOKIE_SECURE,
                            samesite="strict", path="/api/auth")


def _access(u, sid: str, area: str) -> dict:
    return {"access_token": auth.issue(str(u["id"]), area, ACCESS_TTL, sid=sid, cid=u["college_id"]), "expires_in": ACCESS_TTL,
            "area": area, "role": u["role"], "name": u["name"]}


SUSPENDED = HTTPException(403, "Your college's account is paused. Please contact your college office.")


def _suspended(c, college_id) -> bool:
    return bool(college_id) and c.execute("SELECT status FROM colleges WHERE id=?", (college_id,)).fetchone()["status"] != "active"


def start_session(c, u, area: str, request: Request, response: Response) -> dict:
    if _suspended(c, u["college_id"]):  # every way in (password, email code, two-step, demo) passes here
        raise SUSPENDED
    sid, secret, now = secrets.token_urlsafe(16), secrets.token_urlsafe(32), time.time()
    c.execute("INSERT INTO sessions(id,user_id,area,refresh_hash,created_ts,last_used_ts,expires_ts,user_agent) "
              "VALUES (?,?,?,?,?,?,?,?)", (sid, u["id"], area, _sha(secret), now, now, now + REFRESH_TTL[area],
                                         (request.headers.get("user-agent") or "")[:200]))
    c.execute("UPDATE users SET last_login=?, failed_logins=0, locked_until=0 WHERE id=?", (now, u["id"]))
    tools.audit(c, _who(u), "login", area, 1)
    _cookie(response, area, f"{sid}.{secret}")
    return _access(u, sid, area)


def _fail(c, u, what: str):
    """Count a wrong password/code; the 5th in a row locks the account for 15 minutes."""
    if u:
        c.execute("UPDATE users SET failed_logins=CASE WHEN failed_logins+1>=? THEN 0 ELSE failed_logins+1 END, "
                  "locked_until=CASE WHEN failed_logins+1>=? THEN ? ELSE locked_until END WHERE id=?",
                  (LOCK_AFTER, LOCK_AFTER, time.time() + LOCK_FOR, u["id"]))
    tools.audit(c, _who(u), "login", f"failed: {what}", 0)


def _locked(u) -> bool:
    return bool(u) and u["locked_until"] > time.time()


LOCKED = HTTPException(429, "Too many failed attempts. Try again in 15 minutes.")

Email = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, max_length=254, pattern=r"^[^@\s,;<>\x00-\x1f\x7f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]+@[^@\s,;<>\x00-\x1f\x7f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]+\.[^@\s,;<>\x00-\x1f\x7f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]+$")]
Area = Literal["app", "staff"]


class LoginBody(BaseModel):
    email: Email
    password: Annotated[str, StringConstraints(max_length=200)]
    area: Area = "app"


class MfaBody(BaseModel):
    mfa_token: Annotated[str, StringConstraints(max_length=2048)]
    code: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^\d{6}$")]


class AreaBody(BaseModel):
    area: Area


class EmailBody(BaseModel):
    email: Email


class OtpBody(BaseModel):
    email: Email
    code: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^\d{6}$")]


class SetPasswordBody(BaseModel):
    token: Annotated[str, StringConstraints(max_length=200)]
    password: Annotated[str, StringConstraints(max_length=200)]


class InviteBody(BaseModel):
    email: Email
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    role: Literal["student", "parent", "faculty", "admin", "ops"]
    college_id: Annotated[int, Field(ge=1, le=2**31)] | None = None
    staff_role: Literal["support", "engineer", "owner"] | None = None


def _user_by_email(c, email):
    return c.execute("SELECT * FROM users WHERE lower(email)=?", (email,)).fetchone()


@router.post("/login")
def login(body: LoginBody, request: Request, response: Response):
    with db.session() as c:
        u = _user_by_email(c, body.email)
        if _locked(u):
            _password_ok(None, body.password)  # same work either way
            raise LOCKED
        if not u or u["status"] != "active" or not _password_ok(u["password_hash"], body.password):
            _fail(c, u, f"password ({body.area})")
            raise HTTPException(401, "Wrong email or password.")
        if _area(u) != body.area:
            raise HTTPException(403, "This account signs in on the " +
                                ("staff page (/internal)." if _area(u) == "staff" else "college app (/app)."))
        if _area(u) == "staff":  # a password alone never opens the internal tools
            if u["totp_secret"]:
                return {"mfa": "code", "mfa_token": auth.issue(str(u["id"]), "mfa", MFA_TTL)}
            secret = pyotp.random_base32()  # first staff sign-in: enrol an authenticator app
            return {"mfa": "setup", "secret": secret,
                    "otpauth_uri": pyotp.TOTP(secret).provisioning_uri(name=u["email"], issuer_name="campus-agent"),
                    "mfa_token": auth.issue(str(u["id"]), "mfa", MFA_TTL * 2, setup=secret)}
        return start_session(c, u, "app", request, response)


@router.post("/mfa")
def mfa(body: MfaBody, request: Request, response: Response):
    cl = auth.claims(body.mfa_token, "mfa")
    if not cl or not cl["sub"].isdigit():
        raise HTTPException(401, "That sign-in has expired. Start again.")
    with db.session() as c:
        u = c.execute("SELECT * FROM users WHERE id=? AND role='ops' AND status='active'", (int(cl["sub"]),)).fetchone()
        if not u:
            raise HTTPException(401, "That sign-in has expired. Start again.")
        if _locked(u):
            raise LOCKED
        secret = u["totp_secret"] or cl.get("setup")  # an enrolled secret is never replaced by a setup token
        # ponytail: a code stays valid for its whole 30 s window (no replay ledger); store the last used step if needed
        if not isinstance(secret, str) or not pyotp.TOTP(secret).verify(body.code, valid_window=1):
            _fail(c, u, "two-factor code")
            raise HTTPException(401, "Wrong code. Check the time on your phone and try the newest code.")
        if not u["totp_secret"]:
            c.execute("UPDATE users SET totp_secret=? WHERE id=?", (secret, u["id"]))
            tools.audit(c, _who(u), "mfa_enrolled", "", 1)
        return start_session(c, u, "staff", request, response)


@router.post("/refresh")
def refresh(body: AreaBody, request: Request, response: Response):
    sid, _, secret = request.cookies.get(f"ca_refresh_{body.area}", "").partition(".")
    now = time.time()
    with db.session() as c:
        s = c.execute("SELECT s.*, u.role, u.name, u.status, u.college_id FROM sessions s JOIN users u ON u.id=s.user_id "
                      "WHERE s.id=? AND s.area=?", (sid, body.area)).fetchone()
        if not s or s["revoked_ts"] or s["expires_ts"] < now or s["status"] != "active" or not secret:
            _cookie(response, body.area, None)
            raise HTTPException(401, "Signed out.")
        u = {"id": s["user_id"], "role": s["role"], "name": s["name"], "college_id": s["college_id"]}
        if _suspended(c, u["college_id"]):
            _cookie(response, body.area, None)
            raise SUSPENDED
        if hmac.compare_digest(s["refresh_hash"], _sha(secret)):
            new = secrets.token_urlsafe(32)
            c.execute("UPDATE sessions SET prev_refresh_hash=refresh_hash, rotated_ts=?, refresh_hash=?, last_used_ts=? "
                      "WHERE id=?", (now, _sha(new), now, sid))
            _cookie(response, body.area, f"{sid}.{new}")
            return _access(u, sid, body.area)
        if s["prev_refresh_hash"] and hmac.compare_digest(s["prev_refresh_hash"], _sha(secret)) and \
                now - (s["rotated_ts"] or 0) < REUSE_GRACE:  # another tab refreshed a moment ago: no new token, no alarm
            return _access(u, sid, body.area)
        c.execute("UPDATE sessions SET revoked_ts=? WHERE id=?", (now, sid))  # an old token came back: assume theft
        tools.audit(c, _who(u), "refresh_reuse", f"session {sid} revoked", 0)
        _cookie(response, body.area, None)
        raise HTTPException(401, "Signed out.")


@router.post("/logout")
def logout(body: AreaBody, request: Request, response: Response):
    sid, _, secret = request.cookies.get(f"ca_refresh_{body.area}", "").partition(".")
    with db.session() as c:
        s = c.execute("SELECT refresh_hash FROM sessions WHERE id=?", (sid,)).fetchone()
        if s and secret and hmac.compare_digest(s["refresh_hash"], _sha(secret)):
            c.execute("UPDATE sessions SET revoked_ts=? WHERE id=? AND revoked_ts IS NULL", (time.time(), sid))
    _cookie(response, body.area, None)
    return {"ok": True}


@router.post("/logout-all")
def logout_all(user: auth.User, response: Response):
    """Sign out on every device, this one included."""
    with db.session() as c:
        n = c.execute("UPDATE sessions SET revoked_ts=? WHERE user_id=? AND revoked_ts IS NULL",
                      (time.time(), user["id"])).rowcount
        tools.audit(c, user, "logout_all", f"{n} sessions", 1)
    _cookie(response, _area(user), None)
    return {"ok": True, "sessions": n}


# ---- one-time codes: invite links, reset links, email sign-in codes ----------------------------------------------
def _new_code(c, u, kind: str, ttl: int, secret: str) -> int:
    now = time.time()
    c.execute("UPDATE one_time_codes SET used_ts=? WHERE user_id=? AND kind=? AND used_ts IS NULL", (now, u["id"], kind))
    return c.execute("INSERT INTO one_time_codes(user_id,kind,code_hash,created_ts,expires_ts) VALUES (?,?,?,?,?)",
                     (u["id"], kind, _sha(f"{u['id']}:{secret}"), now, now + ttl)).lastrowid


SENT_IF_EXISTS = {"ok": True, "message": "If that email has an account, we've sent it a message."}


@router.post("/forgot")
def forgot(body: EmailBody):
    with db.session() as c:
        u = _user_by_email(c, body.email)
        if u and u["status"] != "disabled":
            secret = secrets.token_urlsafe(32)
            cid = _new_code(c, u, "reset", RESET_TTL, secret)
            mailer.try_send(u["email"], "Reset your campus-agent password",
                        f"Hi {u['name']},\n\nSet a new password here (the link works once, for 1 hour):\n"
                        f"{_link(u, f'{cid}.{secret}')}\n\nIf you didn't ask for this, ignore this email.")
            tools.audit(c, _who(u), "password_reset_requested", "", 1)
    return SENT_IF_EXISTS


def _password_problem(password: str, email: str) -> str | None:
    if len(password) < MIN_PASSWORD:
        return f"Use at least {MIN_PASSWORD} characters."
    if len(set(password)) < 4 or password.lower() in email.lower() or email.split("@")[0].lower() in password.lower():
        return "That password is too easy to guess. Try a few unrelated words."
    return None


@router.post("/set-password")
def set_password(body: SetPasswordBody):
    """Finish an invite or a reset: the link's token sets the password once, and signs out every other session."""
    cid, _, secret = body.token.partition(".")
    now = time.time()
    with db.session() as c:
        row = c.execute("SELECT o.*, u.email, u.status, u.role, u.college_id FROM one_time_codes o "
                        "JOIN users u ON u.id=o.user_id WHERE o.id=? AND o.kind IN ('invite','reset') AND o.used_ts IS NULL "
                        "AND o.expires_ts>?", (int(cid) if cid.isdigit() else 0, now)).fetchone()
        if not row or row["status"] == "disabled" or \
                not hmac.compare_digest(row["code_hash"], _sha(f"{row['user_id']}:{secret}")):
            raise HTTPException(400, "This link has expired or was already used. Ask for a new one.")
        if problem := _password_problem(body.password, row["email"] or ""):
            raise HTTPException(422, problem)
        c.execute("BEGIN IMMEDIATE")
        if c.execute("UPDATE one_time_codes SET used_ts=? WHERE id=? AND used_ts IS NULL", (now, row["id"])).rowcount != 1:
            c.execute("ROLLBACK")
            raise HTTPException(400, "This link has expired or was already used. Ask for a new one.")
        c.execute("UPDATE users SET password_hash=?, status='active', failed_logins=0, locked_until=0 WHERE id=?",
                  (hash_password(body.password), row["user_id"]))
        c.execute("UPDATE sessions SET revoked_ts=? WHERE user_id=? AND revoked_ts IS NULL", (now, row["user_id"]))
        tools.audit(c, {"id": row["user_id"], "college_id": row["college_id"], "role": row["role"]},
                    "password_set", row["kind"], 1)
        c.execute("COMMIT")
    return {"ok": True, "area": "staff" if row["role"] == "ops" else "app"}


@router.post("/otp/request")
def otp_request(body: EmailBody):
    """Email a 6-digit sign-in code: for parents and students who'd rather not keep a password. College users only."""
    with db.session() as c:
        u = _user_by_email(c, body.email)
        if u and u["status"] == "active" and u["role"] != "ops" and not _locked(u):
            code = f"{secrets.randbelow(10**6):06d}"
            _new_code(c, u, "otp", OTP_TTL, code)
            mailer.try_send(u["email"], f"Your campus-agent sign-in code: {code}",
                        f"Hi {u['name']},\n\nYour sign-in code is {code}. It works once, for 10 minutes.\n\n"
                        "If you didn't ask for it, ignore this email.")
    return SENT_IF_EXISTS


@router.post("/otp/verify")
def otp_verify(body: OtpBody, request: Request, response: Response):
    now = time.time()
    with db.session() as c:
        u = _user_by_email(c, body.email)
        if _locked(u):
            raise LOCKED
        row = c.execute("SELECT * FROM one_time_codes WHERE user_id=? AND kind='otp' AND used_ts IS NULL AND expires_ts>? "
                        "ORDER BY id DESC LIMIT 1", (u["id"] if u else 0, now)).fetchone()
        if not u or u["status"] != "active" or u["role"] == "ops" or not row or row["attempts"] >= OTP_TRIES:
            _fail(c, u, "email code")
            raise HTTPException(401, "That code is wrong or has expired. Ask for a new one.")
        if not hmac.compare_digest(row["code_hash"], _sha(f"{u['id']}:{body.code}")):
            c.execute("UPDATE one_time_codes SET attempts=attempts+1 WHERE id=?", (row["id"],))
            _fail(c, u, "email code")
            raise HTTPException(401, "That code is wrong or has expired. Ask for a new one.")
        c.execute("UPDATE one_time_codes SET used_ts=? WHERE id=?", (now, row["id"]))
        return start_session(c, u, "app", request, response)


def new_invited(c, name, email, role, college_id, staff_role=None):
    """Insert an 'invited' user and its invite code. -> (id, (to, subject, body)); the caller sends the mail."""
    uid = c.execute("INSERT INTO users(college_id,role,name,email,status,staff_role) VALUES (?,?,?,?,'invited',?)",
                    (college_id, role, name, email, staff_role)).lastrowid
    return uid, invite_mail(c, uid)


def invite_mail(c, uid):
    """A fresh invite code for this user (older ones stop working). -> (to, subject, body)"""
    u = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    secret = secrets.token_urlsafe(32)
    cid = _new_code(c, u, "invite", INVITE_TTL, secret)
    return (u["email"], "You're invited to campus-agent",
            f"Hi {u['name']},\n\nYou've been given a campus-agent account. Set your password here "
            f"(the link works once, for 3 days):\n{_link(u, f'{cid}.{secret}')}")


@router.post("/invite")
def invite(body: InviteBody, user: auth.User):
    """Create an account and email a link to set its password.
    Staff: anyone (only an owner may invite staff). College admin: students, parents and faculty of their own college."""
    if user["role"] == "ops":
        if body.role == "ops" and user["staff_role"] != "owner":
            raise HTTPException(403, "Only an owner can invite staff.")
    elif user["role"] == "admin":
        if body.role not in ("student", "parent", "faculty") or body.college_id not in (None, user["college_id"]):
            raise HTTPException(403, "College admins can invite students, parents and faculty of their own college.")
        body.college_id = user["college_id"]
    else:
        raise HTTPException(403, "forbidden")
    if (body.role == "ops") != (body.college_id is None) or (body.role == "ops") != (body.staff_role is not None):
        raise HTTPException(422, "Staff have a staff role and no college; everyone else has a college and no staff role.")
    with db.session() as c:
        if body.college_id and not c.execute("SELECT 1 FROM colleges WHERE id=?", (body.college_id,)).fetchone():
            raise HTTPException(404, "No such college.")
        if _user_by_email(c, body.email):
            raise HTTPException(409, "An account with this email already exists.")
        uid, msg = new_invited(c, body.name, body.email, body.role, body.college_id, body.staff_role)
        mailer.try_send(*msg)  # non-fatal: the account exists either way
        tools.audit(c, user, "invite", f"user {uid} ({body.role})", 1)
    return {"id": uid}


# ---- demo sign-in: pick any seeded user. DEMO_MODE=1 only ---------------------------------------------------------
class DemoLogin(BaseModel):
    user_id: Annotated[int, Field(ge=1, le=2**31)]


@demo_router.post("/login")
def demo_login(body: DemoLogin, request: Request, response: Response):
    """DEMO: anyone who knows a user id gets in, with no password and no two-factor."""
    with db.session() as c:
        u = c.execute("SELECT * FROM users WHERE id=? AND status='active'", (body.user_id,)).fetchone()
        if not u:
            raise HTTPException(401, "unknown user")
        out = start_session(c, u, _area(u), request, response)
    return {**out, "token": out["access_token"]}


@demo_router.get("/demo-users")
def demo_users():
    with db.session() as c:
        return [dict(r) for r in c.execute(
            "SELECT u.id, u.role, u.name, u.email, COALESCE(c.name,'platform') AS college FROM users u "
            "LEFT JOIN colleges c ON c.id=u.college_id WHERE u.id IN (1,2,3,4,5,8,25,45,54,55,56,57) ORDER BY u.id")]

