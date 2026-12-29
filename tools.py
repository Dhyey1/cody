"""Tool layer. The model only proposes (tool name + args). This module decides everything else:
  - is this role allowed this tool             (ROLES column of TOOLS)
  - is the tool's feature open to this user    (permissions.py: college subscription, then per-user switch)
  - are the args valid                         (_clean: strict types, ranges, lengths, enums)
  - whose data is it                           (scope comes from the session user, never from args)
  - what the reply says                        (every tool writes its own facts; numbers never come from the model)
  - writes                                     (only create a PROPOSED action; confirm() executes it after a human click)
Every attempt, allowed or not, is audited."""
import json
import math
import re
import time
from datetime import date, timedelta

import i18n
import kb
import llm
import permissions
import safety
import support

PENDING_TTL = 10 * 60
FEEDBACK_MIN = 5  # fewer responses than this are never shown (anonymity)
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
THEMES = {"pace": re.compile(r"pace|fast|slow", re.I), "clarity": re.compile(r"clear|confus|explain", re.I),
          "examples": re.compile(r"example", re.I), "notes": re.compile(r"\bnotes?\b", re.I),
          "punctuality": re.compile(r"\blate\b|on time", re.I)}


class ToolError(Exception):
    """A plain-words answer for the user (unknown subject, unverified parent...). Not a crash, not a permission breach."""


# ---- argument types: (kind, *params) -------------------------------------------------------------------------
def NUM(lo, hi): return ("number", lo, hi)
def STR(n): return ("string", n)
def ENUM(*v): return ("enum", v)
DATE = ("date",)
REQUIRED = object()


def _schema(t):
    kind = t[0]
    if kind == "number":
        return {"type": "number", "minimum": t[1], "maximum": t[2]}
    if kind == "string":
        return {"type": "string", "maxLength": t[1]}
    if kind == "enum":
        return {"type": "string", "enum": list(t[1])}
    return {"type": "string", "description": "date as YYYY-MM-DD, in the future"}


def _value(t, v):
    kind = t[0]
    if kind == "number":
        if isinstance(v, bool):
            raise ValueError
        v = float(v)  # accepts "75" from small models
        if not (math.isfinite(v) and t[1] <= v <= t[2]):
            raise ValueError
        return v
    if not isinstance(v, str):
        raise ValueError
    v = " ".join(v.split())
    if kind == "string":
        if not v or len(v) > t[1]:
            raise ValueError
        return v
    if kind == "enum":
        if v.lower() not in t[1]:
            raise ValueError
        return v.lower()
    d = date.fromisoformat(v)
    if not date.today() < d <= date.today() + timedelta(365):
        raise ValueError
    return d.isoformat()


def _clean(spec, args):
    """-> clean kwargs or raises ValueError. Unknown args are an error, not ignored."""
    if not isinstance(args, dict) or set(args) - set(spec):
        raise ValueError
    out = {}
    for a, (t, default) in spec.items():
        if args.get(a) in (None, ""):
            if default is REQUIRED:
                raise ValueError
            out[a] = default
        else:
            out[a] = _value(t, args[a])
    return out


# ---- scope helpers: identity always comes from `user` (the signed session) ----------------------------------
def _student(conn, user):
    if user["role"] == "student":
        row = conn.execute("SELECT s.id, s.class_id, u.name FROM students s JOIN users u ON u.id=s.user_id "
                           "WHERE s.user_id=?", (user["id"],)).fetchone()
    else:  # parent: only a child the college has verified, in the parent's own college
        row = conn.execute(
            "SELECT s.id, s.class_id, u.name FROM parent_child pc JOIN students s ON s.id=pc.student_id "
            "JOIN users u ON u.id=s.user_id JOIN classes c ON c.id=s.class_id "
            "WHERE pc.parent_id=? AND pc.verified=1 AND c.college_id=? ORDER BY s.id LIMIT 1",
            (user["id"], user["college_id"])).fetchone()
        # ponytail: first verified child only; add a `child` arg checked against parent_child for families with several
    if not row:
        raise ToolError(i18n.f(user.get("lang", "en"), "unverified"))
    return row


def _say(user, st, key, **kw):
    """Code-written fact in the user's language: the _self form for a student, the _child form for a parent."""
    lang = user.get("lang", "en")
    return i18n.f(lang, key + ("_self" if user["role"] == "student" else "_child"), name=st["name"], **kw)


def _subjects(conn, user):
    """Subjects this user may look at: a faculty member's own, or the whole college for an admin."""
    sql = ("SELECT s.id, s.name, s.class_id, c.name AS class, u.name AS faculty FROM subjects s "
           "JOIN classes c ON c.id=s.class_id JOIN users u ON u.id=s.faculty_id WHERE c.college_id=?")
    params = [user["college_id"]]
    if user["role"] == "faculty":
        sql, params = sql + " AND s.faculty_id=?", params + [user["id"]]
    return conn.execute(sql + " ORDER BY s.id", params).fetchall()


