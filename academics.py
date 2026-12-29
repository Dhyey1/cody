"""College admin: classes, subjects, timetable. Admin only, own college (foreign ids answer 404). CSV import: dry run, all-or-nothing, upsert, never deletes."""
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, StringConstraints

import db
import tools
from people import CTRL, MAX_ROWS, Admin, ImportBody, csv_reader

router = APIRouter(prefix="/api/academics")
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


class ClassBody(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


@router.get("/classes")
def classes(user: Admin):
    with db.session() as c:
        rows = c.execute("SELECT cl.id, cl.name, count(s.id) AS student_count FROM classes cl LEFT JOIN students s ON s.class_id=cl.id "
                         "WHERE cl.college_id=? GROUP BY cl.id ORDER BY cl.name, cl.id", (user["college_id"],)).fetchall()
    return [dict(r) for r in rows]


@router.post("/classes")
def add_class(body: ClassBody, user: Admin):
    if CTRL.search(body.name):
        raise HTTPException(422, "Control characters are not allowed.")
    with db.session() as c:
        c.execute("BEGIN IMMEDIATE")  # check and insert must not interleave
        if c.execute("SELECT 1 FROM classes WHERE college_id=? AND lower(name)=lower(?)", (user["college_id"], body.name)).fetchone():
            c.execute("ROLLBACK")
            raise HTTPException(409, "A class with this name already exists.")
        cur = c.execute("INSERT INTO classes(college_id,name) VALUES (?,?)", (user["college_id"], body.name))
        tools.audit(c, user, "class_add", f"class {cur.lastrowid}", 1)
        c.execute("COMMIT")
    return {"id": cur.lastrowid}


@router.get("/subjects")
def subjects(user: Admin, class_id: Annotated[int, Query(ge=1, le=2**31)] | None = None):
    cid, args = user["college_id"], [user["college_id"]]
    where = "cl.college_id=?"
    if class_id:
        where += " AND cl.id=?"
        args.append(class_id)
    with db.session() as c:
        if class_id and not c.execute("SELECT 1 FROM classes WHERE id=? AND college_id=?", (class_id, cid)).fetchone():
            raise HTTPException(404, "not found")
        rows = c.execute("SELECT s.id, s.class_id, cl.name AS class_name, s.name, s.faculty_id, u.name AS faculty_name FROM subjects s "
                         f"JOIN classes cl ON cl.id=s.class_id JOIN users u ON u.id=s.faculty_id WHERE {where} "
                         "ORDER BY cl.name, s.name, s.id", args).fetchall()
    return [dict(r) for r in rows]


def _weekday(v):
    v = v.strip().lower()
    if v in tuple("0123456"):
        return int(v)
    return next((i for i, d in enumerate(DAYS) if v in (d, d[:3], d[:4], d[:5])), None)  # Tue/Tues, Thu/Thur/Thurs


@router.post("/import")
def import_csv(body: ImportBody, user: Admin, kind: Literal["subjects", "timetable"], dry_run: bool = True):
    """subjects: class,subject,faculty_email. timetable: class,weekday,slot,subject. Nothing is written unless every row is fine and dry_run=false."""
    cols = ("class", "subject", "faculty_email") if kind == "subjects" else ("class", "weekday", "slot", "subject")
    rows = csv_reader(body.csv, cols)
    cid, out, todo, seen = user["college_id"], [], [], set()
    with db.session() as c:
        c.execute("BEGIN IMMEDIATE")  # lookups and writes see one snapshot; a dry run just rolls back
        try:
            classes = {}  # a name used twice maps to None: ambiguous
            for r in c.execute("SELECT id, name FROM classes WHERE college_id=?", (cid,)):
                k = r["name"].lower()
                classes[k] = None if k in classes else r["id"]
            subj = {(r["class_id"], r["name"].lower()): r["id"] for r in c.execute(
                "SELECT s.id, s.class_id, s.name FROM subjects s JOIN classes cl ON cl.id=s.class_id WHERE cl.college_id=? ORDER BY s.id DESC", (cid,))}
            for i, (line, row) in enumerate(rows):
                if i >= MAX_ROWS:
                    raise HTTPException(422, f"At most {MAX_ROWS} rows per file.")
                cell = {k: (row.get(k) or "").strip() for k in cols}
                err, class_id = None, classes.get(cell["class"].lower())
                if any(CTRL.search(v) for v in cell.values()):
                    err = "Control characters are not allowed."
                elif not class_id:
                    err = "Unknown or ambiguous class."
                elif kind == "subjects":
                    fac = c.execute("SELECT id FROM users WHERE college_id=? AND role='faculty' AND status IN ('active','invited') AND lower(email)=?",
                                    (cid, cell["faculty_email"].lower())).fetchone()
                    if not 0 < len(cell["subject"]) <= 120:
                        err = "Needs a subject name (up to 120 characters)."
                    elif not fac:
                        err = "Faculty email is not an active faculty member of this college."
                    elif (key := (class_id, cell["subject"].lower())) in seen:
                        err = "Duplicate class and subject in this file."
                    else:
                        seen.add(key)
                        todo.append((class_id, cell["subject"], fac["id"], subj.get(key)))
                else:
                    day, sid = _weekday(cell["weekday"]), subj.get((class_id, cell["subject"].lower()))
                    if day is None:
                        err = "Weekday must be 0-6 or Mon..Sun."
                    elif not 0 < len(cell["slot"]) <= 40:
                        err = "Needs a slot (up to 40 characters)."
                    elif not sid:
                        err = "Unknown subject for this class."
                    elif (key := (class_id, day, cell["slot"])) in seen:
                        err = "Duplicate class, weekday and slot in this file."
                    else:
                        seen.add(key)
                        todo.append((*key, sid))
                out.append({"line": line, "ok": err is None, "error": err})
            if not out:
                raise HTTPException(422, "No rows.")
            if len(todo) < len(out):
                c.execute("ROLLBACK")
                return {"rows": out, "created": 0, "updated": 0}
            created = updated = 0
            for t in todo:
                if kind == "subjects":
                    class_id, name, fid, sid = t
                    if sid:
                        c.execute("UPDATE subjects SET faculty_id=? WHERE id=?", (fid, sid))
                        updated += 1
                    else:
                        c.execute("INSERT INTO subjects(class_id,name,faculty_id) VALUES (?,?,?)", (class_id, name, fid))
                        created += 1
                else:
                    if c.execute("SELECT 1 FROM timetable WHERE class_id=? AND weekday=? AND slot=?", t[:3]).fetchone():
                        updated += 1
                    else:
                        created += 1
                    c.execute("INSERT INTO timetable VALUES (?,?,?,?) ON CONFLICT(class_id, weekday, slot) DO UPDATE SET subject_id=excluded.subject_id", t)
            if dry_run:  # same writes, same counts, then undone
                c.execute("ROLLBACK")
                return {"rows": out, "created": created, "updated": updated}
            tools.audit(c, user, f"{kind}_import", f"{created} created, {updated} updated", 1)
            c.execute("COMMIT")
        except BaseException:
            if c.in_transaction:
                c.execute("ROLLBACK")
            raise
    return {"rows": out, "created": created, "updated": updated}
