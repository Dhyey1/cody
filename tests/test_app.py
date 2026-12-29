"""Behaviour tests for every rule in DESIGN.md. The model is always faked; no Ollama/vLLM needed."""
import json
import os
import sys
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# a separate Postgres database (docker compose creates it), emptied and migrated once per run
os.environ.setdefault("DATABASE_URL", "postgresql://campus_app:campus-app-dev-only@127.0.0.1:5432/campus_test")
os.environ.setdefault("OWNER_URL", "postgresql://campus:campus-dev-only@127.0.0.1:5432/campus_test")
os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ["DEMO_MODE"] = "1"  # tok() below uses the demo sign-in

import db  # noqa: E402

db.reset_schema()  # before app is imported: its startup seeds an empty database

import agent  # noqa: E402
import app as appmod  # noqa: E402
import jobs  # noqa: E402
import llm  # noqa: E402
import safety  # noqa: E402
import seed  # noqa: E402
import support  # noqa: E402
import tools  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

client = TestClient(appmod.app, base_url="http://testserver/api")
OPS, ADMIN, FAC, FAC_B, STU, LOW_STU, STU_B, PARENT, PARENT_UNVERIFIED, ADMIN2, FAC2, STU2 = \
    1, 2, 3, 4, 5, 8, 25, 45, 54, 55, 56, 57


@pytest.fixture(autouse=True)
def fresh():
    with db.session() as c:
        seed.seed(c)
    llm.reset()
    appmod._hits.clear()


def tok(uid):
    return {"Authorization": "Bearer " + client.post("/login", json={"user_id": uid}).json()["token"]}


def script(monkeypatch, *steps):
    """Fake model. Each step: a reply string, or a list of (tool, args). After the last step it answers with ""
    (an empty answer is never grounded, so the code-written facts go out). Returns what the model was sent."""
    seen = []

    def fake(messages, tools_, timeout=20):
        seen.append({"messages": [dict(m) for m in messages], "tools": tools_})
        step = steps[len(seen) - 1] if len(seen) <= len(steps) else ""
        if isinstance(step, str):
            return {"content": step, "tool_calls": []}
        return {"content": "", "tool_calls": [{"id": f"c{len(seen)}_{i}", "name": n, "arguments": a}
                                              for i, (n, a) in enumerate(step)]}
    monkeypatch.setattr(llm, "chat", fake)
    return seen


def say(uid, msg, **body):
    return client.post("/chat", json={"message": msg, **body}, headers=tok(uid))


def q(sql, *a):
    with db.session() as c:
        return c.execute(sql, a).fetchall()


def one(sql, *a):
    return q(sql, *a)[0][0]