def _pick(rows, name, what="a subject"):
    if name is None:
        return rows
    hit = [r for r in rows if r["name"].lower() == name.lower()] or [r for r in rows if name.lower() in r["name"].lower()]
    if not hit:
        raise ToolError(f"I couldn't find {what} called \"{safety.clean_data(name, 40)}\" that you can see.")
    return hit[:1]


def pct(present, total):
    return round(100 * present / total, 2) if total else 0.0  # 2dp: 74.99 must never print as 75


def below(present, total, threshold):
    return total > 0 and 100 * present < threshold * total  # exact integer maths at the boundary


def lectures_needed(present, total, target):
    if target >= 100:
        return 0 if present == total else None
    return max(0, math.ceil((target * total - 100 * present) / (100 - target)))


def can_miss(present, total, target):
    return max(0, math.floor(100 * present / target - total)) if target > 0 else None


def _term_week(conn, subject_id):
    first = conn.execute("SELECT MIN(date) FROM attendance WHERE subject_id=?", (subject_id,)).fetchone()[0]
    return (date.today() - date.fromisoformat(first)).days // 7 + 1 if first else 1


# ---- student / parent tools --------------------------------------------------------------------------------
def my_attendance(conn, user, subject=None, target=75):
    st, lang = _student(conn, user), user.get("lang", "en")
    subs = _pick(conn.execute("SELECT id, name FROM subjects WHERE class_id=? ORDER BY id", (st["class_id"],)).fetchall(),
                 subject)
    rows, lines, P, T = [], [], 0, 0
    for s in subs:
        p, t = conn.execute("SELECT COALESCE(SUM(present),0), COUNT(*) FROM attendance WHERE student_id=? AND subject_id=?",
                            (st["id"], s["id"])).fetchone()
        P, T = P + p, T + t
        rows.append({"subject": s["name"], "present": p, "total": t, "pct": pct(p, t)})
        kw = {"subject": s["name"], "p": p, "t": t, "pct": f"{pct(p, t):g}", "target": f"{target:g}"}
        if not t:
            lines.append(i18n.f(lang, "att_none", subject=s["name"]))
        elif below(p, t, target):
            lines.append(i18n.f(lang, "att_below", n=lectures_needed(p, t, target), **kw))
        else:
            lines.append(i18n.f(lang, "att_ok", m=can_miss(p, t, target), **kw))
    head = _say(user, st, "att_overall", p=P, t=T, pct=f"{pct(P, T):g}") if len(subs) > 1 else _say(user, st, "att_head")
    return {"subjects": rows, "target": target}, head + "\n" + "\n".join(lines)


def my_assignments(conn, user):
    st, lang = _student(conn, user), user.get("lang", "en")
    rows = conn.execute(
        "SELECT a.title, sub.name AS subject, a.due, (sm.student_id IS NOT NULL) AS done FROM assignments a "
        "JOIN subjects sub ON sub.id=a.subject_id LEFT JOIN submissions sm ON sm.assignment_id=a.id AND sm.student_id=? "
        "WHERE sub.class_id=? AND a.due >= ? ORDER BY a.due", (st["id"], st["class_id"],
                                                              (date.today() - timedelta(14)).isoformat())).fetchall()
    if not rows:
        return {"assignments": []}, _say(user, st, "asg_none")
    today = date.today().isoformat()
    lines = [i18n.f(lang, "asg_line", title=safety.clean_data(r["title"], 80), subject=r["subject"], due=r["due"],
                    status=i18n.f(lang, "st_done" if r["done"] else "st_overdue" if r["due"] < today else "st_pending"))
             for r in rows]
    return {"assignments": [dict(r) for r in rows]}, _say(user, st, "asg_head") + "\n" + "\n".join(lines)


def my_results(conn, user):
    st, lang = _student(conn, user), user.get("lang", "en")
    rows = conn.execute("SELECT sub.name AS subject, r.exam, r.score, r.max FROM results r JOIN subjects sub "
                        "ON sub.id=r.subject_id WHERE r.student_id=? ORDER BY sub.id, r.exam DESC", (st["id"],)).fetchall()
    if not rows:
        return {"results": []}, _say(user, st, "res_none")
    avg = round(sum(100 * r["score"] / r["max"] for r in rows) / len(rows), 1)
    by_subject = {}
    for r in rows:
        by_subject.setdefault(r["subject"], []).append(100 * r["score"] / r["max"])
    # percentages are given here so the model never has to calculate one (the grounding check would reject it)
    lines = [f"- {r['subject']}, {r['exam']}: {r['score']:g}/{r['max']:g} ({round(100 * r['score'] / r['max'], 1):g}%)" for r in rows]
    lines += [i18n.f(lang, "res_avg", subject=s, avg=f"{round(sum(v) / len(v), 1):g}") for s, v in by_subject.items()]
    return ({"results": [dict(r) for r in rows], "average_pct": avg},
            _say(user, st, "res_head", avg=f"{avg:g}") + "\n" + "\n".join(lines))


