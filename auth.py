"""Who is calling. Every request carries a short-lived access JWT (HS256) in `Authorization: Bearer ...`.

The token names a user (`sub`), the sign-in session it belongs to (`sid`) and the area it was issued for (`aud`:
"app" for college users, "staff" for the internal team). Role, college and status are read from the database on every
request, and the session must still be live, so signing out or disabling an account takes effect at once.
Sessions, passwords, codes and two-factor live in accounts.py."""
import hashlib
import os
import secrets
import time
from typing import Annotated

import jwt
from fastapi import Depends, Header, HTTPException

import db

KEY = hashlib.sha256((os.environ.get("APP_SECRET") or secrets.token_hex(32)).encode()).digest()  # random: tokens die on restart
ISSUER = "campus-agent"
MAX_LEN = 2048
AREAS = ("app", "staff")


def issue(sub: str, audience: str, ttl: int, **claims) -> str:
    now = int(time.time())
    return jwt.encode({"sub": sub, "aud": audience, "iss": ISSUER, "iat": now, "exp": now + ttl, **claims},
                      KEY, algorithm="HS256")


def claims(token: str | None, audience: str | list[str]) -> dict | None:
    """-> the verified claims, or None for anything missing, malformed, forged, expired or meant for another audience."""
    if not token or len(token) > MAX_LEN:
        return None
    try:
        out = jwt.decode(token, KEY, algorithms=["HS256"], audience=audience, issuer=ISSUER,
                         options={"require": ["sub", "aud", "iss", "iat", "exp"]})
    except jwt.PyJWTError:
        return None
    return out if isinstance(out["sub"], str) else None


def verify(token: str | None, audience: str) -> str | None:
    c = claims(token, audience)
    return c["sub"] if c else None


def tenant_of(authorization: str | None) -> int | None:
    """The college a valid app token names (current_user then checks it against the database), else None."""
    c = claims(_bearer(authorization), "app")
    return c["cid"] if c and isinstance(c.get("cid"), int) and not isinstance(c.get("cid"), bool) else None


def _bearer(authorization: str | None) -> str | None:
    if authorization and authorization[:7].lower() == "bearer ":
        return authorization[7:].strip()
    return None


def current_user(authorization: Annotated[str | None, Header()] = None) -> dict:
    """Identity from the JWT; role, college and status from the database; the session must still be live.
    Never from the request body or the model."""
    c = claims(_bearer(authorization), list(AREAS))
    sub, sid = (c or {}).get("sub", ""), (c or {}).get("sid")
    if c and sub.isascii() and sub.isdigit() and len(sub) <= 10 and isinstance(sid, str):
        with db.session() as conn:
            row = conn.execute(
                "SELECT u.id, u.role, u.college_id, u.name, u.lang, u.email, u.staff_role FROM users u "
                "JOIN sessions s ON s.user_id=u.id LEFT JOIN colleges co ON co.id=u.college_id "
                "WHERE u.id=? AND s.id=? AND s.area=? AND s.revoked_ts IS NULL AND s.expires_ts>? AND u.status='active' "
                "AND (co.id IS NULL OR co.status='active')", (int(sub), sid, c["aud"], time.time())).fetchone()
        # a staff token only ever belongs to a staff account, an app token only to a college account, and the college
        # it names (which the database's row-level security uses) is the account's real one
        if row and (row["role"] == "ops") == (c["aud"] == "staff") and c.get("cid") == row["college_id"]:
            return {**dict(row), "sid": sid}
    raise HTTPException(401, "invalid or expired token")


User = Annotated[dict, Depends(current_user)]


def college_user(user: User) -> dict:
    if user["role"] == "ops":
        raise HTTPException(403, "staff accounts don't use the assistant")
    return user


def staff_user(user: User) -> dict:
    """Anyone on the internal team: support desk, permissions."""
    if user["role"] != "ops":
        raise HTTPException(403, "forbidden")
    return user


def engineer(user: Annotated[dict, Depends(staff_user)]) -> dict:
    """The platform console: model settings, jobs, logs. Engineers and owners only."""
    if user["staff_role"] not in ("engineer", "owner"):
        raise HTTPException(403, "the platform console needs an engineer or owner account")
    return user