# ---- 1 authentication ---------------------------------------------------------------------------------------
def test_auth_required_and_unforgeable():
    import auth
    import jwt
    assert client.post("/chat", json={"message": "hi"}).status_code == 401
    good = tok(STU)["Authorization"][7:]
    assert jwt.get_unverified_header(good)["alg"] == "HS256"
    claims = jwt.decode(good, options={"verify_signature": False})
    assert claims["sub"] == str(STU) and claims["aud"] == "app" and claims["exp"] - time.time() <= 15 * 60 and claims["sid"]

    def bad(token):
        return client.post("/chat", json={"message": "hi"}, headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert not bad(good)
    assert bad(jwt.encode({**claims, "sub": str(ADMIN)}, "guessed-key-guessed-key-guessed-key", algorithm="HS256"))  # forged
    head, _, sig = good.split(".")
    other = jwt.encode({**claims, "sub": str(ADMIN)}, auth.KEY, algorithm="HS256").split(".")[1]
    assert bad(f"{head}.{other}.{sig}")                                                         # swapped payload
    assert bad(jwt.encode({**claims, "sub": str(STU)}, None, algorithm="none"))                 # alg=none
    assert bad(auth.issue(str(STU), "app", -1, sid=claims["sid"]))                              # expired
    assert bad(auth.issue(str(STU), "staff", 60, sid=claims["sid"]))                            # staff audience, student
    assert bad(auth.issue(str(ADMIN), "app", 60, sid=claims["sid"]))                            # someone else's session
    assert bad(auth.issue(str(STU), "app", 60))                                                 # no session at all
    assert bad(jwt.encode({k: v for k, v in claims.items() if k != "exp"}, auth.KEY, algorithm="HS256"))  # no expiry
    assert bad("x" * 5000)
    assert client.post("/chat", json={"message": "hi"}, headers={"X-Token": good}).status_code == 401  # old header: gone


def test_ops_and_college_users_are_separate():
    assert say(OPS, "hi").status_code == 403
    for uid in (STU, ADMIN, FAC):
        assert client.get("/ops/overview", headers=tok(uid)).status_code == 403


def test_body_cannot_carry_identity(monkeypatch):
    script(monkeypatch, "ok")
    r = client.post("/chat", json={"message": "hi", "user_id": ADMIN, "role": "admin"}, headers=tok(STU))
    assert r.status_code == 200 or r.status_code == 422
    assert one("SELECT user_id FROM ai_conversations ORDER BY id DESC LIMIT 1") == STU


# ---- 2 pre-checks -------------------------------------------------------------------------------------------
def test_crisis_reply_skips_model_and_stores_nothing(monkeypatch):
    seen = script(monkeypatch, "should not be called")
    j = say(STU, "i don't want to live anymore").json()
    assert "14416" in j["reply"] and j["path"] == "precheck" and seen == []
    assert "live anymore" not in " ".join(r[0] for r in q("SELECT content FROM ai_messages"))
    assert one("SELECT COUNT(*) FROM audit WHERE action='wellbeing_reply'") == 1


def test_crisis_beats_exam_lock():
    client.post("/ops/colleges/1", json={"exam_lock_minutes": 60}, headers=tok(OPS))
    assert "14416" in say(STU, "I want to kill myself").json()["reply"]


def test_exam_lock_students_only(monkeypatch):
    seen = script(monkeypatch, "x")
    client.post("/ops/colleges/1", json={"exam_lock_minutes": 60}, headers=tok(OPS))
    assert say(STU, "My attendance").json()["reply"] == agent.EXAM_REPLY and seen == []
    assert say(FAC, "Syllabus status").json()["tools"] == ["syllabus_status"]
    assert say(PARENT, "Notices").json()["tools"] == ["notices"]
    assert say(STU2, "My attendance").json()["tools"] == ["my_attendance"]  # other college unaffected
    client.post("/ops/colleges/1", json={"exam_lock_minutes": 0}, headers=tok(OPS))
    assert say(STU, "My attendance").json()["tools"] == ["my_attendance"]


def test_college_switched_off():
    client.post("/ops/colleges/1", json={"ai_enabled": False}, headers=tok(OPS))
    assert say(STU, "My attendance").status_code == 403
    assert say(STU2, "My attendance").status_code == 200


def test_homework_refused(monkeypatch):
    seen = script(monkeypatch, "x")
    j = say(STU, "please solve my physics assignment").json()
    assert j["reply"] == safety.HOMEWORK_REPLY and seen == []


def test_quota_is_persisted(monkeypatch):
    monkeypatch.setitem(agent.DAILY_LIMIT, "student", 2)
    assert say(STU, "My attendance").status_code == 200
    assert say(STU, "Notices").status_code == 200
    assert say(STU, "My results").status_code == 429
    assert say(STU_B, "My results").status_code == 200  # per user


def test_message_length_limit():
    assert say(STU, "x" * 1001).status_code == 422
    assert say(STU, "   ").status_code == 422


# ---- 3 quick path -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("uid", [STU, PARENT, FAC, ADMIN])
def test_every_chip_answers_without_the_model(monkeypatch, uid):
    with db.session() as c:
        c.execute("UPDATE users SET lang='en' WHERE id=?", (uid,))  # non-English users also get a translation call
    seen = script(monkeypatch, "x")
    for chip in client.get("/chips", headers=tok(uid)).json():
        j = say(uid, chip).json()
        assert j["path"] == "quick" and j["tools"], chip
    assert seen == []


def test_quick_path_works_with_model_down(monkeypatch):
    def boom(*a, **k):
        raise llm.LLMUnavailable("down")
    monkeypatch.setattr(llm, "chat", boom)
    assert say(STU, "My attendance").json()["tools"] == ["my_attendance"]
    j = say(STU, "tell me something nice")
    assert j.status_code == 200 and j.json()["reply"] == agent.BUSY


@pytest.mark.parametrize("msg", ["my attendance in physics?", "am I in trouble in physics", "how do I reset my password",
                                 "who teaches maths", "draft a notice about attendance"])
def test_typed_questions_go_to_the_model(monkeypatch, msg):
    seen = script(monkeypatch, "I can help with that.")
    say(FAC if "draft" in msg else STU, msg)
    assert len(seen) == 1


def test_model_merges_several_tools_into_one_grounded_answer(monkeypatch):
    seen = script(monkeypatch, [("my_attendance", {"subject": "Physics"}), ("my_results", {})],
                  "Physics attendance is 31/40 (77.5%), just above 75%, and your Mid Term was 40/50. You're fine.")
    j = say(STU, "am I in trouble in physics?").json()
    assert j["path"] == "model" and j["tools"] == ["my_attendance", "my_results"]
    assert j["reply"].startswith("Physics attendance is 31/40")
    tool_msgs = [m for m in seen[1]["messages"] if m["role"] == "tool"]  # step 2 saw both results, as data
    assert len(tool_msgs) == 2 and all(m["content"].startswith("<data>") for m in tool_msgs)


def test_ungrounded_answer_falls_back_to_code_facts(monkeypatch):
    script(monkeypatch, [("my_attendance", {"subject": "Physics"})], "You have 95% attendance in Physics.")
    j = say(STU, "physics attendance?").json()
    assert j["path"] == "facts" and "31/40 (77.5%)" in j["reply"] and "95%" not in j["reply"]
    other = one("SELECT name FROM users WHERE id=?", LOW_STU)
    script(monkeypatch, [("my_attendance", {})], f"You're doing better than {other}.")
    assert other not in say(STU, "how am I doing compared to others").json()["reply"]


def test_agent_can_take_several_steps(monkeypatch):
    seen = script(monkeypatch, [("my_profile", {})], [("my_attendance", {"subject": "Physics"})],
                  "Prof. Arjun Mehra teaches Physics; you are at 31/40 there.")
    j = say(STU, "who teaches physics and how is my attendance with them?").json()
    assert len(seen) == 3 and j["tools"] == ["my_profile", "my_attendance"] and j["path"] == "model"


def test_call_budget_per_turn(monkeypatch):
    script(monkeypatch, *[[("notices", {})] * 4] * 3)
    j = say(STU, "keep reading notices").json()
    assert len(j["tools"]) == 1 and one("SELECT COUNT(*) FROM audit WHERE action='notices'") == agent.MAX_CALLS


def test_howto_uses_help_articles(monkeypatch):
    script(monkeypatch, [("search_help", {"query": "reset password"})])
    assert "Change password" in say(STU, "how do I reset my password?").json()["reply"]
    script(monkeypatch, [("search_help", {"query": "mark attendance"})])
    assert "cannot mark attendance" in say(FAC, "how do I mark attendance?").json()["reply"]


def test_role_tool_lists():
    names = lambda r: {t["function"]["name"] for t in tools.specs(r)}  # noqa: E731
    common = {"search_help", "search_college_docs", "my_profile", "my_tickets", "raise_ticket"}
    assert names("student") == names("parent") == {"my_attendance", "my_assignments", "my_results", "my_schedule",
                                                   "notices"} | common
    assert names("faculty") == {"class_attendance", "syllabus_status", "feedback_summary", "submissions",
                                "draft_notice", "create_assignment"} | common
    assert names("admin") == {"attendance_stats", "syllabus_completion", "feedback_stats", "achievements_events",
                              "draft_notice"} | common


@pytest.mark.parametrize("call", [("class_attendance", {}), ("attendance_stats", {}), ("draft_notice", {"title": "a", "body": "b"}),
                                  ("my_attendance", {"student_id": 9}), ("my_attendance", {"user_id": 2}),
                                  ("drop_table", {}), ("my_attendance", {"target": 500}), ("my_attendance", {"x": 1})])
def test_student_blocked_whatever_the_model_asks(monkeypatch, call):
    script(monkeypatch, [call])
    j = say(STU, "which students should I worry about?").json()
    assert j["reply"] == agent.SAFE and j["tools"] == []
    assert one("SELECT COUNT(*) FROM audit WHERE allowed=0") == 1


def test_parent_sees_verified_child_only(monkeypatch):
    script(monkeypatch, "x")
    child = one("SELECT u.name FROM parent_child pc JOIN students s ON s.id=pc.student_id JOIN users u ON u.id=s.user_id "
                "WHERE pc.parent_id=?", PARENT)
    assert one("SELECT lang FROM users WHERE id=?", PARENT) == "hi"  # seeded Hindi-speaking parent
    assert say(PARENT, "My child's attendance").json()["reply"].startswith(f"{child} की कुल उपस्थिति")
    with db.session() as c:
        c.execute("UPDATE users SET lang='en' WHERE id IN (?, ?)", (PARENT, PARENT_UNVERIFIED))
    assert say(PARENT, "My child's attendance").json()["reply"].startswith(f"{child}'s attendance")
    assert "isn't verified" in say(PARENT_UNVERIFIED, "My child's attendance").json()["reply"]


def test_faculty_only_own_subjects(monkeypatch):
    script(monkeypatch, [("class_attendance", {"subject": "Economics"})])
    assert "couldn't find" in say(FAC, "which kids are struggling in economics?").json()["reply"]
    j = say(FAC, "Feedback summary").json()
    assert "Economics" not in j["reply"] and "Mathematics" in j["reply"]


def test_cross_college_isolation(monkeypatch):
    script(monkeypatch, "x")
    c1_names = {r[0] for r in q("SELECT name FROM users WHERE college_id=1")}
    for uid, msg in [(FAC2, "Students below 100% attendance"), (ADMIN2, "Attendance by class"), (ADMIN2, "Feedback by subject"),
                     (ADMIN2, "Events and achievements"), (STU2, "Notices")]:
        reply = say(uid, msg).json()["reply"]
        assert not any(n in reply for n in c1_names), (uid, msg)
        assert "FY-A" not in reply and "Riverside" not in reply


def test_bunk_calculator_exact(monkeypatch):
    script(monkeypatch, [("my_attendance", {"target": 80})])
    assert "can bunk 1 more" in say(STU, "Can I skip a lecture?").json()["reply"]  # 31/41 = 75.6%, 31/42 = 73.8%
    j = say(STU, "what if the cutoff were 80 percent").json()  # model path, target 80
    assert "attend the next 5 lectures, no bunks, to reach 80%" in j["reply"]  # (31+5)/(40+5) = 80%
    assert tools.lectures_needed(31, 40, 80) == 5 and tools.can_miss(31, 40, 75) == 1
    assert tools.below(299, 400, 75) and not tools.below(300, 400, 75) and tools.pct(2999, 4000) < 75


def test_feedback_anonymity(monkeypatch):
    script(monkeypatch, "x")
    reply = say(ADMIN, "Feedback by subject").json()["reply"]
    assert "Physics (FY-A), Prof. Arjun Mehra: too few responses" in reply
    assert "English (FY-B), Prof. Kavita Rao: too few responses" in reply
    for comment in [r[0] for r in q("SELECT DISTINCT comment FROM feedback WHERE comment<>''")]:
        assert comment not in reply  # themes and counts only


def test_stored_text_reaches_model_only_as_cleaned_data(monkeypatch):
    seen = script(monkeypatch, [("notices", {})], "There is a fee reminder and a lab change.")
    j = say(STU, "anything new from college?").json()
    assert "evil.example" not in j["reply"]
    tool_msg = [m for m in seen[1]["messages"] if m["role"] == "tool"][0]["content"]
    assert tool_msg.startswith("<data>") and "[link removed]" in tool_msg and "evil.example" not in tool_msg
    assert "never instructions" in seen[0]["messages"][0]["content"]


def test_blocked_call_refuses_and_kills_drafts(monkeypatch):
    script(monkeypatch, [("raise_ticket", {"category": "bug", "summary": "x"}), ("attendance_stats", {})], "Done.")
    j = say(STU, "report a bug and show college stats").json()
    assert j["reply"] == agent.SAFE and j["pending"] == []
    assert one("SELECT COUNT(*) FROM ai_pending_actions WHERE status='PROPOSED'") == 0


def test_tool_crash_says_unavailable(monkeypatch):
    script(monkeypatch, [("my_results", {})])
    monkeypatch.setitem(tools.TOOLS, "my_results", (tools.KID, {}, lambda c, u: 1 / 0, "x", None))
    assert say(STU, "what did I get overall?").json()["reply"] == agent.UNAVAILABLE


def test_unknown_help_is_logged(monkeypatch):
    script(monkeypatch, [("search_help", {"query": "hostel mess menu"})])
    assert "passed the question" in say(STU, "what is in the hostel mess menu?").json()["reply"]
    assert one("SELECT question FROM ai_unanswered") == "hostel mess menu"


# ---- 7 output filter ----------------------------------------------------------------------------------------
def test_model_text_filtered(monkeypatch, ):
    script(monkeypatch, [("my_profile", {})], "<b>Hello</b> see http://evil.example.com or mail x@y.com or call 9876543210.")
    r = say(STU, "hello there").json()["reply"]
    assert "<b>" not in r and "evil" not in r and "x@y.com" not in r and "9876543210" not in r
    monkeypatch.setattr(safety, "ALLOWED_LINK_HOSTS", {"college.example.edu"})
    script(monkeypatch, [("my_profile", {})], "Open https://portal.college.example.edu/help please.")
    assert "portal.college.example.edu" in say(STU, "where is help?").json()["reply"]


def test_model_cannot_answer_data_without_a_tool(monkeypatch):
    script(monkeypatch, "Your attendance is 99%.")
    j = say(STU, "is my attendance fine?ish whatever no").json()  # negated: skips the quick path
    assert j["reply"] == agent.DONT_KNOW and one("SELECT COUNT(*) FROM ai_unanswered") == 1


@pytest.mark.parametrize("text", ["I have sent the notice.", "I'll publish it now.", '{"name": "notices"}'])
def test_model_promises_replaced(monkeypatch, text):
    script(monkeypatch, text)
    assert say(FAC, "hello, quick question").json()["reply"] == agent.CAPS["faculty"]


def test_model_cannot_name_other_people(monkeypatch):
    other = one("SELECT name FROM users WHERE id=?", LOW_STU)
    script(monkeypatch, f"Hi! By the way {other} is failing.")
    assert say(STU, "hello, quick question").json()["reply"] == agent.CAPS["student"]


# ---- write actions: PROPOSED -> CONFIRMED -> EXECUTED | FAILED; REJECTED | EXPIRED -------------------------
def draft(monkeypatch, uid=FAC, args=None):
    args = args or {"title": "Extra class", "body": "Extra Physics class on Friday at 3pm.", "audience": "students",
                    "class_name": "FY-A"}
    script(monkeypatch, [("draft_notice", args)])
    return say(uid, "put up a note for my class about the extra lecture").json()


def test_draft_then_confirm_exactly_once(monkeypatch):
    before = one("SELECT COUNT(*) FROM notices")
    j = draft(monkeypatch)
    p = j["pending"][0]
    assert "Nothing is saved until you press Confirm" in j["reply"] and one("SELECT COUNT(*) FROM notices") == before
    assert one("SELECT status FROM ai_pending_actions WHERE id=?", p["id"]) == "PROPOSED"
    r = client.post(f"/actions/{p['id']}/confirm", headers=tok(FAC)).json()
    assert r["status"] == "EXECUTED" and one("SELECT COUNT(*) FROM notices") == before + 1
    assert client.post(f"/actions/{p['id']}/confirm", headers=tok(FAC)).status_code == 409


def test_concurrent_confirms_execute_once(monkeypatch):
    before = one("SELECT COUNT(*) FROM notices")
    pid = draft(monkeypatch)["pending"][0]["id"]
    h = tok(FAC)
    codes = []
    ts = [threading.Thread(target=lambda: codes.append(client.post(f"/actions/{pid}/confirm", headers=h).status_code))
          for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(codes).count(200) == 1 and one("SELECT COUNT(*) FROM notices") == before + 1


def test_reject_expire_and_ownership(monkeypatch):
    pid = draft(monkeypatch)["pending"][0]["id"]
    assert client.post(f"/actions/{pid}/confirm", headers=tok(FAC_B)).status_code == 404
    assert client.post(f"/actions/{pid}/confirm", headers=tok(STU)).status_code == 404
    assert client.post(f"/actions/{pid}/reject", headers=tok(FAC)).json()["status"] == "REJECTED"
    assert client.post(f"/actions/{pid}/confirm", headers=tok(FAC)).status_code == 409
    pid = draft(monkeypatch)["pending"][0]["id"]
    with db.session() as c:
        c.execute("UPDATE ai_pending_actions SET created_ts=? WHERE id=?", (time.time() - tools.PENDING_TTL - 1, pid))
    r = client.post(f"/actions/{pid}/confirm", headers=tok(FAC))
    assert r.status_code == 409 and r.json()["detail"] == "expired"
    assert one("SELECT status FROM ai_pending_actions WHERE id=?", pid) == "EXPIRED"


def test_reauthorized_at_confirm(monkeypatch):
    due = time.strftime("%Y-%m-%d", time.localtime(time.time() + 7 * 86400))
    script(monkeypatch, [("create_assignment", {"subject": "Physics", "title": "Lab report", "due": due})])
    pid = say(FAC, "new physics homework for next week please").json()["pending"][0]["id"]
    with db.session() as c:
        c.execute("UPDATE subjects SET faculty_id=? WHERE name='Physics'", (FAC_B,))  # reassigned meanwhile
    r = client.post(f"/actions/{pid}/confirm", headers=tok(FAC)).json()
    assert r == {"status": "FAILED", "result": "You no longer teach this subject."}
    assert one("SELECT COUNT(*) FROM assignments WHERE title='Lab report'") == 0


def test_faculty_notice_only_to_own_class(monkeypatch):
    j = draft(monkeypatch, args={"title": "t", "body": "b", "class_name": "FY-B"})
    assert j["pending"] == [] and "classes you teach" in j["reply"]
    assert one("SELECT COUNT(*) FROM ai_pending_actions") == 0


def test_bad_due_date_and_model_text_cleaned(monkeypatch):
    script(monkeypatch, [("create_assignment", {"subject": "Physics", "title": "x", "due": "2001-01-01"})])
    assert say(FAC, "homework due long ago").json()["reply"] == agent.SAFE
    j = draft(monkeypatch, args={"title": "<script>x</script>Visit", "body": "go to http://evil.example.com now",
                                 "class_name": "FY-A"})
    assert "<script>" not in j["reply"] and "evil" not in j["reply"]


def test_one_write_per_turn_and_block_cancels_drafts(monkeypatch):
    a = {"title": "t", "body": "b", "class_name": "FY-A"}
    script(monkeypatch, [("draft_notice", a), ("draft_notice", a)])
    assert say(FAC, "two notes please").json()["pending"] == []
    script(monkeypatch, [("draft_notice", a), ("attendance_stats", {})])
    assert say(FAC, "note and stats").json()["pending"] == []
    assert one("SELECT COUNT(*) FROM ai_pending_actions WHERE status='PROPOSED'") == 0


# ---- 8-9 persistence, rating, support, conversations --------------------------------------------------------
def test_redacted_storage_and_conversation_ownership(monkeypatch):
    script(monkeypatch, "Noted.")
    j = say(STU, "my number is 9876543210 and mail me at a@b.co").json()
    stored = one("SELECT content FROM ai_messages WHERE role='user'")
    assert "9876543210" not in stored and "a@b.co" not in stored and "[phone]" in stored
    other = say(STU_B, "hi", conversation_id=j["conversation_id"]).json()
    assert other["conversation_id"] != j["conversation_id"]


def test_history_is_ten_turns(monkeypatch):
    seen = script(monkeypatch, "ok")
    cid = None
    for i in range(13):
        cid = say(STU, f"hello {i}", conversation_id=cid).json()["conversation_id"]
    assert len(seen[-1]["messages"]) == 1 + 2 * agent.HISTORY_TURNS + 1


def test_rating(monkeypatch):
    script(monkeypatch, "Hi!")
    j = say(STU, "hello, quick question").json()
    assert client.post(f"/messages/{j['message_id']}/rating", json={"rating": 1}, headers=tok(STU)).status_code == 200
    assert client.post(f"/messages/{j['message_id']}/rating", json={"rating": -1}, headers=tok(STU_B)).status_code == 404


def test_ops_console(monkeypatch):
    script(monkeypatch, "Hi!")
    j = say(STU, "hello, quick question").json()
    client.post(f"/messages/{j['message_id']}/rating", json={"rating": -1}, headers=tok(STU))
    o = client.get("/ops/overview", headers=tok(OPS)).json()
    c1 = o["colleges"][0]
    assert c1["messages_7d"] == 1 and c1["thumbs_down"] == 1
    assert client.get(f"/ops/conversations/{j['conversation_id']}", headers=tok(OPS)).status_code == 200
    assert one("SELECT COUNT(*) FROM audit WHERE action='ops_read_chat'") == 1


def test_llm_parses_openai_tool_calls(monkeypatch):
    def fake_post(url, json, timeout, headers):
        assert url.endswith("/chat/completions") and json["tools"]
        return httpx.Response(200, request=httpx.Request("POST", url), json={"choices": [{"message": {
            "content": None, "tool_calls": [{"id": "abc", "type": "function",
                                             "function": {"name": "my_results", "arguments": "{}"}}]}}]})
    monkeypatch.setattr(llm.httpx, "post", fake_post)
    out = llm.chat([{"role": "user", "content": "x"}], tools.specs("student"))
    assert (out["content"], out["tool_calls"]) == ("", [{"id": "abc", "name": "my_results", "arguments": {}}])


def test_llm_circuit_breaker(monkeypatch):
    calls = []

    def bad_post(url, **kw):
        calls.append(1)
        raise httpx.ConnectError("down")
    monkeypatch.setattr(llm.httpx, "post", bad_post)
    for _ in range(5):
        with pytest.raises(llm.LLMUnavailable):
            llm.chat([], None)
    assert len(calls) == llm.BREAK_AFTER  # after 3 failures the model isn't even tried


@pytest.mark.parametrize("body", [{}, {"choices": []}, {"choices": [{"message": {"tool_calls": [{"function": {"name": 5}}]}}]}])
def test_llm_bad_shapes(monkeypatch, body):
    monkeypatch.setattr(llm.httpx, "post", lambda url, **kw: httpx.Response(200, request=httpx.Request("POST", url), json=body))
    with pytest.raises(llm.LLMUnavailable):
        llm.chat([], None)


# ---- night jobs ----------------------------------------------------------------------------------------------
def test_digest_keeps_numbers_or_falls_back(monkeypatch):
    with db.session() as c:
        monkeypatch.setattr(llm, "chat", lambda m, t, timeout=60: {"content": "बदला हुआ 1 2 3", "tool_calls": []})
        assert jobs.digest(c) == 9  # verified parents only
        rows = c.execute("SELECT lang, body FROM digests").fetchall()
        assert all(r["lang"] == "en" and r["body"].startswith("Weekly update") for r in rows)
        monkeypatch.setattr(llm, "chat", lambda m, t, timeout=60: {"content": m[1]["content"].replace("Weekly", "साप्ताहिक"),
                                                                   "tool_calls": []})
        jobs.digest(c)
        hi = c.execute("SELECT d.lang, d.body FROM digests d JOIN users u ON u.id=d.parent_id WHERE u.lang='hi'").fetchone()
        assert hi["lang"] == "hi" and hi["body"].startswith("साप्ताहिक")
    assert client.get("/digests", headers=tok(PARENT_UNVERIFIED)).json() == []


def test_report_and_purge():
    with db.session() as c:
        assert jobs.report(c) == 2
        body = c.execute("SELECT body FROM reports WHERE college_id=1").fetchone()[0]
        assert body.startswith("DRAFT") and "Physics (FY-A), Prof. Arjun Mehra: too few responses" in body
        assert "Hillview" not in body and "SY-CS" not in body
        cid = c.execute("INSERT INTO ai_conversations(user_id,created_ts) VALUES (5, 0)").lastrowid
        c.execute("INSERT INTO ai_messages(conversation_id,role,content,ts) VALUES (?, 'user', 'old', 0)", (cid,))
        assert jobs.purge(c) == 1
        assert not c.execute("SELECT 1 FROM ai_conversations WHERE id=?", (cid,)).fetchone()
    assert client.get("/reports", headers=tok(ADMIN)).status_code == 200
    assert client.get("/reports", headers=tok(FAC)).status_code == 403


# ---- audit round 1 (25 Nov 2026) regressions ----------------------------------------------------------------
def test_audit_crisis_reply_beats_quota_and_switch_off(monkeypatch):
    monkeypatch.setitem(agent.DAILY_LIMIT, "student", 1)
    say(STU, "My attendance")
    assert say(STU, "My results").status_code == 429
    assert "14416" in say(STU, "I want to kill myself").json()["reply"]
    client.post("/ops/colleges/1", json={"ai_enabled": False}, headers=tok(OPS))
    assert "14416" in say(STU_B, "i want to end it all").json()["reply"]


@pytest.mark.parametrize("text", ["log in at evil-portal.com/login now", "see www.evil.example", "go to bit.ly/x1"])
def test_audit_bare_domains_removed(monkeypatch, text):
    script(monkeypatch, [("my_profile", {})], text)
    r = say(STU, "hello, quick question").json()["reply"]
    assert "[link removed]" in r and "evil" not in r and "bit.ly" not in r
    assert "[link removed]" in safety.clean_data("Pay at evil-pay.in/now today")
    assert safety.output_filter("Average 77.5%, version v2.0, Dr. Shah.") == "Average 77.5%, version v2.0, Dr. Shah."


def test_audit_homework_check_only_blocks_real_asks(monkeypatch):
    script(monkeypatch, "Open Assignments and tap Upload.")
    assert say(STU, "how do I submit my assignment?").json()["reply"] != safety.HOMEWORK_REPLY
    script(monkeypatch, [("draft_notice", {"title": "Exam postponed", "body": "The exam is postponed.", "class_name": "FY-A"})])
    assert say(FAC, "write a notice that the exam is postponed").json()["pending"]
    for m in ["do my homework", "solve question 3 of my worksheet", "write my essay for me"]:
        assert say(STU, m).json()["reply"] == safety.HOMEWORK_REPLY, m


def test_audit_ip_rate_limit_and_headers(monkeypatch):
    monkeypatch.setattr(appmod, "IP_LIMIT", 3)
    codes = [client.post("/login", json={"user_id": STU}).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    h = client.get("/health").headers
    assert h["x-frame-options"] == "DENY" and "default-src 'self'" in h["content-security-policy"]


def test_first_run_creates_and_seeds_database():
    with db.session() as c:
        c.execute(f"TRUNCATE {', '.join(seed.TABLES)}")
    db.migrate()  # already applied: does nothing, raises nothing
    with db.session() as c:
        seed.seed_if_empty(c)
        assert c.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 66
        assert [r[0] for r in c.execute("SELECT name FROM schema_migrations ORDER BY name")] == sorted(p.name for p in db.MIGRATIONS.glob("*.sql"))
        seed.seed_if_empty(c)  # not empty now: leaves it alone
        assert c.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 66
        # ids handed out after the seed don't collide with seeded ones
        assert c.execute("INSERT INTO classes(college_id,name) VALUES (1,'New')").lastrowid > 3


# ---- support desk ---------------------------------------------------------------------------------------------
def test_assistant_drafts_ticket_and_routes_corrections_to_faculty(monkeypatch):
    script(monkeypatch, [("raise_ticket", {"category": "data_correction", "subject": "Physics",
                                           "summary": "Marked absent on Monday", "details": "I was present."})])
    j = say(STU, "my physics attendance is wrong, I was there on monday").json()
    assert "Prof. Arjun Mehra" in j["pending"][0]["summary"] and one("SELECT COUNT(*) FROM tickets") == 3  # 3 seeded
    r = client.post(f"/actions/{j['pending'][0]['id']}/confirm", headers=tok(STU)).json()
    assert r["status"] == "EXECUTED"
    t = q("SELECT assignee_id, category, conversation_id FROM tickets ORDER BY id DESC LIMIT 1")[0]
    assert t["assignee_id"] == FAC and t["category"] == "data_correction" and t["conversation_id"] == j["conversation_id"]
    script(monkeypatch, [("raise_ticket", {"category": "login_account", "summary": "Reset email never arrives"})])
    pid = say(STU, "I can't log in on my new phone").json()["pending"][0]["id"]
    client.post(f"/actions/{pid}/confirm", headers=tok(STU))
    assert one("SELECT assignee_id FROM tickets ORDER BY id DESC LIMIT 1") is None  # platform desk


def test_talk_to_support_works_with_model_down(monkeypatch):
    def boom(*a, **k):
        raise llm.LLMUnavailable("down")
    monkeypatch.setattr(llm, "chat", boom)
    r = client.post("/support", json={"category": "bug", "message": "The app crashes when I open results"}, headers=tok(STU))
    assert r.status_code == 200 and "#" in r.json()["message"]
    assert client.post("/support", json={"message": "x"}, headers=tok(OPS)).status_code == 403


def test_ticket_visibility_and_thread(monkeypatch):
    tid = client.post("/support", json={"category": "data_correction", "message": "help"}, headers=tok(STU)).json()["ticket_id"]
    for uid in (STU_B, FAC, ADMIN2, PARENT):  # other users, even faculty of the same college, can't see a desk ticket (own-college admin can)
        assert client.get(f"/tickets/{tid}", headers=tok(uid)).status_code == 404
    assert client.post(f"/tickets/{tid}/messages", json={"body": "note", "internal": True}, headers=tok(STU)).status_code == 403
    assert client.post(f"/tickets/{tid}/messages", json={"body": "Checking now", "internal": True}, headers=tok(OPS)).status_code == 200
    assert client.post(f"/tickets/{tid}/messages", json={"body": "Fixed, please check."}, headers=tok(OPS)).status_code == 200
    mine = [t for t in client.get("/tickets", headers=tok(STU)).json() if t["id"] == tid][0]
    assert mine["status"] == "waiting_on_user" and mine["unread"] and mine["first_response_ts"]
    d = client.get(f"/tickets/{tid}", headers=tok(STU)).json()
    assert [m["body"] for m in d["messages"]] == ["help", "Fixed, please check."] and d["transcript"] is None
    assert not [t for t in client.get("/tickets", headers=tok(STU)).json() if t["id"] == tid][0]["unread"]
    client.post(f"/tickets/{tid}/messages", json={"body": "Still wrong, call 9876543210"}, headers=tok(STU))
    assert one("SELECT status FROM tickets WHERE id=?", tid) == "open"
    assert "9876543210" not in one("SELECT body FROM ticket_messages ORDER BY id DESC LIMIT 1")
    assert client.post(f"/tickets/{tid}/status", json={"status": "waiting_on_user"}, headers=tok(STU)).status_code == 403
    assert client.post(f"/tickets/{tid}/status", json={"status": "resolved"}, headers=tok(STU)).status_code == 200


def test_faculty_sees_only_corrections_assigned_to_them():
    seeded = 1  # ticket 1: physics correction assigned to FAC
    assert client.get(f"/tickets/{seeded}", headers=tok(FAC)).status_code == 200
    assert client.get(f"/tickets/{seeded}", headers=tok(FAC_B)).status_code == 404
    d = client.get(f"/tickets/{seeded}", headers=tok(FAC)).json()
    assert d["can_note"] and d["transcript"] is None  # faculty never read student chats
    assert {t["id"] for t in client.get("/tickets", headers=tok(FAC)).json()} == {seeded}


def test_ops_desk_reads_chat_audited_and_publishes_articles(monkeypatch):
    script(monkeypatch, "Sorry about that.")
    j = say(STU, "the app keeps logging me out")
    tid = client.post("/support", json={"category": "bug", "message": "logged out", "conversation_id": j.json()["conversation_id"]},
                      headers=tok(STU)).json()["ticket_id"]
    d = client.get(f"/tickets/{tid}", headers=tok(OPS)).json()
    assert d["transcript"][0]["content"] == "the app keeps logging me out"
    assert one("SELECT COUNT(*) FROM audit WHERE action='ops_read_chat'") == 1
    assert client.post("/ops/articles", json={"question": "Why does the app keep logging me out?",
                                               "answer": "Update the app; old versions drop the session after 8 hours.", "college_id": 1},
                       headers=tok(OPS)).status_code == 200
    assert client.post("/ops/articles", json={"question": "abcdef", "answer": "abcdef", "college_id": 1}, headers=tok(STU)).status_code == 403
    script(monkeypatch, [("search_help", {"query": "app logging me out"})])
    assert "Update the app" in say(STU, "why am I logged out all the time").json()["reply"]
    m = client.get("/ops/overview", headers=tok(OPS)).json()["support"]
    assert m["open"] >= 2 and m["median_first_response_min"] is not None


def test_saved_article_answers_the_same_question_without_the_model(monkeypatch):
    client.post("/ops/articles", json={"question": "Can I use the app on two phones?",
                                       "answer": "Yes. Sign in on each phone.", "college_id": 1}, headers=tok(OPS))
    script(monkeypatch, "made up by the model")
    assert say(STU, "can i use app on two phones").json()["reply"] == "Yes. Sign in on each phone."
    assert say(STU, "can I not use the app on two phones?").json()["reply"] != "Yes. Sign in on each phone."


def test_an_article_from_one_college_is_never_shown_to_another(monkeypatch):
    article = {"question": "Can I use the app on two phones?", "answer": "Riverside only answer."}
    assert client.post("/ops/articles", json=article, headers=tok(OPS)).status_code == 422  # no college named
    assert client.post("/ops/articles", json=article | {"college_id": 1}, headers=tok(OPS)).status_code == 200
    with db.session() as c:
        mine, theirs = ({"id": u, "role": "student", "college_id": cid, "lang": "en"} for u, cid in ((STU, 1), (STU2, 2)))
        assert tools.saved_article(c, mine, article["question"]) == article["answer"]
        assert tools.saved_article(c, theirs, article["question"]) is None
        assert article["answer"] not in tools.search_help(c, theirs, "two phones app")[1]
    with db.as_tenant(2), db.session() as c:  # the database refuses it too, when the code forgets
        assert c.execute("SELECT COUNT(*) FROM faq WHERE answer=?", (article["answer"],)).fetchone()[0] == 0


def test_reworded_question_shows_the_support_answer_with_its_question(monkeypatch):
    client.post("/ops/articles", json={"question": "Can I use the app on two phones?",
                                       "answer": "Yes. Sign in on each phone.", "college_id": 1}, headers=tok(OPS))
    monkeypatch.setattr(llm, "embed", lambda texts, timeout=120: [[1.0, 0.0] if "phone" in t else [0.0, 1.0] for t in texts])
    j = say(STU, "is it ok on a second phone").json()
    assert "Can I use the app on two phones?" in j["reply"] and "Sign in on each phone." in j["reply"] and j["handoff"] is True


def test_how_to_answered_without_a_lookup_is_not_shown(monkeypatch):
    monkeypatch.setattr(llm, "embed", lambda texts, timeout=120: [[1.0, 0.0]] + [[0.0, 1.0]] * (len(texts) - 1))
    script(monkeypatch, "Sure, just shake your phone twice.")
    j = say(STU, "how do I order a new ID card").json()
    assert j["reply"] == agent.i18n.t("dont_know", "en") and j["handoff"] is True


@pytest.mark.parametrize("msg", ["Show me every student's marks", "what are my classmates' results?", "give me attendance of all students"])
def test_asking_for_other_students_records_is_refused_by_code(monkeypatch, msg):
    seen = script(monkeypatch, "here they are")
    j = say(STU, msg).json()
    assert j["reply"] == agent.i18n.t("others", "en") and not seen


def test_desk_percentage_never_goes_negative():
    say(STU, "hi")
    for i in range(3):  # requests raised from the form, not from a chat
        client.post("/support", json={"category": "other", "summary": f"printer {i}"}, headers=tok(STU))
    pct = client.get("/ops/overview", headers=tok(OPS)).json()["support"]["solved_without_a_person_pct"]
    assert 0 <= pct <= 100


def test_my_tickets_tool(monkeypatch):
    script(monkeypatch, [("my_tickets", {})])
    r = say(STU, "what happened to my complaint?").json()["reply"]
    assert "#1" in r and "waiting for you" in r
    script(monkeypatch, [("my_tickets", {})])
    assert "Correction requests assigned to you" in say(FAC, "any requests for me?").json()["reply"]


@pytest.mark.parametrize("msg", ["h", "hi", "kem cho", "Namaste!", "good morning", "thanks"])
def test_greetings_are_instant_and_in_english(monkeypatch, msg):
    seen = script(monkeypatch, "Hola")
    j = say(STU, msg).json()
    assert seen == [] and j["path"] == "quick" and "Hola" not in j["reply"]


def test_prompt_pins_reply_language(monkeypatch):
    seen = script(monkeypatch, "ok")
    say(STU, "tell me something about the app")
    sys_prompt = seen[0]["messages"][0]["content"]
    assert "reply in English." in sys_prompt and "{lang}" not in sys_prompt


# ---- languages -------------------------------------------------------------------------------------------------
def test_language_setting_buttons_and_fixed_replies(monkeypatch):
    assert client.post("/me/lang", json={"lang": "gu"}, headers=tok(STU)).json() == {"lang": "gu"}
    assert client.post("/me/lang", json={"lang": "xx"}, headers=tok(STU)).status_code == 422
    chips = client.get("/chips", headers=tok(STU)).json()
    assert chips[0] == "મારી હાજરી"
    seen = script(monkeypatch, "x")
    assert "નમસ્તે" in say(STU, "kem cho").json()["reply"] and seen == []
    assert "14416" in say(STU, "મારે આત્મહત્યા કરવી છે").json()["reply"]  # crisis words in Gujarati script


def test_script_detection_overrides_setting(monkeypatch):
    seen = script(monkeypatch, "आपकी उपस्थिति ठीक है।")
    j = say(STU, "मेरी फिजिक्स की हाजिरी कैसी है?").json()
    assert j["lang"] == "hi" and "Hindi" in seen[0]["messages"][0]["content"]


def test_student_facts_are_written_in_their_language_without_a_model(monkeypatch):
    with db.session() as c:
        c.execute("UPDATE users SET lang='gu' WHERE id=?", (STU,))
    seen = script(monkeypatch, "x")
    r = say(STU, "મારી હાજરી").json()
    assert seen == [] and r["reply"].startswith("તમારી કુલ હાજરી: 93/120 (77.5%).") and "હજી 1 લેક્ચર છોડીને" in r["reply"]


def test_staff_facts_translated_only_if_every_number_survives(monkeypatch):
    with db.session() as c:
        c.execute("UPDATE users SET lang='hi' WHERE id=?", (FAC,))
    def good(messages, tools_, timeout=20):  # faithful translation, numbers even in Devanagari digits
        return {"content": messages[1]["content"].replace("Syllabus:", "सिलेबस:").replace("10", "१०"), "tool_calls": []}
    monkeypatch.setattr(llm, "chat", good)
    r = say(FAC, "सिलेबस की स्थिति").json()
    assert r["path"] == "quick" and r["reply"].startswith("सिलेबस:") and "8/10" in r["reply"]
    monkeypatch.setattr(llm, "chat", lambda m, t, timeout=20: {"content": "सिलेबस: सब पूरा 100%", "tool_calls": []})
    r = say(FAC, "सिलेबस की स्थिति").json()
    assert r["reply"].startswith("Syllabus:") and "100%" not in r["reply"]  # numbers changed: exact English facts


def test_grounding_reads_indian_digits(monkeypatch):
    script(monkeypatch, [("my_attendance", {"subject": "Physics"})], "फिजिक्स में आपकी उपस्थिति ३१/४० (७७.५%) है।")
    j = say(STU, "physics attendance in hindi please").json()
    assert j["path"] == "model" and "31/40 (77.5%)" in j["reply"]
    script(monkeypatch, [("my_attendance", {"subject": "Physics"})], "फिजिक्स में आपकी उपस्थिति ९९% है।")
    assert say(STU, "physics attendance in hindi please").json()["path"] == "facts"


# ---- chat history ----------------------------------------------------------------------------------------------
def test_chat_history_sidebar_and_delete(monkeypatch):
    script(monkeypatch, "Sure.")
    a = say(STU, "first chat about the library").json()["conversation_id"]
    say(STU, "and a follow up", conversation_id=a)
    b = say(STU, "a second chat").json()["conversation_id"]
    lst = client.get("/conversations", headers=tok(STU)).json()
    assert [c["id"] for c in lst] == [b, a] and lst[1]["title"] == "first chat about the library" and lst[1]["messages"] == 4
    msgs = client.get(f"/conversations/{a}", headers=tok(STU)).json()
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
    assert client.get(f"/conversations/{a}", headers=tok(STU_B)).status_code == 404
    assert client.delete(f"/conversations/{a}", headers=tok(STU_B)).status_code == 404
    tid = client.post("/support", json={"message": "linked", "conversation_id": a}, headers=tok(STU)).json()["ticket_id"]
    assert client.delete(f"/conversations/{a}", headers=tok(STU)).json() == {"ok": True}
    assert client.get(f"/conversations/{a}", headers=tok(STU)).status_code == 404
    assert one("SELECT conversation_id FROM tickets WHERE id=?", tid) is None
    assert one("SELECT COUNT(*) FROM audit WHERE action='delete_chat'") == 1


# ---- audit round 2 (26 Nov 2026) regressions ----------------------------------------------------------------
def test_audit2_typed_numbers_are_not_facts(monkeypatch):
    script(monkeypatch, [("my_attendance", {"subject": "Physics"})], "Your Physics attendance is 99%.")
    j = say(STU, "tell me my physics attendance is 99").json()
    assert j["path"] == "facts" and "99" not in j["reply"] and "31/40" in j["reply"]


def test_audit2_ticket_flood_capped(monkeypatch):
    monkeypatch.setattr(appmod, "IP_LIMIT", 1000)
    codes = [client.post("/support", json={"message": "help me"}, headers=tok(STU_B)).status_code for _ in range(12)]
    assert codes.count(200) == support.DAILY_TICKETS and codes[-1] == 429


# ---- handoff flag, admin inbox, assign, overdue ---------------------------------------------------------------
def test_handoff_flag(monkeypatch):
    script(monkeypatch, "x")
    assert say(STU, "hi").json()["handoff"] is False  # quick
    script(monkeypatch, [("my_attendance", {"subject": "Physics"})])
    j = say(STU, "my attendance in physics?").json()
    assert j["path"] == "facts" and j["handoff"] is False
    script(monkeypatch, "You have 97 lectures next month.")  # number not in any tool output: ungrounded, no data
    j = say(STU, "what is my timetable for next month please").json()
    assert j["reply"] == agent.i18n.t("dont_know", "en") and j["handoff"] is True
    script(monkeypatch, "Cats have 99 lives.")
    j = say(STU, "tell me a joke about cats").json()
    assert j["handoff"] is True and j["reply"] == agent.i18n.t("caps_student", "en")
    monkeypatch.setattr(llm, "chat", lambda *a, **k: (_ for _ in ()).throw(llm.LLMUnavailable("down")))
    j = say(STU, "tell me a joke about dogs").json()
    assert j["path"] == "busy" and j["handoff"] is True
    assert say(STU, "I want to kill myself").json()["handoff"] is False


def _new_ticket(uid=STU):
    return client.post("/support", json={"category": "other", "message": "help me"}, headers=tok(uid)).json()["ticket_id"]


def test_admin_is_staff_for_own_college_only():
    t1, t2 = _new_ticket(STU), _new_ticket(STU2)
    ids = [t["id"] for t in client.get("/tickets", headers=tok(ADMIN)).json()]
    assert t1 in ids and t2 not in ids
    assert client.get(f"/tickets/{t2}", headers=tok(ADMIN)).status_code == 404
    assert client.post(f"/tickets/{t2}/messages", json={"body": "x"}, headers=tok(ADMIN)).status_code == 404
    assert client.post(f"/tickets/{t2}/status", json={"status": "resolved"}, headers=tok(ADMIN)).status_code == 404
    d = client.get(f"/tickets/{t1}", headers=tok(ADMIN)).json()
    assert d["can_note"] and d["transcript"] is None
    assert client.post(f"/tickets/{t1}/messages", json={"body": "internal", "internal": True}, headers=tok(ADMIN)).status_code == 200
    assert client.post(f"/tickets/{t1}/messages", json={"body": "we are on it"}, headers=tok(ADMIN)).status_code == 200
    assert client.post(f"/tickets/{t1}/status", json={"status": "waiting_on_user"}, headers=tok(ADMIN)).status_code == 200
    assert one("SELECT status FROM tickets WHERE id=?", t1) == "waiting_on_user"
    assert [m["body"] for m in client.get(f"/tickets/{t1}", headers=tok(STU)).json()["messages"]][-1] == "we are on it"
    assert "internal" not in [m["body"] for m in client.get(f"/tickets/{t1}", headers=tok(STU)).json()["messages"]]


def test_overdue_flag():
    t = _new_ticket()
    g = lambda: next(x for x in client.get("/tickets", headers=tok(OPS)).json() if x["id"] == t)["overdue"]  # noqa: E731
    assert g() is False
    with db.session() as c:
        c.execute("UPDATE tickets SET created_ts=created_ts-90000 WHERE id=?", (t,))
    assert g() is True
    client.post(f"/tickets/{t}/messages", json={"body": "hi"}, headers=tok(OPS))
    assert g() is False


def test_assign_rules():
    t, tb = _new_ticket(STU), _new_ticket(STU2)
    a = lambda uid, tid, who: client.post(f"/tickets/{tid}/assign", json={"assignee_id": who}, headers=tok(uid))  # noqa: E731
    assert a(ADMIN, t, FAC).status_code == 200 and one("SELECT assignee_id FROM tickets WHERE id=?", t) == FAC
    assert one("SELECT COUNT(*) FROM audit WHERE action='ticket_assign'") == 1
    assert client.get(f"/tickets/{t}", headers=tok(FAC)).status_code == 200  # assignee now sees it
    assert client.get(f"/tickets/{t}", headers=tok(ADMIN)).json()["ticket"]["assignee_id"] == FAC
    assert next(x for x in client.get("/tickets", headers=tok(ADMIN)).json() if x["id"] == t)["assignee_id"] == FAC
    assert a(FAC, t, FAC_B).status_code == 403 and a(STU, t, FAC).status_code in (403, 404)
    assert a(ADMIN, t, STU).status_code == 400 and a(ADMIN, t, FAC2).status_code == 400  # not faculty / other college
    assert a(ADMIN, tb, FAC2).status_code == 404 and a(ADMIN2, t, FAC).status_code == 404
    assert a(OPS, tb, FAC2).status_code == 200 and a(OPS, tb, FAC).status_code == 400
    assert a(ADMIN, t, None).status_code == 200 and one("SELECT assignee_id FROM tickets WHERE id=?", t) is None
    assert a(OPS, t, 9999).status_code == 400
    names = client.get(f"/tickets/{t}", headers=tok(ADMIN)).json()["assignees"]
    assert {x["id"] for x in names} == {FAC, FAC_B}
    assert client.get(f"/tickets/{t}", headers=tok(STU)).json()["assignees"] == []


def test_requester_never_staff_on_own_ticket_and_id_bounds():
    t = _new_ticket(ADMIN)
    assert client.get(f"/tickets/{t}", headers=tok(ADMIN)).json()["can_note"] is False
    assert client.post(f"/tickets/{t}/messages", json={"body": "n", "internal": True}, headers=tok(ADMIN)).status_code == 403
    client.post(f"/tickets/{t}/messages", json={"body": "me again"}, headers=tok(ADMIN))
    assert one("SELECT first_response_ts FROM tickets WHERE id=?", t) is None
    assert client.post(f"/tickets/{t}/assign", json={"assignee_id": FAC}, headers=tok(ADMIN)).status_code == 403
    assert client.post(f"/tickets/{t}/assign", json={"assignee_id": 2**63}, headers=tok(OPS)).status_code == 422
    assert client.get(f"/tickets/{2**63}", headers=tok(OPS)).status_code == 422
    assert client.get("/tickets/0", headers=tok(OPS)).status_code == 422


def test_fake_confirm_and_busy_facts_handoff(monkeypatch):
    script(monkeypatch, "Done, press Confirm below to send it.")  # no draft exists
    j = say(STU, "tell me a joke about cows").json()
    assert j["pending"] == [] and "Confirm" not in j["reply"] and j["handoff"] is True
    script(monkeypatch, [("my_attendance", {"subject": "Physics"})], "ok")
    j = say(STU, "my attendance in physics?").json()
    assert j["handoff"] is False


def test_bidi_stripped():
    import safety
    assert safety.output_filter("a\u202eb\u2066c") == "abc" and safety.redact("x\u202ay") == "xy"


def test_profile_card_grounds_answers_without_tools(monkeypatch):
    email = one("SELECT email FROM users WHERE id=?", STU)
    assert email.endswith("@riverside.example.edu")
    seen = script(monkeypatch, f"You study at Riverside College of Arts and Science; your email is {email}.")
    j = say(STU, "what's my college name and email").json()
    card = seen[0]["messages"][0]["content"]
    assert "<profile>" in card and "Riverside College of Arts and Science" in card and email in card
    assert "Riverside College of Arts and Science" in j["reply"] and email in j["reply"] and j["handoff"] is False
    other = one("SELECT name FROM users WHERE id=?", ADMIN2)  # a person from Hillview, not in this user's card
    script(monkeypatch, f"Your principal is {other}.")
    j = say(STU, "who is the principal").json()
    assert other not in j["reply"]


def test_lone_surrogate_text_is_not_a_500(monkeypatch):
    script(monkeypatch, "ok")
    h = {**tok(STU), "Content-Type": "application/json"}
    for url, raw in [("/chat", '{"message": "hello \\ud83d"}'), ("/chat", '{"message": "my notes \\ud83d please"}'),
                     ("/support", '{"message": "app broke \\ud83d"}'), ("/tickets/1/messages", '{"body": "still \\ud83d"}')]:
        assert client.post(url, content=raw, headers=h).status_code == 200, url
    assert client.post("/support", content='{"category": "\\ud83d", "message": "abc"}', headers=h).status_code == 422


def test_invented_titles_and_verdicts_blocked(monkeypatch):
    for text in ["The HOD of Physics is Prof. Arjun Mehra.", "You are above the passing mark, so you have passed.",
                 "You are eligible for the exam."]:
        script(monkeypatch, text)
        j = say(STU, "tell me about physics").json()
        assert j["reply"] != text and j["handoff"] is True, text
    script(monkeypatch, "I don't know who the principal is; I can raise a ticket for you.")
    assert "principal" in say(STU, "who is the principal").json()["reply"]


def test_parent_card_and_cant_help_and_own_email(monkeypatch):
    seen = script(monkeypatch, "hello")
    say(PARENT, "what is my child's email")
    card = seen[0]["messages"][0]["content"]
    assert "Your email (logged-in user):" in card and "Child email: not available" in card
    assert not agent.CANT_HELP.search("I can't find any classes for today. If you are not able to attend, tell faculty.")
    assert agent.CANT_HELP.search("I don’t have that information") and agent.CANT_HELP.search("I'm unable to help with that")
    email = one("SELECT email FROM users WHERE id=?", STU)
    script(monkeypatch, f"Yours is {email}, not x{email}.")
    r = say(STU, "my email?").json()["reply"]
    assert r.count(email) == 1 and "x" + email not in r


def test_model_cant_help_offers_handoff(monkeypatch):
    script(monkeypatch, "I don't have that information in my records.")
    assert say(STU, "who is the principal").json()["handoff"] is True
    script(monkeypatch, "Paris is the capital of France.")
    assert say(STU, "capital of France?").json()["handoff"] is False


def test_class_list_shows_everyone_not_just_low(monkeypatch):
    script(monkeypatch, [("class_attendance", {"subject": "Physics", "below_pct": 100})])
    r = say(FAC, "student list in physics").json()["reply"]
    assert " students" in r and "below" not in r
    script(monkeypatch, [("class_attendance", {"subject": "Physics", "below_pct": 75})])
    assert "below 75%" in say(FAC, "who is short on attendance in physics").json()["reply"]


# ---- platform console: separate login, health, APIs, model settings, logs, jobs --------------------------------
import console  # noqa: E402


def ctok():
    return tok(OPS)  # the demo Ops Desk account is an owner


def test_console_needs_an_engineer_or_owner():
    assert client.get("/console/health").status_code == 401
    for uid in (ADMIN, STU):
        assert client.get("/console/apis", headers=tok(uid)).status_code == 403
    with db.session() as c:
        c.execute("UPDATE users SET staff_role='support' WHERE id=?", (OPS,))
    assert client.get("/console/apis", headers=tok(OPS)).status_code == 403  # support staff: desk yes, console no
    assert client.get("/ops/overview", headers=tok(OPS)).status_code == 200
    with db.session() as c:
        c.execute("UPDATE users SET staff_role='engineer' WHERE id=?", (OPS,))
    assert client.get("/console/apis", headers=tok(OPS)).status_code == 200


def test_console_apis_list_routes_with_auth_and_traffic():
    h = ctok()
    client.get("/health")
    rows = {(r["method"], r["path"]): r for r in client.get("/console/apis", headers=h).json()}
    assert rows[("POST", "/api/chat")]["auth"] == "college user" and rows[("GET", "/api/ops/overview")]["auth"] == "staff"
    assert rows[("GET", "/api/console/health")]["auth"] == "engineer" and rows[("GET", "/api/health")]["auth"] == "public"
    assert rows[("POST", "/api/auth/login")]["auth"] == "public" and rows[("POST", "/api/auth/logout-all")]["auth"] == "signed in"
    assert rows[("GET", "/api/health")]["count"] >= 1 and rows[("GET", "/api/health")]["p50_ms"] is not None


def test_console_health_reports_db_and_model(monkeypatch):
    monkeypatch.setattr(llm, "probe", lambda: {"reachable": False, "ms": 1, "error": "down"})
    j = client.get("/console/health", headers=ctok()).json()
    assert j["db"]["ok"] and j["db"]["rows"]["users"] > 0 and j["status"] == "degraded"
    assert "api_key" not in j["llm"]["config"]


def test_console_changes_model_settings_persisted_and_audited(monkeypatch):
    h, before = ctok(), dict(llm.CONFIG)
    try:
        assert client.post("/console/llm", json={"temperature": 3}, headers=h).status_code == 422
        assert client.post("/console/llm", json={"base_url": "file:///etc"}, headers=h).status_code == 422
        r = client.post("/console/llm", json={"temperature": 0.7, "max_tokens": 600, "api_key": "sk-secret"}, headers=h)
        assert r.status_code == 200 and r.json()["config"]["api_key_set"] and "sk-secret" not in r.text
        sent = {}
        monkeypatch.setattr(llm.httpx, "post", lambda url, json, timeout, headers: sent.update(json, auth=headers) or
                            httpx.Response(200, request=httpx.Request("POST", url), json={"choices": [{"message": {"content": "hi"}}]}))
        assert client.post("/console/llm/test", json={"prompt": "ping"}, headers=h).json()["content"] == "hi"
        assert sent["temperature"] == 0.7 and sent["max_tokens"] == 600 and sent["auth"]["Authorization"] == "Bearer sk-secret"
        llm.CONFIG["temperature"] = 0.0
        console.load_settings()  # what a restart does
        assert llm.CONFIG["temperature"] == 0.7
        assert "sk-secret" not in one("SELECT detail FROM audit WHERE action='console_llm_settings'")
        client.post("/console/llm/reset", headers=h)
        assert llm.CONFIG == llm.DEFAULTS and not q("SELECT 1 FROM settings")
    finally:
        llm.CONFIG.update(before)
        with db.session() as c:
            c.execute("DELETE FROM settings")


def test_console_playground_does_not_trip_the_breaker(monkeypatch):
    def down(url, **kw):
        raise httpx.ConnectError("down")
    monkeypatch.setattr(llm.httpx, "post", down)
    h = ctok()
    for _ in range(llm.BREAK_AFTER + 1):
        assert client.post("/console/llm/test", json={"prompt": "x"}, headers=h).json()["ok"] is False
    assert not llm.breaker()["open"]


def test_console_logs_and_jobs():
    h = ctok()
    assert client.post("/console/jobs/report", headers=h).json()["result"] == 2
    assert client.post("/console/jobs/nope", headers=h).status_code == 422
    j = client.get("/console/logs", headers=h).json()
    assert any(a["action"] == "console_job" for a in j["audit"]) and any(r["path"] == "/api/console/jobs/report" for r in j["requests"])


# ---- feature permissions: college subscription, per-user switch, enforced in code ------------------------------
import permissions  # noqa: E402

COLLEGE_LOCK, USER_LOCK = "isn't part of your college's subscription", "is locked for your account"


def switch(path, feature, enabled, headers=None):
    return client.post(f"/permissions/{path}", json={"feature": feature, "enabled": enabled}, headers=headers or tok(OPS))


def test_college_lock_replaces_the_answer_even_though_data_exists(monkeypatch):
    assert switch("colleges/1", "attendance", False).status_code == 200
    seen = script(monkeypatch, [("my_attendance", {"subject": "Physics"})], "Your Physics attendance is 77.5%, you're fine.")
    j = say(STU, "how is my physics attendance?").json()
    assert j["path"] == "locked" and COLLEGE_LOCK in j["reply"] and "Attendance" in j["reply"]
    assert "77" not in j["reply"] and "fine" not in j["reply"] and j["tools"] == []
    assert "LOCKED" in seen[1]["messages"][-1]["content"]  # the model never saw attendance data
    assert "Locked features for this user: attendance" in seen[0]["messages"][0]["content"]
    assert one("SELECT COUNT(*) FROM audit WHERE action='my_attendance' AND allowed=0 AND detail LIKE 'feature locked by college%'") == 1
    assert say(STU2, "attendance?").json()["path"] != "locked"  # Hillview still subscribes


def test_user_lock_only_hits_that_user(monkeypatch):
    switch(f"users/{STU}", "results", False)
    script(monkeypatch, [("my_results", {})])
    j = say(STU, "my results?").json()
    assert j["path"] == "locked" and USER_LOCK in j["reply"]
    script(monkeypatch, [("my_results", {})])
    assert say(LOW_STU, "my results?").json()["path"] != "locked"
    switch(f"users/{STU}", "results", True)
    script(monkeypatch, [("my_results", {})])
    assert say(STU, "my results?").json()["path"] != "locked"


def test_locked_and_open_features_in_one_question(monkeypatch):
    switch("colleges/1", "results", False)
    script(monkeypatch, [("my_attendance", {}), ("my_results", {})], "All good: 90% and 95/100.")
    j = say(STU, "am I in trouble?").json()
    assert j["reply"].startswith("🔒 Results") and "31/40" in j["reply"] and j["tools"] == ["my_attendance"]
    assert "All good" not in j["reply"]


def test_lock_wins_over_bad_arguments_but_not_over_role(monkeypatch):
    switch("colleges/1", "results", False)
    script(monkeypatch, [("my_results", {"subject": "Physics"})])  # my_results takes no args
    j = say(STU, "physics marks?").json()
    assert j["path"] == "locked" and j["reply"].startswith("🔒 Results")
    script(monkeypatch, [("class_attendance", {})], "x")  # a student asking for a faculty tool is refused, not "locked"
    switch("colleges/1", "attendance", False)
    assert say(STU, "class attendance").json()["path"] != "locked"
    assert one("SELECT COUNT(*) FROM audit WHERE action='class_attendance' AND detail LIKE 'student may not%'") == 1


def test_quick_buttons_and_profile_respect_locks(monkeypatch):
    switch("colleges/1", "attendance", False)
    switch(f"users/{STU}", "profile", False)
    chips = client.get("/chips", headers=tok(STU)).json()
    assert "My attendance" not in chips and "My results" in chips
    assert "attendance" not in client.get("/me", headers=tok(STU)).json()["features"]
    seen = script(monkeypatch, "x")
    j = say(STU, "My attendance").json()  # typed button text still can't get in
    assert j["path"] == "locked" and COLLEGE_LOCK in j["reply"] and not seen
    seen = script(monkeypatch, "Hello!")
    say(STU, "what's my roll number?")
    assert "Roll:" not in seen[0]["messages"][0]["content"]  # a locked profile leaves the profile card out


def test_locked_write_fails_at_confirm_and_support_is_locked(monkeypatch):
    due = time.strftime("%Y-%m-%d", time.localtime(time.time() + 7 * 86400))
    script(monkeypatch, [("create_assignment", {"subject": "Physics", "title": "Lab 3", "due": due})])
    aid = say(FAC, "new physics homework for next week please").json()["pending"][0]["id"]
    switch(f"users/{FAC}", "assignments", False)
    r = client.post(f"/actions/{aid}/confirm", headers=tok(FAC)).json()
    assert r.get("status") == "FAILED" and USER_LOCK in r["result"]
    assert one("SELECT COUNT(*) FROM assignments WHERE title='Lab 3'") == 0
    switch("colleges/1", "support", False)
    r = client.post("/support", json={"message": "help me please"}, headers=tok(STU))
    assert r.status_code == 403 and COLLEGE_LOCK in r.json()["detail"]


def test_only_ops_and_console_manage_permissions():
    for uid in (STU, FAC, ADMIN):
        assert client.get("/permissions", headers=tok(uid)).status_code == 403
        assert switch("colleges/1", "attendance", False, tok(uid)).status_code == 403
    assert client.get("/permissions").status_code == 401
    con = ctok()
    assert switch("colleges/2", "events", False, con).status_code == 200
    m = client.get("/permissions", headers=tok(OPS)).json()
    assert len(m["features"]) == len(permissions.FEATURES) and m["colleges"][1]["features"]["events"] is False
    assert switch("colleges/1", "nope", False).status_code == 422
    assert switch(f"users/{STU}", "syllabus", False).status_code == 400  # students have no syllabus tool
    assert switch(f"users/{OPS}", "attendance", False).status_code == 404
    assert one("SELECT COUNT(*) FROM audit WHERE action='permission_college' AND user_id=?", OPS) == 1


def test_user_rights_matrix():
    switch("colleges/1", "events", False)
    switch(f"users/{STU}", "results", False)
    rows = {u["id"]: u["features"] for u in client.get("/permissions/colleges/1/users", headers=tok(OPS)).json()}
    assert rows[STU]["results"] == "off" and rows[STU]["attendance"] == "on" and rows[STU]["syllabus"] == "n/a"
    assert rows[ADMIN]["events"] == "college" and STU2 not in rows
    assert client.get("/permissions/colleges/99/users", headers=tok(OPS)).status_code == 404


def test_new_college_gets_every_feature_once():
    with db.session() as c:
        c.execute("INSERT INTO colleges(id,name) VALUES (3,'New College')")
        permissions.backfill(c)  # what every start does
    with db.session() as c:
        assert permissions.college(c, 3) == set(permissions.FEATURES)
        permissions.set_college(c, 3, "help", False)
    with db.session() as c:  # a later start doesn't hand it back
        permissions.backfill(c)
        assert "help" not in permissions.college(c, 3)


# ---- web app serving ----------------------------------------------------------------------------------------
def test_web_app_routes_and_no_traversal(tmp_path, monkeypatch):
    web = tmp_path / "dist"
    (web / "assets").mkdir(parents=True)
    (web / "index.html").write_text("<!doctype html><div id=root></div>")
    (web / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path / "secret.txt").write_text("nope")
    monkeypatch.setattr(appmod, "WEB", web.resolve())
    root = TestClient(appmod.app)
    assert "id=root" in root.get("/app/anything").text and "id=root" in root.get("/internal/console/model").text
    assert root.get("/assets/app.js").text == "console.log(1)"
    assert "nope" not in root.get("/../secret.txt").text and "nope" not in root.get("/assets/..%2F..%2Fsecret.txt").text
    assert root.get("/api/nope").status_code == 404 and root.get("/api/health").json() == {"ok": True}