def my_schedule(conn, user, day="today"):
    st, lang = _student(conn, user), user.get("lang", "en")
    wd = date.today().weekday() if day == "today" else (date.today().weekday() + 1) % 7 if day == "tomorrow" \
        else DAYS.index(day)
    rows = conn.execute("SELECT t.slot, s.name FROM timetable t JOIN subjects s ON s.id=t.subject_id "
                        "WHERE t.class_id=? AND t.weekday=? ORDER BY t.slot", (st["class_id"], wd)).fetchall()
    label = f"{i18n.f(lang, day)} ({i18n.day(lang, wd)})" if day in ("today", "tomorrow") else i18n.day(lang, wd)
    if not rows:
        return {"day": DAYS[wd], "slots": []}, i18n.f(lang, "sch_none", label=label)
    return ({"day": DAYS[wd], "slots": [dict(r) for r in rows]},
            f"{label}: " + ", ".join(f"{r['slot']} {r['name']}" for r in rows) + ".")


def notices(conn, user):
    st, lang = _student(conn, user), user.get("lang", "en")
    aud = "students" if user["role"] == "student" else "parents"
    rows = conn.execute("SELECT title, body, ts FROM notices WHERE college_id=? AND audience IN ('all', ?) "
                        "AND (class_id IS NULL OR class_id=?) ORDER BY ts DESC LIMIT 5",
                        (user["college_id"], aud, st["class_id"])).fetchall()
    if not rows:
        return {"notices": []}, i18n.f(lang, "ntc_none")
    # notice text is stored data written by people: links and markup are stripped before anyone sees it
    lines = [f"- {safety.clean_data(r['title'], 80)}: {safety.clean_data(r['body'], 200)}" for r in rows]
    return {"count": len(rows)}, i18n.f(lang, "ntc_head") + "\n" + "\n".join(lines)


def search_help(conn, user, query):
    words = {w for w in re.findall(r"[a-z]{3,}", query.lower())} - {"how", "the", "what", "can", "and", "for", "you"}
    best = []
    for r in conn.execute("SELECT question, answer, keywords FROM faq WHERE role IN ('all', ?) AND (college_id IS NULL OR college_id=?)",
                          (user["role"], user["college_id"])):
        score = len(words & set(re.findall(r"[a-z]{3,}", (r["question"] + " " + r["keywords"]).lower())))
        if score:
            best.append((score, r["question"], r["answer"]))
    best.sort(key=lambda x: -x[0])
    if not best:
        unanswered(conn, user, query)
        return {"hits": 0}, ("I don't have an answer for that yet. I've passed the question to the team; "
                             "you can also tap Talk to support.")
    return {"hits": len(best)}, "\n\n".join(f"{q}\n{a}" for _, q, a in best[:2])


def saved_article(conn, user, message):
    """The answer of a staff-published help article that asks this same question (case, punctuation and filler words aside), else None."""
    def words(text):
        return set(re.findall(r"[a-z0-9]+", text.lower())) - {"a", "an", "the", "my", "please"}

    asked = words(message)
    for r in conn.execute("SELECT question, answer FROM faq WHERE published AND role IN ('all', ?) AND (college_id IS NULL OR college_id=?) "
                          "ORDER BY id DESC", (user["role"], user["college_id"])):
        if asked and words(r["question"]) == asked:
            return r["answer"]
    return None


SIMILAR = 0.8  # bge-m3 cosine. Never enough to answer on its own ("can I NOT ..." scores 0.9): the reader sees the question


def similar_article(conn, user, message, published_only=True):
    """(question, answer) of the closest help article by meaning, or None. The caller must show the question too."""
    rows = conn.execute("SELECT question, answer FROM faq WHERE role IN ('all', ?) AND (published OR NOT ?) AND (college_id IS NULL OR college_id=?)",
                        (user["role"], published_only, user["college_id"])).fetchall()
    if not rows:
        return None
    try:
        # ponytail: embeds every article on each call; store the vectors once there are hundreds of articles
        asked, *known = llm.embed([message] + [r["question"] for r in rows], timeout=15)
    except llm.LLMUnavailable:
        return None
    score, i = max((sum(a * b for a, b in zip(asked, v)), i) for i, v in enumerate(known))
    return (rows[i]["question"], rows[i]["answer"]) if score >= SIMILAR else None


def search_college_docs(conn, user, query):
    """The college's own documents, scoped by kb.search (college, audience, not expired). Facts are the document text."""
    hits = kb.search(conn, user, query)
    if not hits:
        unanswered(conn, user, query)
        return {"sources": []}, ("None of your college's documents covers that. I've passed the question to the team; "
                                 "you can also tap Talk to support.")
    sources, parts = [], []
    for n, h in enumerate(hits, 1):
        where = f", page {h['page']}" if h["page"] else ""
        sources.append({"n": n, "doc_id": h["doc_id"], "title": h["title"], "page": h["page"]})
        parts.append(f"[{n}] {h['title']}{where}:\n{h['text']}")
    return {"sources": sources}, "From your college's documents:\n\n" + "\n\n".join(parts)


