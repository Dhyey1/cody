"""Internal team: run the platform. Colleges (create with a first admin, rename, suspend, give a plan), plans (named
feature bundles), staff (roles, disable, reset two-step sign-in) and ready-made support replies.

Who: any staff member can look; engineers and owners manage colleges and plans; only owners manage staff; any staff
member keeps the ready-made replies. Every change is audited."""
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import AfterValidator, BaseModel, Field, StringConstraints

import accounts
import auth
import db
import mailer
import permissions
import tools

router = APIRouter(prefix="/api/internal")
Id = Annotated[int, Path(ge=1, le=2**31)]
Staff = Annotated[dict, Depends(auth.staff_user)]
Manager = Annotated[dict, Depends(auth.engineer)]  # engineers and owners


def owner(user: Staff) -> dict:
    if user["staff_role"] != "owner":
        raise HTTPException(403, "Only an owner can manage staff.")
    return user


Owner = Annotated[dict, Depends(owner)]


def _printable(v: str) -> str:
    if any(not ch.isprintable() for ch in v):
        raise ValueError("no control characters")
    return v


def _features(v: list[str]) -> list[str]:
    if unknown := set(v) - set(permissions.FEATURES):
        raise ValueError(f"unknown features: {sorted(unknown)}")
    return sorted(set(v))


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120), AfterValidator(_printable)]
Features = Annotated[list[str], Field(min_length=1, max_length=len(permissions.FEATURES) * 2), AfterValidator(_features)]


# ---- plans -----------------------------------------------------------------------------------------------------
class PlanBody(BaseModel):
    name: Name
    features: Features


class PlanEdit(BaseModel):
    name: Name | None = None
    features: Features | None = None


def _apply_plan(c, college_id: int, plan_id: int):
    """A college's features become exactly the plan's."""
    features = set(c.execute("SELECT features FROM plans WHERE id=?", (plan_id,)).fetchone()["features"])
    for f in permissions.FEATURES:
        permissions.set_college(c, college_id, f, f in features)
    c.execute("UPDATE colleges SET plan_id=? WHERE id=?", (plan_id, college_id))


@router.get("/plans")
def plans(_: Staff):
    with db.session() as c:
        return [dict(r) for r in c.execute(
            "SELECT p.id, p.name, p.features, (SELECT COUNT(*) FROM colleges co WHERE co.plan_id=p.id) AS colleges "
            "FROM plans p ORDER BY cardinality(p.features), p.name")]


@router.post("/plans")
def add_plan(body: PlanBody, user: Manager):
    with db.session() as c:
        if c.execute("SELECT 1 FROM plans WHERE lower(name)=lower(?)", (body.name,)).fetchone():
            raise HTTPException(409, "A plan with this name already exists.")
        pid = c.execute("INSERT INTO plans(name, features) VALUES (?,?)", (body.name, body.features)).lastrowid
        tools.audit(c, user, "plan_add", f"plan {pid} {body.name}: {','.join(body.features)}", 1)
    return {"id": pid}


@router.patch("/plans/{plan_id}")
def edit_plan(plan_id: Id, body: PlanEdit, user: Manager):
    """Renaming is just a name; changing the features re-applies the plan to every college on it."""
    with db.session() as c:
        c.execute("BEGIN IMMEDIATE")
        if not c.execute("SELECT 1 FROM plans WHERE id=?", (plan_id,)).fetchone():
            raise HTTPException(404, "not found")
        if body.name and c.execute("SELECT 1 FROM plans WHERE lower(name)=lower(?) AND id<>?", (body.name, plan_id)).fetchone():
            raise HTTPException(409, "A plan with this name already exists.")
        if body.name:
            c.execute("UPDATE plans SET name=? WHERE id=?", (body.name, plan_id))
        colleges = []
        if body.features is not None:
            c.execute("UPDATE plans SET features=? WHERE id=?", (body.features, plan_id))
            colleges = [r[0] for r in c.execute("SELECT id FROM colleges WHERE plan_id=?", (plan_id,)).fetchall()]
            for cid in colleges:
                _apply_plan(c, cid, plan_id)
        tools.audit(c, user, "plan_edit", f"plan {plan_id}: {body.model_dump(exclude_none=True)}; reapplied to {len(colleges)}", 1)
        c.execute("COMMIT")
    return {"ok": True, "colleges_updated": len(colleges)}


