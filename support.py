"""Support desk. Owns who can see and change a ticket.

  requester   the student/parent/faculty/admin who raised it: sees public messages, can reply and close it
  assignee    a faculty member, for data corrections in a subject they teach: sees the thread, replies, resolves
  ops         platform support staff: every ticket, internal notes, the chat that led to it (that read is audited)

open -> waiting_on_user (staff replied) -> open (requester replied) -> resolved (either side; a reply reopens it)
"""
import time

import safety
import tools

CATEGORIES = ("how_to", "login_account", "data_correction", "bug", "other")
STATUSES = ("open", "waiting_on_user", "resolved")
LABEL = {"how_to": "How-to", "login_account": "Login / account", "data_correction": "Data correction",
         "bug": "App problem", "other": "Other"}


class SupportError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def route(conn, user, category, subject_id):
    """-> assignee faculty id for a data correction in a subject of the requester's own college, else None (desk)."""
    if category != "data_correction" or subject_id is None:
        return None
    row = conn.execute("SELECT s.faculty_id FROM subjects s JOIN classes c ON c.id=s.class_id WHERE s.id=? AND c.college_id=?",
                       (subject_id, user["college_id"])).fetchone()
    return row["faculty_id"] if row else None


DAILY_TICKETS = 10


def create(conn, user, category, summary, details="", subject_id=None, conversation_id=None, platform=False):
    if user["role"] == "ops" or category not in CATEGORIES:
        raise SupportError(400, "invalid ticket")
    if conn.execute("SELECT COUNT(*) FROM tickets WHERE user_id=? AND created_ts>?",
                    (user["id"], time.time() - 86400)).fetchone()[0] >= DAILY_TICKETS:
        raise SupportError(429, "You've raised many requests today. Reply on an open one instead.")
    summary = safety.output_filter(summary, 150) or LABEL[category]
    details = safety.output_filter(details or summary, 1500)
    now = time.time()
    if conversation_id is None:  # ponytail: tickets drafted by the assistant link the user's latest chat
        row = conn.execute("SELECT id FROM ai_conversations WHERE user_id=? ORDER BY id DESC LIMIT 1", (user["id"],)).fetchone()
        conversation_id = row["id"] if row else None
    tid = conn.execute(
        "INSERT INTO tickets(college_id,user_id,category,summary,subject_id,assignee_id,conversation_id,created_ts,updated_ts,platform) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)", (user["college_id"], user["id"], category, summary, subject_id,
                                         route(conn, user, category, subject_id), conversation_id, now, now, int(platform))).lastrowid
    conn.execute("INSERT INTO ticket_messages(ticket_id,author_id,staff,body,ts) VALUES (?,?,0,?,?)", (tid, user["id"], details, now))
    return tid


def _staff(user, t):
    if user["role"] == "ops":
        return True
    if t["platform"]:  # platform tickets: ops only
        return False
    if t["user_id"] == user["id"]:  # the requester is never staff on their own ticket
        return False
    return (user["role"] == "faculty" and t["assignee_id"] == user["id"]) or         (user["role"] == "admin" and t["college_id"] == user["college_id"])


def get(conn, user, ticket_id):
    t = conn.execute("SELECT * FROM tickets WHERE id=?", (ticket_id,)).fetchone()
    if not t or not (t["user_id"] == user["id"] or _staff(user, t)):
        raise SupportError(404, "not found")  # someone else's ticket looks exactly like a missing one
    return t


def listing(conn, user, status=None, ticket_id=None):
    sql = ("SELECT t.*, u.name AS requester, u.role AS requester_role, c.name AS college, s.name AS subject, "
           "(SELECT MAX(ts) FROM ticket_messages m WHERE m.ticket_id=t.id AND m.staff=1 AND m.internal=0) AS last_staff_ts "
           "FROM tickets t JOIN users u ON u.id=t.user_id JOIN colleges c ON c.id=t.college_id "
           "LEFT JOIN subjects s ON s.id=t.subject_id WHERE ")
    if user["role"] == "ops":
        where, params = "1=1", []
    elif user["role"] == "faculty":
        where, params = "(t.user_id=? OR (t.assignee_id=? AND t.platform=0))", [user["id"], user["id"]]
    elif user["role"] == "admin":
        where, params = "(t.user_id=? OR (t.college_id=? AND t.platform=0))", [user["id"], user["college_id"]]
    else:
        where, params = "t.user_id=?", [user["id"]]
    if status in STATUSES:
        where, params = where + " AND t.status=?", params + [status]
    if ticket_id is not None:
        where, params = where + " AND t.id=?", params + [ticket_id]
    rows = conn.execute(sql + where + " ORDER BY t.status='resolved', t.updated_ts DESC LIMIT 100", params).fetchall()
    return [{"id": r["id"], "category": r["category"], "category_label": LABEL[r["category"]], "summary": r["summary"],
             "status": r["status"], "requester": r["requester"], "requester_role": r["requester_role"],
             "college": r["college"], "college_id": r["college_id"], "subject": r["subject"], "mine": r["user_id"] == user["id"],
             "assignee_id": r["assignee_id"], "assigned_to_me": r["assignee_id"] == user["id"], "desk": r["assignee_id"] is None,
             "created_ts": r["created_ts"], "updated_ts": r["updated_ts"], "first_response_ts": r["first_response_ts"],
             "overdue": r["status"] == "open" and r["first_response_ts"] is None and time.time() - r["created_ts"] > 86400,
             "unread": r["user_id"] == user["id"] and (r["last_staff_ts"] or 0) > r["requester_seen_ts"]} for r in rows]