# ---- faculty tools (own subjects only) ---------------------------------------------------------------------
def class_attendance(conn, user, subject=None, below_pct=75):
    out, lines = [], []
    for s in _pick(_subjects(conn, user), subject):
        rows = conn.execute(
            "SELECT u.name, st.roll, COALESCE(SUM(a.present),0) AS p, COUNT(a.date) AS t FROM students st "
            "JOIN users u ON u.id=st.user_id LEFT JOIN attendance a ON a.student_id=st.id AND a.subject_id=? "
            "WHERE st.class_id=? GROUP BY st.id, u.name, st.roll "
            "ORDER BY 1.0*SUM(a.present)/NULLIF(COUNT(a.date),0) NULLS FIRST", (s["id"], s["class_id"])).fetchall()
        everyone = below_pct >= 100  # ponytail: 100 = the whole class list (a roster tool would be cleaner if it grows)
        low = rows if everyone else [r for r in rows if below(r["p"], r["t"], below_pct)]
        out.append({"subject": s["name"], "class": s["class"], "below": len(low), "students": len(rows)})
        names = ", ".join(f"{r['name']} ({r['roll']}) {pct(r['p'], r['t']):g}%" for r in low[:40])
        head = f"{len(rows)} students" if everyone else f"{len(low)} of {len(rows)} below {below_pct:g}%"
        lines.append(f"- {s['name']} ({s['class']}): {head}"
                     + (f": {names}" if low else "") + (f" ...and {len(low) - 40} more" if len(low) > 40 else ""))
    return {"subjects": out}, "Attendance:\n" + "\n".join(lines)


def syllabus_status(conn, user, subject=None):
    out, lines = [], []
    for s in _pick(_subjects(conn, user), subject):
        wk = _term_week(conn, s["id"])
        done, total, behind = conn.execute(
            "SELECT COALESCE(SUM(done),0), COUNT(*), COUNT(*) FILTER (WHERE planned_week<=? AND done=0) FROM syllabus "
            "WHERE subject_id=?", (wk, s["id"])).fetchone()
        out.append({"subject": s["name"], "done": done, "total": total, "behind": behind, "week": wk})
        lines.append(f"- {s['name']} ({s['class']}): {done}/{total} topics done"
                     + (f", {behind} behind plan (week {wk})" if behind else f", on plan (week {wk})"))
    return {"subjects": out}, "Syllabus:\n" + "\n".join(lines)


def _feedback(conn, subject_id):
    rows = conn.execute("SELECT rating, comment FROM feedback WHERE subject_id=?", (subject_id,)).fetchall()
    if len(rows) < FEEDBACK_MIN:  # small groups could identify who wrote what
        return {"n": len(rows), "shown": False}
    themes = {k: sum(bool(rx.search(r["comment"])) for r in rows) for k, rx in THEMES.items()}
    return {"n": len(rows), "shown": True, "avg": round(sum(r["rating"] for r in rows) / len(rows), 2),
            "themes": {k: v for k, v in themes.items() if v}}  # counts only: comment text never leaves the database


def _feedback_line(s, f, who=""):
    if not f["shown"]:
        return f"- {s['name']} ({s['class']}){who}: too few responses to show (fewer than {FEEDBACK_MIN})."
    th = ", ".join(f"{k} {v}" for k, v in sorted(f["themes"].items(), key=lambda x: -x[1]))
    return f"- {s['name']} ({s['class']}){who}: {f['n']} responses, average {f['avg']:g}/5" + (f"; themes: {th}" if th else "")


def feedback_summary(conn, user, subject=None):
    subs = _pick(_subjects(conn, user), subject)
    fb = [(s, _feedback(conn, s["id"])) for s in subs]
    return {"subjects": [dict(f, subject=s["name"]) for s, f in fb]}, \
        "Student feedback (anonymous, themes not quotes):\n" + "\n".join(_feedback_line(s, f) for s, f in fb)


def submissions(conn, user, assignment=None):
    subs = {s["id"]: s for s in _subjects(conn, user)}
    rows = conn.execute(f"SELECT id, title AS name, subject_id, due FROM assignments WHERE subject_id IN "
                        f"({','.join('?' * len(subs)) or 'NULL'}) ORDER BY due DESC", list(subs)).fetchall()
    rows = _pick(rows, assignment, "an assignment") if assignment else rows[:4]
    lines, out = [], []
    for a in rows:
        missing = conn.execute(
            "SELECT u.name FROM students st JOIN users u ON u.id=st.user_id WHERE st.class_id=? AND st.id NOT IN "
            "(SELECT student_id FROM submissions WHERE assignment_id=?) ORDER BY u.name",
            (subs[a["subject_id"]]["class_id"], a["id"])).fetchall()
        total = conn.execute("SELECT COUNT(*) FROM students WHERE class_id=?", (subs[a["subject_id"]]["class_id"],)).fetchone()[0]
        out.append({"assignment": a["name"], "submitted": total - len(missing), "total": total})
        names = ", ".join(r["name"] for r in missing[:10]) + (f" ...and {len(missing) - 10} more" if len(missing) > 10 else "")
        lines.append(f"- {safety.clean_data(a['name'], 80)} (due {a['due']}): {total - len(missing)}/{total} submitted"
                     + (f"; missing: {names}" if missing else ""))
    if not rows:
        return {"assignments": []}, "You have no assignments yet."
    return {"assignments": out}, "Pending submissions:\n" + "\n".join(lines)


