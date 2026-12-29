"""College admin: people. List, invite (one or CSV with dry run), change role/status, verify parent-child links.
Admin role only, always scoped to the admin's own college (another college's ids answer 404). Every write is audited."""
import csv
import io
import re
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, Field, StringConstraints, TypeAdapter, ValidationError

import accounts
import auth
import db
import mailer
import tools

router = APIRouter(prefix="/api/people")
Id = Annotated[int, Path(ge=1, le=2**31)]
Role = Literal["student", "parent", "faculty"]  # policy: this API never mints or promotes an admin
MAX_ROWS = 500
RESEND_GAP = 60  # seconds between invite mails to the same person
CTRL = re.compile(r"[\x00-\x1f\x7f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]")  # control and bidi/line-separator chars
_email = TypeAdapter(accounts.Email)
_name = TypeAdapter(Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)])


def admin(user: auth.User) -> dict:
    if user["role"] != "admin":
        raise HTTPException(403, "forbidden")
    return user


Admin = Annotated[dict, Depends(admin)]


def _send(msgs) -> list:
    """Send after the commit; a mail failure must not undo or hide the accounts. -> addresses that failed"""
    return [m[0] for m in msgs if not mailer.try_send(*m)]


def _check(c, cid, name, email, role, class_id, roll, seen):
    """-> (http status, message) for the first problem, else None. Names/rolls are stored as plain text, never as markup."""
    if CTRL.search(name) or CTRL.search(roll or ""):
        return 422, "Control characters are not allowed."
    if role == "student":
        if not class_id or not c.execute("SELECT 1 FROM classes WHERE id=? AND college_id=?", (class_id, cid)).fetchone():
            return 422, "A student needs a class of this college."
        if not roll or len(roll) > 40:
            return 422, "A student needs a roll number (up to 40 characters)."
    if email in seen or accounts._user_by_email(c, email):
        return 409, "An account with this email already exists."
    seen.add(email)


def _create(c, cid, name, email, role, class_id, roll):
    uid, msg = accounts.new_invited(c, name, email, role, cid)
    if role == "student":
        c.execute("INSERT INTO students(user_id,class_id,roll) VALUES (?,?,?)", (uid, class_id, roll))
    return uid, msg


@router.get("")
def people(user: Admin, role: Role | None = None, status: Literal["invited", "active", "disabled"] | None = None,
           q: Annotated[str, Query(max_length=100)] = ""):
    where, args = ["u.college_id=?", "u.role!='ops'"], [user["college_id"]]
    for col, val in (("u.role", role), ("u.status", status)):
        if val:
            where.append(f"{col}=?")
            args.append(val)
    if q := q.strip():
        like = "%" + re.sub(r"([%_\\])", r"\\\1", q) + "%"
        where.append("(u.name ILIKE ? ESCAPE '\\' OR u.email ILIKE ? ESCAPE '\\')")  # any case, as people type
        args += [like, like]
    with db.session() as c:
        rows = c.execute("SELECT u.id, u.name, u.email, u.role, u.status, cl.name AS class_name, s.roll FROM users u "
                         "LEFT JOIN students s ON s.user_id=u.id LEFT JOIN classes cl ON cl.id=s.class_id "
                         f"WHERE {' AND '.join(where)} ORDER BY u.name, u.id LIMIT 201", args).fetchall()
    return {"items": [dict(r) for r in rows[:200]], "truncated": len(rows) > 200}


class InviteBody(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    email: accounts.Email
    role: Role
    class_id: Annotated[int, Field(ge=1, le=2**31)] | None = None
    roll: Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)] | None = None


@router.post("/invite")
def invite(body: InviteBody, user: Admin):
    with db.session() as c:
        if err := _check(c, user["college_id"], body.name, body.email, body.role, body.class_id, body.roll, set()):
            raise HTTPException(*err)
        try:
            c.execute("BEGIN")
            uid, msg = _create(c, user["college_id"], body.name, body.email, body.role, body.class_id, body.roll)
            tools.audit(c, user, "people_invite", f"user {uid} ({body.role})", 1)
            c.execute("COMMIT")
        except db.IntegrityError:  # lost a race for the same email
            c.execute("ROLLBACK")
            raise HTTPException(409, "An account with this email already exists.")
    return {"id": uid, "mail_failed": _send([msg])}