@router.delete("/plans/{plan_id}")
def delete_plan(plan_id: Id, user: Manager):
    with db.session() as c:
        c.execute("BEGIN IMMEDIATE")
        if c.execute("SELECT 1 FROM colleges WHERE plan_id=?", (plan_id,)).fetchone():
            raise HTTPException(409, "Colleges are on this plan. Move them to another plan first.")
        if c.execute("DELETE FROM plans WHERE id=?", (plan_id,)).rowcount != 1:
            raise HTTPException(404, "not found")
        tools.audit(c, user, "plan_delete", f"plan {plan_id}", 1)
        c.execute("COMMIT")
    return {"ok": True}


# ---- colleges --------------------------------------------------------------------------------------------------
class CollegeNew(BaseModel):
    name: Name
    plan_id: Annotated[int, Field(ge=1, le=2**31)]
    admin_name: Name
    admin_email: accounts.Email


class CollegeEdit(BaseModel):
    name: Name | None = None
    status: Literal["active", "suspended"] | None = None
    plan_id: Annotated[int, Field(ge=1, le=2**31)] | None = None


@router.get("/colleges")
def colleges(_: Staff):
    since = time.time() - 7 * 86400
    with db.session() as c:
        rows = c.execute(
            "SELECT co.id, co.name, co.status, co.created_ts, co.ai_enabled, co.plan_id, p.name AS plan, p.features AS plan_features, "
            "ARRAY(SELECT feature FROM college_features cf WHERE cf.college_id=co.id AND cf.enabled=1 ORDER BY feature) AS features, "
            "(SELECT COUNT(*) FROM users u WHERE u.college_id=co.id AND u.role='student') AS students, "
            "(SELECT COUNT(*) FROM users u WHERE u.college_id=co.id AND u.role='faculty') AS faculty, "
            "(SELECT COUNT(*) FROM users u WHERE u.college_id=co.id AND u.role='admin') AS admins, "
            "(SELECT COUNT(*) FROM ai_messages m JOIN ai_conversations cv ON cv.id=m.conversation_id JOIN users u ON u.id=cv.user_id "
            " WHERE u.college_id=co.id AND m.role='user' AND m.ts>?) AS messages_7d "
            "FROM colleges co LEFT JOIN plans p ON p.id=co.plan_id ORDER BY co.name", (since,)).fetchall()
    return [{**{k: r[k] for k in r.keys() if k != "plan_features"},
             "custom": r["plan_id"] is not None and sorted(r["plan_features"]) != sorted(r["features"])} for r in rows]


@router.post("/colleges")
def add_college(body: CollegeNew, user: Manager):
    """A new college on a plan, with its first admin invited by email."""
    with db.session() as c:
        c.execute("BEGIN IMMEDIATE")
        if c.execute("SELECT 1 FROM colleges WHERE lower(name)=lower(?)", (body.name,)).fetchone():
            raise HTTPException(409, "A college with this name already exists.")
        if not c.execute("SELECT 1 FROM plans WHERE id=?", (body.plan_id,)).fetchone():
            raise HTTPException(404, "No such plan.")
        if c.execute("SELECT 1 FROM users WHERE lower(email)=?", (body.admin_email,)).fetchone():
            raise HTTPException(409, "An account with this email already exists.")
        cid = c.execute("INSERT INTO colleges(name) VALUES (?)", (body.name,)).lastrowid
        _apply_plan(c, cid, body.plan_id)
        uid, msg = accounts.new_invited(c, body.admin_name, body.admin_email, "admin", cid)
        tools.audit(c, user, "college_add", f"college {cid} {body.name}, plan {body.plan_id}, admin user {uid}", 1)
        c.execute("COMMIT")
    return {"id": cid, "admin_id": uid, "mail_sent": mailer.try_send(*msg)}


@router.patch("/colleges/{college_id}")
def edit_college(college_id: Id, body: CollegeEdit, user: Manager):
    with db.session() as c:
        c.execute("BEGIN IMMEDIATE")
        if not c.execute("SELECT 1 FROM colleges WHERE id=?", (college_id,)).fetchone():
            raise HTTPException(404, "not found")
        if body.name:
            if c.execute("SELECT 1 FROM colleges WHERE lower(name)=lower(?) AND id<>?", (body.name, college_id)).fetchone():
                raise HTTPException(409, "A college with this name already exists.")
            c.execute("UPDATE colleges SET name=? WHERE id=?", (body.name, college_id))
        if body.plan_id is not None:
            if not c.execute("SELECT 1 FROM plans WHERE id=?", (body.plan_id,)).fetchone():
                raise HTTPException(404, "No such plan.")
            _apply_plan(c, college_id, body.plan_id)
        if body.status:
            c.execute("UPDATE colleges SET status=? WHERE id=?", (body.status, college_id))
            if body.status == "suspended":  # everyone at the college is signed out now, not when their token expires
                c.execute("UPDATE sessions SET revoked_ts=? WHERE revoked_ts IS NULL AND user_id IN "
                          "(SELECT id FROM users WHERE college_id=?)", (time.time(), college_id))
        tools.audit(c, user, "college_edit", f"college {college_id}: {body.model_dump(exclude_none=True)}", 1)
        c.execute("COMMIT")
    return {"ok": True}