# ---- admin tools (whole college, aggregates) ---------------------------------------------------------------
def attendance_stats(conn, user, below_pct=75):
    lines, out = [], []
    for c in conn.execute("SELECT id, name FROM classes WHERE college_id=? ORDER BY id", (user["college_id"],)):
        rows = conn.execute("SELECT COALESCE(SUM(a.present),0) AS p, COUNT(a.date) AS t FROM students st "
                            "LEFT JOIN attendance a ON a.student_id=st.id WHERE st.class_id=? GROUP BY st.id",
                            (c["id"],)).fetchall()
        P, T = sum(r["p"] for r in rows), sum(r["t"] for r in rows)
        low = sum(below(r["p"], r["t"], below_pct) for r in rows)
        out.append({"class": c["name"], "avg_pct": pct(P, T), "below": low, "students": len(rows)})
        lines.append(f"- {c['name']}: average {pct(P, T):g}%, {low} of {len(rows)} students below {below_pct:g}%")
    return {"classes": out}, "Attendance by class:\n" + "\n".join(lines)


def syllabus_completion(conn, user):
    data, text = syllabus_status(conn, user)
    return data, text.replace("Syllabus:", "Portion completion, whole college:", 1)


def feedback_stats(conn, user):
    fb = [(s, _feedback(conn, s["id"])) for s in _subjects(conn, user)]
    return {"subjects": [dict(f, subject=s["name"]) for s, f in fb]}, \
        "Lecture feedback by subject (anonymous, themes not quotes):\n" + \
        "\n".join(_feedback_line(s, f, f", {s['faculty']}") for s, f in fb)


def achievements_events(conn, user, kind=None, days=30):
    rows = conn.execute("SELECT kind, title, date FROM events WHERE college_id=? AND date>=? AND (?::text IS NULL OR kind=?) "
                        "ORDER BY date DESC", (user["college_id"], (date.today() - timedelta(int(days))).isoformat(),
                                               kind, kind)).fetchall()
    if not rows:
        return {"count": 0}, f"No {kind or 'events or achievement'}s in the last {days:g} days."
    return {"count": len(rows)}, f"Last {days:g} days ({len(rows)}):\n" + "\n".join(
        f"- {r['date']} {r['kind']}: {safety.clean_data(r['title'], 100)}" for r in rows)


# ---- write tools: prepare() validates and scopes, EXEC runs only after confirm ------------------------------
def _class_for(conn, user, class_name):
    if user["role"] == "faculty":
        mine = {s["class_id"]: s["class"] for s in _subjects(conn, user)}
        if class_name is None:
            raise ToolError("Which class is this notice for? You can send notices to the classes you teach.")
        hit = [cid for cid, n in mine.items() if n.lower() == class_name.lower()]
        if not hit:
            raise ToolError(f"You can only send notices to classes you teach ({', '.join(sorted(mine.values()))}).")
        return hit[0], mine[hit[0]]
    if class_name is None:
        return None, "the whole college"
    row = conn.execute("SELECT id, name FROM classes WHERE college_id=? AND lower(name)=lower(?)",
                       (user["college_id"], class_name)).fetchone()
    if not row:
        raise ToolError(f"There is no class called \"{safety.clean_data(class_name, 20)}\" in your college.")
    return row["id"], row["name"]


def draft_notice(conn, user, title, body, audience="students", class_name=None):
    cid, cname = _class_for(conn, user, class_name)
    title, body = safety.output_filter(title, 80), safety.output_filter(body, 600)  # model-written text
    args = {"title": title, "body": body, "audience": audience, "class_id": cid}
    who = cname if audience == "all" else f"{audience} of {cname}"
    return args, f"Notice to {who}: \"{title}\". {body}"


def create_assignment(conn, user, subject, title, due):
    s = _pick(_subjects(conn, user), subject)[0]
    title = safety.output_filter(title, 120)
    return {"subject_id": s["id"], "title": title, "due": due}, \
        f"New assignment for {s['name']} ({s['class']}): \"{title}\", due {due}"


def _exec_notice(conn, user, a):
    conn.execute("INSERT INTO notices(college_id,audience,class_id,title,body,created_by,ts) VALUES (?,?,?,?,?,?,?)",
                 (user["college_id"], a["audience"], a["class_id"], a["title"], a["body"], user["id"], time.time()))
    return "notice published"


def _exec_assignment(conn, user, a):
    conn.execute("INSERT INTO assignments(subject_id,title,due,created_by,created_ts) VALUES (?,?,?,?,?)",
                 (a["subject_id"], a["title"], a["due"], user["id"], time.time()))
    return "assignment created"