class ImportBody(BaseModel):
    csv: Annotated[str, StringConstraints(max_length=256 * 1024)]


def csv_reader(text, need):
    """-> [(line, row dict)]; a malformed or oversized field is a 422, not a 500."""
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))  # Excel adds a BOM
    try:
        reader.fieldnames = [f.strip().lower() for f in reader.fieldnames or []]
        if not set(need) <= set(reader.fieldnames):
            raise HTTPException(422, f"The first line must be a header with at least {','.join(need)}.")
        return [(reader.line_num, row) for row in reader]
    except csv.Error:
        raise HTTPException(422, "The file is not valid CSV.")


@router.post("/import")
def import_csv(body: ImportBody, user: Admin, dry_run: bool = True):
    """Header: name,email,role,class,roll. Nothing is written unless every row is fine (and dry_run=false)."""
    rows = csv_reader(body.csv, ("name", "email", "role"))
    cid, out, todo, seen = user["college_id"], [], [], set()
    with db.session() as c:
        classes = {}  # a name used twice maps to None: ambiguous, so rows naming it are refused
        for r in c.execute("SELECT id, name FROM classes WHERE college_id=?", (cid,)):
            k = r["name"].lower()
            classes[k] = None if k in classes else r["id"]
        for i, (line, row) in enumerate(rows):
            if i >= MAX_ROWS:
                raise HTTPException(422, f"At most {MAX_ROWS} rows per file.")
            cell = {k: (row.get(k) or "").strip() for k in ("name", "email", "role", "class", "roll")}
            role, err = cell["role"].lower(), None
            try:
                name, email = _name.validate_python(cell["name"]), _email.validate_python(cell["email"])
            except ValidationError:
                err = "Needs a name (up to 120 characters) and a valid email."
            else:
                if role not in Role.__args__:
                    err = "Role must be student, parent or faculty."
                elif role == "student" and not classes.get(cell["class"].lower()):
                    err = "Unknown or ambiguous class."
                elif e := _check(c, cid, name, email, role, classes.get(cell["class"].lower()), cell["roll"], seen):
                    err = e[1]
            out.append({"line": line, "ok": err is None, "error": err})
            if not err:
                todo.append((name, email, role, classes.get(cell["class"].lower()), cell["roll"]))
        if not out:
            raise HTTPException(422, "No rows.")
        if dry_run or len(todo) < len(out):
            return {"rows": out, "created": 0}
        mails = []
        try:
            c.execute("BEGIN")
            for t in todo:
                mails.append(_create(c, cid, *t)[1])
            tools.audit(c, user, "people_import", f"{len(todo)} people", 1)
            c.execute("COMMIT")
        except db.IntegrityError:
            c.execute("ROLLBACK")
            raise HTTPException(409, "An email in the file was just taken. Nothing was imported; try again.")
    return {"rows": out, "created": len(todo), "mail_failed": _send(mails)}


class PatchBody(BaseModel):
    role: Role | None = None
    status: Literal["active", "disabled"] | None = None