# ---- staff -----------------------------------------------------------------------------------------------------
class StaffEdit(BaseModel):
    staff_role: Literal["support", "engineer", "owner"] | None = None
    status: Literal["active", "disabled"] | None = None


@router.get("/staff")
def staff(_: Staff):
    with db.session() as c:
        return [dict(r) for r in c.execute(
            "SELECT id, name, email, staff_role, status, totp_secret IS NOT NULL AS two_step, last_login FROM users "
            "WHERE role='ops' ORDER BY status, name")]


@router.patch("/staff/{user_id}")
def edit_staff(user_id: Id, body: StaffEdit, user: Owner):
    if user_id == user["id"]:
        raise HTTPException(409, "You can't change your own role or status. Ask another owner.")
    with db.session() as c:
        c.execute("BEGIN IMMEDIATE")
        t = c.execute("SELECT staff_role, status FROM users WHERE id=? AND role='ops'", (user_id,)).fetchone()
        if not t:
            raise HTTPException(404, "not found")
        if body.staff_role:
            c.execute("UPDATE users SET staff_role=? WHERE id=?", (body.staff_role, user_id))
        if body.status:
            c.execute("UPDATE users SET status=? WHERE id=?", (body.status, user_id))
            if body.status == "disabled":
                c.execute("UPDATE sessions SET revoked_ts=? WHERE user_id=? AND revoked_ts IS NULL", (time.time(), user_id))
        if not c.execute("SELECT 1 FROM users WHERE role='ops' AND staff_role='owner' AND status='active'").fetchone():
            raise HTTPException(409, "There must always be an active owner.")  # session() rolls back the change
        tools.audit(c, user, "staff_edit", f"user {user_id}: {body.model_dump(exclude_none=True)}", 1)
        c.execute("COMMIT")
    return {"ok": True}


@router.post("/staff/{user_id}/reset-two-step")
def reset_two_step(user_id: Id, user: Owner):
    """For a lost phone: they set up an authenticator again at their next sign-in. Signs them out everywhere."""
    if user_id == user["id"]:
        raise HTTPException(409, "Ask another owner to reset your own two-step sign-in.")
    with db.session() as c:
        if c.execute("UPDATE users SET totp_secret=NULL WHERE id=? AND role='ops'", (user_id,)).rowcount != 1:
            raise HTTPException(404, "not found")
        c.execute("UPDATE sessions SET revoked_ts=? WHERE user_id=? AND revoked_ts IS NULL", (time.time(), user_id))
        tools.audit(c, user, "staff_reset_two_step", f"user {user_id}", 1)
    return {"ok": True}


# ---- ready-made support replies ----------------------------------------------------------------------------------
class Reply(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]
    body: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=2000)]


@router.get("/replies")
def replies(_: Staff):
    with db.session() as c:
        return [dict(r) for r in c.execute("SELECT id, title, body, updated_ts FROM canned_replies ORDER BY title")]


@router.post("/replies")
def add_reply(body: Reply, user: Staff):
    with db.session() as c:
        rid = c.execute("INSERT INTO canned_replies(title, body, created_by, updated_ts) VALUES (?,?,?,?)",
                        (body.title, body.body, user["id"], time.time())).lastrowid
        tools.audit(c, user, "reply_add", f"reply {rid}", 1)
    return {"id": rid}


@router.put("/replies/{reply_id}")
def edit_reply(reply_id: Id, body: Reply, user: Staff):
    with db.session() as c:
        if c.execute("UPDATE canned_replies SET title=?, body=?, updated_ts=? WHERE id=?",
                     (body.title, body.body, time.time(), reply_id)).rowcount != 1:
            raise HTTPException(404, "not found")
        tools.audit(c, user, "reply_edit", f"reply {reply_id}", 1)
    return {"ok": True}


@router.delete("/replies/{reply_id}")
def delete_reply(reply_id: Id, user: Staff):
    with db.session() as c:
        if c.execute("DELETE FROM canned_replies WHERE id=?", (reply_id,)).rowcount != 1:
            raise HTTPException(404, "not found")
        tools.audit(c, user, "reply_delete", f"reply {reply_id}", 1)
    return {"ok": True}