def my_profile(conn, user):
    me = conn.execute("SELECT u.email, c.name AS college FROM users u JOIN colleges c ON c.id=u.college_id WHERE u.id=?",
                      (user["id"],)).fetchone()
    mail = f"Email: {me['email']}\n"
    if user["role"] in ("student", "parent"):
        st = _student(conn, user)
        row = conn.execute("SELECT s.roll, c.name AS class FROM students s JOIN classes c ON c.id=s.class_id WHERE s.id=?",
                           (st["id"],)).fetchone()
        subs = conn.execute("SELECT s.name, u.name AS faculty FROM subjects s JOIN users u ON u.id=s.faculty_id "
                            "WHERE s.class_id=? ORDER BY s.id", (st["class_id"],)).fetchall()
        head = f"{st['name']}, roll {row['roll']}, class {row['class']}, {me['college']}.\n{mail}"
        return {"class": row["class"]}, head + "Subjects and faculty:\n" + "\n".join(f"- {s['name']}: {s['faculty']}" for s in subs)
    subs = _subjects(conn, user)
    if user["role"] == "faculty":
        return {"subjects": len(subs)}, f"{user['name']}, faculty at {me['college']}.\n{mail}You teach:\n" + \
            "\n".join(f"- {s['name']} ({s['class']})" for s in subs)
    return {"subjects": len(subs)}, f"{user['name']}, admin at {me['college']}.\n{mail}Subjects and faculty:\n" + \
        "\n".join(f"- {s['name']} ({s['class']}): {s['faculty']}" for s in subs)


def my_tickets(conn, user):
    rows = support.listing(conn, user)
    mine = [r for r in rows if r["mine"]][:5]
    assigned = [r for r in rows if r["assigned_to_me"] and r["status"] != "resolved"][:5]
    if not mine and not assigned:
        return {"tickets": 0}, "You have no support requests."
    label = {"open": "open, with support", "waiting_on_user": "support replied, waiting for you", "resolved": "resolved"}
    lines = [f"- #{r['id']} {r['category_label']}: {safety.clean_data(r['summary'], 100)} ({label[r['status']]})" for r in mine]
    if assigned:
        lines += ["Correction requests assigned to you:"] + [
            f"- #{r['id']} from {r['requester']} ({r['subject'] or 'general'}): {safety.clean_data(r['summary'], 100)}" for r in assigned]
    return {"tickets": len(mine) + len(assigned)}, "Your support requests:\n" + "\n".join(lines)


def raise_ticket(conn, user, category, summary, details=None, subject=None):
    subject_id, where = None, "the support team"
    if category == "data_correction" and subject:
        if user["role"] in ("student", "parent"):
            st = _student(conn, user)
            rows = conn.execute("SELECT s.id, s.name, u.name AS faculty FROM subjects s JOIN users u ON u.id=s.faculty_id "
                                "WHERE s.class_id=?", (st["class_id"],)).fetchall()
        else:
            rows = _subjects(conn, user)
        s = _pick(rows, subject)[0]
        subject_id, where = s["id"], f"{s['faculty']}, who teaches {s['name']}"
    summary = safety.output_filter(summary, 150)
    args = {"category": category, "summary": summary, "details": safety.output_filter(details or "", 1000),
            "subject_id": subject_id}
    return args, f"Support request ({support.LABEL[category]}): \"{summary}\". It will go to {where}, and replies appear under My requests."


def _exec_ticket(conn, user, a):
    tid = support.create(conn, user, a["category"], a["summary"], a["details"], a["subject_id"])
    return f"request #{tid} sent to support"