@router.patch("/{uid}")
def patch(uid: Id, body: PatchBody, user: Admin):
    if body.role is None and body.status is None:
        raise HTTPException(422, "Nothing to change.")
    with db.session() as c:
        c.execute("BEGIN IMMEDIATE")  # the admin-count check and the write must not interleave with another admin's
        t = c.execute("SELECT * FROM users WHERE id=? AND college_id=? AND role!='ops'", (uid, user["college_id"])).fetchone()
        if not t:
            raise HTTPException(404, "not found")
        role, status = body.role or t["role"], body.status or t["status"]
        if "student" in (role, t["role"]) and role != t["role"]:
            raise HTTPException(422, "A student's role can't be changed.")
        if status == "active" and t["status"] == "invited":
            raise HTTPException(409, "This person hasn't accepted the invite yet.")
        if uid == user["id"] and (role != t["role"] or status != t["status"]):
            raise HTTPException(409, "You can't disable or demote yourself.")
        if status == "active" and t["status"] == "disabled" and not t["password_hash"]:
            status = "invited"  # never set a password: back to the invite, not past it
        loses_admin = t["role"] == "admin" and t["status"] == "active" and (role != "admin" or status != "active")
        if loses_admin and not c.execute("SELECT 1 FROM users WHERE college_id=? AND role='admin' AND status='active' AND id!=?",
                                         (user["college_id"], uid)).fetchone():
            raise HTTPException(409, "That is the last active admin.")
        c.execute("UPDATE users SET role=?, status=? WHERE id=?", (role, status, uid))
        if status == "disabled":
            c.execute("UPDATE sessions SET revoked_ts=? WHERE user_id=? AND revoked_ts IS NULL", (time.time(), uid))
        tools.audit(c, user, "people_update", f"user {uid}: role {t['role']}->{role}, status {t['status']}->{status}", 1)
        c.execute("COMMIT")
    return {"ok": True}


@router.post("/{uid}/resend")
def resend(uid: Id, user: Admin):
    """A fresh invite link for someone who hasn't set a password yet."""
    with db.session() as c:
        c.execute("BEGIN IMMEDIATE")
        try:
            if not c.execute("SELECT 1 FROM users WHERE id=? AND college_id=? AND status='invited'", (uid, user["college_id"])).fetchone():
                raise HTTPException(404, "not found")
            if c.execute("SELECT 1 FROM one_time_codes WHERE user_id=? AND kind='invite' AND used_ts IS NULL AND created_ts>?",
                         (uid, time.time() - RESEND_GAP)).fetchone():
                raise HTTPException(429, "An invite was sent a moment ago. Try again in a minute.")
            msg = accounts.invite_mail(c, uid)
            tools.audit(c, user, "people_resend", f"user {uid}", 1)
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise
    return {"ok": True, "mail_failed": _send([msg])}


@router.get("/links")
def links(user: Admin):
    """student_id is students.id, the key parent_child uses."""
    with db.session() as c:
        rows = c.execute("SELECT pc.parent_id, p.name AS parent_name, pc.student_id, su.name AS student_name, s.roll, "
                         "pc.verified FROM parent_child pc JOIN users p ON p.id=pc.parent_id "
                         "JOIN students s ON s.id=pc.student_id JOIN users su ON su.id=s.user_id "
                         "WHERE p.college_id=? AND su.college_id=? ORDER BY p.name, su.name", (user["college_id"],) * 2).fetchall()
    return [{**dict(r), "verified": bool(r["verified"])} for r in rows]


class LinkBody(BaseModel):
    verified: bool


@router.post("/links/{parent_id}/{student_id}")
def set_link(parent_id: Id, student_id: Id, body: LinkBody, user: Admin):
    """Verify or unverify a link; creates the link if the admin is joining a parent to a child."""
    cid = user["college_id"]
    with db.session() as c:
        if not c.execute("SELECT 1 FROM users WHERE id=? AND college_id=? AND role='parent'", (parent_id, cid)).fetchone() or \
           not c.execute("SELECT 1 FROM students s JOIN users u ON u.id=s.user_id WHERE s.id=? AND u.college_id=?",
                         (student_id, cid)).fetchone():
            raise HTTPException(404, "not found")
        c.execute("INSERT INTO parent_child VALUES (?,?,?) ON CONFLICT(parent_id, student_id) DO UPDATE SET verified=excluded.verified",
                  (parent_id, student_id, int(body.verified)))
        tools.audit(c, user, "people_link", f"parent {parent_id} student {student_id} verified={body.verified}", 1)
    return {"ok": True}