def detail(conn, user, ticket_id):
    t = get(conn, user, ticket_id)
    staff = _staff(user, t)
    msgs = conn.execute("SELECT m.body, m.staff, m.internal, m.ts, u.name AS author FROM ticket_messages m "
                        "JOIN users u ON u.id=m.author_id WHERE m.ticket_id=? AND (?=1 OR m.internal=0) ORDER BY m.id",
                        (t["id"], int(staff))).fetchall()
    if t["user_id"] == user["id"]:
        conn.execute("UPDATE tickets SET requester_seen_ts=? WHERE id=?", (time.time(), t["id"]))
    out = {"ticket": listing(conn, user, ticket_id=t["id"])[0],
           "messages": [dict(m) for m in msgs], "can_note": staff, "transcript": None, "assignees": []}
    if user["role"] in ("ops", "admin") and staff and not t["platform"]:
        out["assignees"] = [dict(r) for r in conn.execute(
            "SELECT id, name FROM users WHERE role='faculty' AND college_id=? ORDER BY name", (t["college_id"],))]
    if user["role"] == "ops" and t["conversation_id"]:  # only the desk sees the chat, and that read is audited
        out["transcript"] = [dict(r) for r in conn.execute(
            "SELECT role, content, ts FROM ai_messages WHERE conversation_id=? ORDER BY id", (t["conversation_id"],))]
    return out


def reply(conn, user, ticket_id, body, internal=False):
    t = get(conn, user, ticket_id)
    staff = _staff(user, t)
    if internal and not staff:
        raise SupportError(403, "only support staff can add internal notes")
    body = safety.output_filter(body, 2000) if staff else safety.redact(body.strip())[:2000]
    if not body:
        raise SupportError(400, "empty message")
    now = time.time()
    conn.execute("INSERT INTO ticket_messages(ticket_id,author_id,staff,internal,body,ts) VALUES (?,?,?,?,?,?)",
                 (t["id"], user["id"], int(staff), int(internal), body, now))
    if internal:
        conn.execute("UPDATE tickets SET updated_ts=? WHERE id=?", (now, t["id"]))
    elif staff:
        conn.execute("UPDATE tickets SET status='waiting_on_user', updated_ts=?, first_response_ts=COALESCE(first_response_ts, ?) "
                     "WHERE id=?", (now, now, t["id"]))
    else:
        conn.execute("UPDATE tickets SET status='open', updated_ts=? WHERE id=?", (now, t["id"]))


def set_status(conn, user, ticket_id, status):
    t = get(conn, user, ticket_id)
    if status not in STATUSES or (not _staff(user, t) and status != "resolved"):
        raise SupportError(403, "not allowed")
    conn.execute("UPDATE tickets SET status=?, updated_ts=? WHERE id=?", (status, time.time(), t["id"]))


def assign(conn, user, ticket_id, assignee_id):
    t = get(conn, user, ticket_id)
    if user["role"] not in ("ops", "admin") or not _staff(user, t):
        raise SupportError(403, "not allowed")
    if assignee_id is not None and t["platform"]:
        raise SupportError(400, "platform tickets stay on the support desk")
    if assignee_id is not None and not conn.execute("SELECT 1 FROM users WHERE id=? AND role='faculty' AND college_id=?",
                                                    (assignee_id, t["college_id"])).fetchone():
        raise SupportError(400, "assignee must be faculty of the ticket's college")
    conn.execute("UPDATE tickets SET assignee_id=?, updated_ts=? WHERE id=?", (assignee_id, time.time(), t["id"]))
    tools.audit(conn, user, "ticket_assign", f"ticket {t['id']} -> {assignee_id}", 1)


def metrics(conn, since):
    """Desk health for the ops console."""
    rows = conn.execute("SELECT status, created_ts, first_response_ts FROM tickets").fetchall()
    waits = sorted(r["first_response_ts"] - r["created_ts"] for r in rows if r["first_response_ts"] and r["created_ts"] >= since)
    chats = conn.execute("SELECT COUNT(*) FROM ai_conversations WHERE created_ts>=?", (since,)).fetchone()[0]
    new = sum(r["created_ts"] >= since for r in rows)
    # chats that never turned into a request; requests raised without a chat must not count against this
    alone = conn.execute("SELECT COUNT(*) FROM ai_conversations c WHERE c.created_ts>=? AND NOT EXISTS "
                         "(SELECT 1 FROM tickets t WHERE t.conversation_id=c.id)", (since,)).fetchone()[0]
    return {"open": sum(r["status"] == "open" for r in rows), "waiting_on_user": sum(r["status"] == "waiting_on_user" for r in rows),
            "new_7d": new, "median_first_response_min": round(waits[len(waits) // 2] / 60, 1) if waits else None,
            "solved_without_a_person_pct": round(100 * alone / chats, 1) if chats else None}