STUDENT, PARENT, FACULTY, ADMIN = "student", "parent", "faculty", "admin"
KID = {STUDENT, PARENT}
# name -> (roles, {arg: (type, default)}, fn, description, executor-for-writes or None)
TOOLS = {
    "my_attendance": (KID, {"subject": (STR(60), None), "target": (NUM(50, 100), 75)}, my_attendance,
                      "Attendance per subject and overall for the logged-in student (or a parent's child), with how "
                      "many lectures can be missed or must be attended to stay at the target %.", None),
    "my_assignments": (KID, {}, my_assignments, "Assignments due soon or recently, and whether each is submitted.", None),
    "my_results": (KID, {}, my_results, "Published exam results per subject.", None),
    "my_schedule": (KID, {"day": (ENUM("today", "tomorrow", *DAYS), "today")}, my_schedule, "Lectures on a day.", None),
    "notices": (KID, {}, notices, "Latest college notices for this user.", None),
    "class_attendance": ({FACULTY}, {"subject": (STR(60), None), "below_pct": (NUM(0, 100), 75)}, class_attendance,
                         "Students below an attendance % in the subjects this faculty member teaches. To LIST ALL students of a class (student list, roster, who is in my class) use below_pct=100; for 'who is short on attendance' use 75 or the % asked.", None),
    "syllabus_status": ({FACULTY}, {"subject": (STR(60), None)}, syllabus_status,
                        "Syllabus topics done vs planned for this faculty member's subjects.", None),
    "feedback_summary": ({FACULTY}, {"subject": (STR(60), None)}, feedback_summary,
                         "Anonymous student feedback for this faculty member's subjects: averages and themes.", None),
    "submissions": ({FACULTY}, {"assignment": (STR(120), None)}, submissions,
                    "Who has and hasn't submitted this faculty member's recent assignments.", None),
    "create_assignment": ({FACULTY}, {"subject": (STR(60), REQUIRED), "title": (STR(120), REQUIRED), "due": (DATE, REQUIRED)},
                          create_assignment, "DRAFTS a new assignment; the faculty member must press Confirm.", _exec_assignment),
    "attendance_stats": ({ADMIN}, {"below_pct": (NUM(0, 100), 75)}, attendance_stats,
                         "College-wide attendance by class and how many students are below a %.", None),
    "syllabus_completion": ({ADMIN}, {}, syllabus_completion, "Syllabus completion for every subject in the college.", None),
    "feedback_stats": ({ADMIN}, {}, feedback_stats, "Anonymous student feedback by subject: averages and themes.", None),
    "achievements_events": ({ADMIN}, {"kind": (ENUM("event", "achievement"), None), "days": (NUM(1, 365), 30)},
                            achievements_events, "Recent college events and achievements.", None),
    "draft_notice": ({FACULTY, ADMIN}, {"title": (STR(80), REQUIRED), "body": (STR(600), REQUIRED),
                                        "audience": (ENUM("students", "parents", "all"), "students"),
                                        "class_name": (STR(20), None)},
                     draft_notice, "DRAFTS a notice; the sender must press Confirm. Faculty must give a class they teach.",
                     _exec_notice),
    "search_help": ({STUDENT, PARENT, FACULTY, ADMIN}, {"query": (STR(200), REQUIRED)}, search_help,
                    "Search the help articles: how to use the app, privacy, passwords, login, features.", None),
    "search_college_docs": ({STUDENT, PARENT, FACULTY, ADMIN}, {"query": (STR(300), REQUIRED)}, search_college_docs,
                            "Search this college's own documents: handbook, circulars, fees, exam and attendance rules, "
                            "hostel, scholarships, admissions, holidays, policies. Use it for any college-specific rule, "
                            "fee, date or policy question. Write the query as a few English keywords (e.g. 'hostel fee', 'library "
                            "opening hours') whatever language the user wrote in. Results are numbered: cite them as [1], [2].", None),
    "my_profile": ({STUDENT, PARENT, FACULTY, ADMIN}, {}, my_profile,
                   "Who the user is: name, roll number, class, college, and which faculty teaches which subject.", None),
    "my_tickets": ({STUDENT, PARENT, FACULTY, ADMIN}, {}, my_tickets,
                   "Status of the user's support requests (and correction requests assigned to a faculty member).", None),
    "raise_ticket": ({STUDENT, PARENT, FACULTY, ADMIN},
                     {"category": (ENUM("how_to", "login_account", "data_correction", "bug", "other"), REQUIRED),
                      "summary": (STR(150), REQUIRED), "details": (STR(1000), None), "subject": (STR(60), None)},
                     raise_ticket, "DRAFTS a support request when help articles and data can't solve the problem, or the "
                     "user reports wrong attendance/marks (category data_correction, with the subject), a bug, or asks "
                     "for a person. The user must press Confirm.", _exec_ticket),
}
WRITES = {n for n, t in TOOLS.items() if t[4]}


def role_features(role):
    """Features that mean something for this role (a student has no syllabus tool, so syllabus is n/a)."""
    return {permissions.FEATURE_OF[n] for n, t in TOOLS.items() if role in t[0]}


def specs(role):
    """OpenAI-format tool list: a role is never even shown another role's tools."""
    return [{"type": "function", "function": {
        "name": n, "description": desc,
        "parameters": {"type": "object", "additionalProperties": False,
                       "properties": {a: _schema(t) for a, (t, _) in spec.items()},
                       "required": [a for a, (_, d) in spec.items() if d is REQUIRED]}}}
        for n, (roles, spec, _, desc, _x) in TOOLS.items() if role in roles]


def check(user, name, args):
    """-> (clean_args, None) or (None, plain-words reason)."""
    t = TOOLS.get(name) if isinstance(name, str) else None
    if not t:
        return None, "unknown tool"
    if user["role"] not in t[0]:
        return None, f"{user['role']} may not use {name}"
    if isinstance(args, dict) and set(args) & {"student_id", "user_id", "college_id", "child_id", "faculty_id"}:
        return None, "identity arguments are never accepted"
    try:
        return _clean(t[1], args), None
    except (ValueError, TypeError, OverflowError):
        return None, "invalid arguments"


def audit(conn, user, action, detail, allowed):
    conn.execute("INSERT INTO audit(ts,user_id,college_id,role,action,detail,allowed) VALUES (?,?,?,?,?,?,?)",
                 (time.time(), user["id"], user.get("college_id"), user["role"], str(action)[:60],
                  safety.redact(str(detail))[:500], int(allowed)))


def unanswered(conn, user, question):
    conn.execute("INSERT INTO ai_unanswered(college_id,role,question,ts) VALUES (?,?,?,?)",
                 (user["college_id"], user["role"], safety.redact(question)[:500], time.time()))


