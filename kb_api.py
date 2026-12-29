"""HTTP side of the knowledge base (kb.py): upload, list, edit, re-index, delete, open, and test a question.
College admins manage their own college's documents; internal staff can manage any college's (college_id given).
Anyone may open a cited document only if they could have been shown it: same college, their audience, not expired,
feature on. Every change is audited."""
import hashlib
import time
from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, HTTPException, Path, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, StringConstraints

import auth
import db
import i18n
import kb
import permissions
import tools

router = APIRouter(prefix="/api/kb")
DocId = Annotated[int, Path(ge=1, le=2**31)]
Audience = Literal["all", "students", "parents", "faculty"]
MEDIA = {"pdf": "application/pdf", "txt": "text/plain; charset=utf-8", "md": "text/plain; charset=utf-8",
         "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
FIELDS = ("id, college_id, title, audience, filename, kind, size, status, error, pages, chunks, valid_until, "
          "uploaded_by, created_ts, updated_ts")


def _college(user, college_id: int | None) -> int:
    """Which college this manager may work on: an admin's own; staff must say which."""
    if user["role"] == "admin":
        if college_id not in (None, user["college_id"]):
            raise HTTPException(403, "forbidden")
        with db.session() as c:
            if locked := permissions.lock(c, user, "search_college_docs"):
                raise HTTPException(403, i18n.locked(*locked, user["lang"]))
        return user["college_id"]
    if user["role"] == "ops":
        if not college_id:
            raise HTTPException(422, "college_id is required")
        return college_id
    raise HTTPException(403, "forbidden")


def _doc(c, user, doc_id):
    doc = c.execute("SELECT * FROM kb_docs WHERE id=?", (doc_id,)).fetchone()
    if not doc or (user["role"] != "ops" and doc["college_id"] != user["college_id"]):
        raise HTTPException(404, "not found")
    return doc


def _manage(c, user, doc_id):
    doc = _doc(c, user, doc_id)
    _college(user, doc["college_id"])
    return doc


def _until(text: str | None) -> float | None:
    """'2027-03-31' -> the end of that day; '' -> no expiry."""
    if not text:
        return None
    try:
        return datetime.combine(date.fromisoformat(text), datetime.max.time()).timestamp()
    except ValueError:
        raise HTTPException(422, "valid_until must be a date like 2027-03-31") from None


@router.post("/docs")
async def upload(request: Request, user: auth.User, file: UploadFile = File(...),
                 title: Annotated[str, Form(max_length=200)] = "", audience: Annotated[Audience, Form()] = "all",
                 valid_until: Annotated[str, Form(max_length=10)] = "", college_id: Annotated[int | None, Form()] = None):
    cid = _college(user, college_id)
    if int(request.headers.get("content-length") or 0) > kb.MAX_BYTES + 65536:
        raise HTTPException(413, "That file is over 15 MB.")
    data = await file.read(kb.MAX_BYTES + 1)
    name = (file.filename or "document").replace("\\", "/").rsplit("/", 1)[-1][:200]
    try:
        kind = kb.kind_of(name, data)
    except kb.BadFile as e:
        raise HTTPException(422, str(e)) from None
    sha = hashlib.sha256(data).hexdigest()
    now, until = time.time(), _until(valid_until)
    with db.session() as c:
        if not c.execute("SELECT 1 FROM colleges WHERE id=?", (cid,)).fetchone():
            raise HTTPException(404, "No such college.")
        if same := c.execute("SELECT title FROM kb_docs WHERE college_id=? AND sha256=?", (cid, sha)).fetchone():
            raise HTTPException(409, f"This file is already uploaded as “{same['title']}”.")
        doc_id = c.execute(
            "INSERT INTO kb_docs(college_id,title,audience,filename,kind,size,sha256,valid_until,uploaded_by,created_ts,updated_ts) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (cid, title.strip() or name.rsplit(".", 1)[0], audience, name, kind, len(data), sha, until, user["id"], now, now)).lastrowid
        doc = c.execute("SELECT * FROM kb_docs WHERE id=?", (doc_id,)).fetchone()
        path = kb.path_of(doc)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        except OSError:
            c.execute("DELETE FROM kb_docs WHERE id=?", (doc_id,))
            raise HTTPException(500, "Couldn't store the file.") from None
        tools.audit(c, user, "kb_upload", f"doc {doc_id} college {cid} ({kind}, {len(data)} bytes, {audience})", 1)
    kb.enqueue(doc_id)
    return {"id": doc_id, "status": "queued"}


@router.get("/docs")
def docs(user: auth.User, college_id: int | None = None):
    cid = _college(user, college_id)
    with db.session() as c:
        return [dict(r) for r in c.execute(f"SELECT {FIELDS} FROM kb_docs WHERE college_id=? ORDER BY created_ts DESC", (cid,))]


class DocEdit(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)] | None = None
    audience: Audience | None = None
    valid_until: Annotated[str, StringConstraints(max_length=10)] | None = None  # '' clears it


@router.patch("/docs/{doc_id}")
def edit(doc_id: DocId, body: DocEdit, user: auth.User):
    with db.session() as c:
        _manage(c, user, doc_id)
        changes = body.model_dump(exclude_none=True)
        if "valid_until" in changes:
            changes["valid_until"] = _until(changes["valid_until"])
        for k, v in changes.items():
            c.execute(f"UPDATE kb_docs SET {k}=?, updated_ts=? WHERE id=?", (v, time.time(), doc_id))
        tools.audit(c, user, "kb_edit", f"doc {doc_id}: {sorted(changes)}", 1)
        return dict(c.execute(f"SELECT {FIELDS} FROM kb_docs WHERE id=?", (doc_id,)).fetchone())


@router.delete("/docs/{doc_id}")
def remove(doc_id: DocId, user: auth.User):
    with db.session() as c:
        doc = _manage(c, user, doc_id)
        c.execute("BEGIN IMMEDIATE")
        kb.delete(c, doc)
        tools.audit(c, user, "kb_delete", f"doc {doc_id} “{doc['title']}”", 1)
        c.execute("COMMIT")
    return {"ok": True}


@router.post("/docs/{doc_id}/reindex")
def reindex(doc_id: DocId, user: auth.User):
    with db.session() as c:
        _manage(c, user, doc_id)
        c.execute("UPDATE kb_docs SET status='queued', error=NULL, updated_ts=? WHERE id=?", (time.time(), doc_id))
    kb.enqueue(doc_id)
    return {"ok": True}


@router.get("/docs/{doc_id}/file")
def open_file(doc_id: DocId, user: auth.User):
    """The original file, inline. Managers always; anyone else only if the assistant could have shown it to them."""
    with db.session() as c:
        doc = _doc(c, user, doc_id)
        manager = user["role"] == "ops" or user["role"] == "admin"
        if not manager and (doc["audience"] not in kb.AUDIENCE_FOR.get(user["role"], ()) or doc["status"] != "ready"
                            or (doc["valid_until"] and doc["valid_until"] < time.time())
                            or permissions.lock(c, user, "search_college_docs")):
            raise HTTPException(404, "not found")
    path = kb.path_of(doc)
    if not path.is_file():
        raise HTTPException(404, "not found")
    return FileResponse(path, media_type=MEDIA[doc["kind"]], filename=doc["filename"], content_disposition_type="inline")


class TestQuestion(BaseModel):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=300)]
    college_id: Annotated[int, Field(ge=1, le=2**31)] | None = None
    as_role: Literal["student", "parent", "faculty", "admin"] = "admin"


@router.post("/test")
def test(body: TestQuestion, user: auth.User):
    """What the assistant would find for this question, as a given role would see it. No model, no answer."""
    cid = _college(user, body.college_id)
    with db.session() as c:
        hits = kb.search(c, {"role": body.as_role, "college_id": cid}, body.query)
    return [{k: v for k, v in h.items() if k != "chunk_id"} for h in hits]
