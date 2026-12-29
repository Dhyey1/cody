"""College admin: subscription. Read-only view of which features the college has; asking for a change raises a ticket on the
platform desk. Admins never change features here (ops does). Admin role only, own college."""
import re
import time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, StringConstraints

import auth
import db
import permissions
import support
import safety
import tools

router = APIRouter(prefix="/api/subscription")
PREFIX = "Feature request: "
MAX_PER_DAY = 5
NOTE_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f﻿؜‎‏  ‪-‮⁦-⁩]")  # people.CTRL minus \t \n \r


def admin(user: auth.User) -> dict:
    if user["role"] != "admin":
        raise HTTPException(403, "forbidden")
    return user


Admin = Annotated[dict, Depends(admin)]


class Req(BaseModel):
    feature: str | None = None
    note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


@router.get("")
def view(user: Admin):
    with db.session() as c:
        on = permissions.college(c, user["college_id"])
        name = c.execute("SELECT name FROM colleges WHERE id=?", (user["college_id"],)).fetchone()["name"]
    return {"college": {"id": user["college_id"], "name": name},
            "features": [{"key": k, "label": v[0], "enabled": k in on} for k, v in permissions.FEATURES.items()]}


@router.post("/request")
def request_change(body: Req, user: Admin):
    if body.feature is not None and body.feature not in permissions.FEATURES:
        raise HTTPException(422, "Unknown feature.")
    shown = safety.output_filter(body.note, 1500)  # what the desk will actually see
    if NOTE_CTRL.search(body.note) or not any(ch.isprintable() and not ch.isspace() for ch in shown):
        raise HTTPException(422, "Write a note with visible text and no control characters.")
    label = permissions.FEATURES[body.feature][0] if body.feature else "general"
    with db.session() as c:
        c.execute("BEGIN IMMEDIATE")
        try:
            if c.execute("SELECT COUNT(*) FROM audit WHERE user_id=? AND action='subscription_request' AND ts>?",
                         (user["id"], time.time() - 86400)).fetchone()[0] >= MAX_PER_DAY:
                raise HTTPException(429, "You've sent enough requests today. Try again tomorrow.")
            try:
                tid = support.create(c, user, "other", PREFIX + label, body.note, platform=True)
            except support.SupportError as e:
                raise HTTPException(e.status, "Too many support requests today. Try again tomorrow." if e.status == 429 else str(e))
            c.execute("UPDATE tickets SET conversation_id=NULL WHERE id=?", (tid,))  # a request needs no chat transcript
            tools.audit(c, user, "subscription_request", f"ticket {tid} feature {body.feature}", 1)
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise
    return {"ticket_id": tid}