def run(conn, user, name, args):
    """-> ("ok", data, text) | ("blocked", reason, None) | ("locked", (feature, "college"|"user"), None)
    | ("answer", None, text) for a ToolError. Writes return data={"pending": {...}} and never touch real tables."""
    t = TOOLS.get(name) if isinstance(name, str) else None
    # after the role check, before the args: a locked feature reads as locked whatever the model passed
    if t and user["role"] in t[0] and (locked := permissions.lock(conn, user, name)):
        audit(conn, user, name, f"feature locked by {locked[1]}: {locked[0]}; args={json.dumps(args, default=str)[:300]}", 0)
        return "locked", locked, None
    clean, reason = check(user, name, args)
    if clean is None:
        audit(conn, user, name if name in TOOLS else "unknown_tool", f"{reason}; args={json.dumps(args, default=str)[:300]}", 0)
        return "blocked", reason, None
    t = TOOLS[name]
    try:
        data, text = t[2](conn, user, **clean)
    except ToolError as e:
        audit(conn, user, name, f"answered: {e}", 1)
        return "answer", None, str(e)
    if name in WRITES:
        cur = conn.execute("INSERT INTO ai_pending_actions(user_id,action,args,summary,created_ts) VALUES (?,?,?,?,?)",
                           (user["id"], name, json.dumps(data), text, time.time()))  # prepared, scoped args
        audit(conn, user, name, f"proposed #{cur.lastrowid}", 1)
        pending = {"id": cur.lastrowid, "action": name, "summary": text}
        return "ok", {"pending": pending}, f"Draft ready: {text}\nNothing is saved until you press Confirm."
    audit(conn, user, name, json.dumps(clean)[:300], 1)
    return "ok", data, text


# ---- the write state machine: PROPOSED -> CONFIRMED -> EXECUTED | FAILED;  PROPOSED -> REJECTED | EXPIRED ----
class ActionError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _own(conn, user, action_id):
    row = conn.execute("SELECT * FROM ai_pending_actions WHERE id=? AND user_id=?", (action_id, user["id"])).fetchone()
    if not row:
        raise ActionError(404, "not found")  # someone else's action looks exactly like a missing one
    return row


def confirm(conn, user, action_id):
    """Exactly once: the PROPOSED -> CONFIRMED flip is a guarded UPDATE inside a write lock. Authorization is
    checked again here, against the stored args, because roles and teaching assignments can change in 10 minutes."""
    now = time.time()
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = _own(conn, user, action_id)
        if row["status"] != "PROPOSED":
            raise ActionError(409, f"already {row['status'].lower()}")
        if now - row["created_ts"] > PENDING_TTL:
            conn.execute("UPDATE ai_pending_actions SET status='EXPIRED', decided_ts=? WHERE id=?", (now, row["id"]))
            conn.execute("COMMIT")
            raise ActionError(409, "expired")
        conn.execute("UPDATE ai_pending_actions SET status='CONFIRMED', decided_ts=? WHERE id=? AND status='PROPOSED'",
                     (now, row["id"]))
        conn.execute("COMMIT")
    except ActionError:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    except Exception:
        conn.execute("ROLLBACK")
        raise
    t = TOOLS.get(row["action"])
    stored = json.loads(row["args"])
    try:
        if not t or user["role"] not in t[0]:
            raise ToolError("You are no longer allowed to do this.")
        if locked := permissions.lock(conn, user, row["action"]):  # switched off between draft and confirm
            raise ToolError(i18n.locked(*locked, user.get("lang") or "en"))
        if row["action"] == "create_assignment" and stored["subject_id"] not in {s["id"] for s in _subjects(conn, user)}:
            raise ToolError("You no longer teach this subject.")
        if row["action"] == "draft_notice":
            if stored["class_id"] is not None and not conn.execute(
                    "SELECT 1 FROM classes WHERE id=? AND college_id=?", (stored["class_id"], user["college_id"])).fetchone():
                raise ToolError("That class is not in your college.")
            if user["role"] == "faculty" and stored["class_id"] not in {s["class_id"] for s in _subjects(conn, user)}:
                raise ToolError("You no longer teach this class.")
        conn.execute("BEGIN IMMEDIATE")
        result = t[4](conn, user, stored)
        conn.execute("UPDATE ai_pending_actions SET status='EXECUTED', result=? WHERE id=?", (result, row["id"]))
        audit(conn, user, f"confirm:{row['action']}", f"executed #{row['id']}", 1)
        conn.execute("COMMIT")
        return {"status": "EXECUTED", "result": result}
    except Exception as e:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        why = str(e) if isinstance(e, ToolError) else "could not be completed"
        conn.execute("UPDATE ai_pending_actions SET status='FAILED', result=? WHERE id=?", (why, row["id"]))
        audit(conn, user, f"confirm:{row['action']}", f"failed #{row['id']}: {why} ({type(e).__name__})", 0)
        return {"status": "FAILED", "result": why}


def reject(conn, user, action_id):
    _own(conn, user, action_id)
    if conn.execute("UPDATE ai_pending_actions SET status='REJECTED', decided_ts=? WHERE id=? AND status='PROPOSED'",
                    (time.time(), action_id)).rowcount != 1:
        raise ActionError(409, "not pending")
    audit(conn, user, "reject", f"#{action_id}", 1)
    return {"status": "REJECTED"}
