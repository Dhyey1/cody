"""Insights: admin only, own college only, zero-filled days, no user ids in unanswered."""
import time

import pytest

from test_app import ADMIN, ADMIN2, FAC, OPS, PARENT, STU, STU2, client, db, one, tok  # noqa: F401
from test_app import fresh  # noqa: F401  autouse fixture: reseed before every test


def get(days=None, who=ADMIN):
    return client.get("/insights" + (f"?days={days}" if days is not None else ""), headers=tok(who))


def chat(uid, role, text, rating=None, tools=None, ts=None):
    with db.session() as c:
        cv = c.execute("SELECT id FROM ai_conversations WHERE user_id=?", (uid,)).fetchone()
        cv = cv[0] if cv else c.execute("INSERT INTO ai_conversations(user_id,created_ts) VALUES (?,?)", (uid, time.time())).lastrowid
        c.execute("INSERT INTO ai_messages(conversation_id,role,content,ts,tools,rating) VALUES (?,?,?,?,?,?)",
                  (cv, role, text, ts or time.time(), tools, rating))


@pytest.mark.parametrize("who", [OPS, FAC, STU, PARENT])
def test_admin_only(who):
    assert get(who=who).status_code == 403


def test_days_validation_and_zero_fill():
    for bad in (0, 1, 8, 365, "x"):
        assert get(bad).status_code == 422, bad
    assert get().json()["days"] == 30
    for d in (7, 30, 90):
        r = get(d); assert r.status_code == 200, r.text; r = r.json()
        pd = r["per_day"]
        assert len(pd) == d and [x["date"] for x in pd] == sorted(x["date"] for x in pd) and not any(x["messages"] for x in pd)
    chat(STU, "user", "hi")
    chat(STU, "user", "old", ts=time.time() - 40 * 86400)
    assert get(7).json()["per_day"][-1]["messages"] == 1
    assert get(90).json()["messages"]["total"] == 2 and get(30).json()["messages"]["total"] == 1


def test_counts_and_tenant_isolation():
    chat(STU, "user", "q")
    chat(STU, "assistant", "a", rating=1, tools="my_results,my_schedule")
    chat(STU, "assistant", "a2", rating=-1, tools="my_results")
    chat(STU2, "user", "other college")  # college 2
    chat(STU2, "assistant", "x", rating=-1, tools="secret_tool")
    r = get().json()
    assert r["messages"] == {"total": 1, "thumbs_up": None, "thumbs_down": None}
    assert r["users"]["active"] == 1 and r["users"]["total"] == one("SELECT count(*) FROM users WHERE college_id=1")
    assert r["top_tools"] == [{"tool": "my_results", "count": 2}, {"tool": "my_schedule", "count": 1}]
    r2 = get(who=ADMIN2).json()
    assert r2["messages"]["total"] == 1 and r2["messages"]["thumbs_down"] is None and r2["top_tools"] == [{"tool": "secret_tool", "count": 1}]


def test_unanswered_grouped_redacted_no_ids():
    now = time.time()
    with db.session() as c:
        c.executemany("INSERT INTO ai_unanswered(college_id,role,question,ts) VALUES (?,?,?,?)", [
            (1, "student", "Hostel  mess menu", now - 20), (1, "parent", "hostel mess MENU", now - 10),
            (1, "student", "mail bob@example.com <b>see</b> http://evil.example/x", now - 6),
            (1, "student", "mail bob@example.com <b>see</b> http://evil.example/x", now - 5),
            (1, "student", "Ravi Kumar roll 42 fee", now - 4),  # one-off: may name a person, hidden
            (1, "student", "x" * 500, now - 3), (1, "student", "x" * 500, now - 2),
            (2, "student", "other college q", now), (2, "student", "other college q", now)])
    r = get().json()["unanswered"]
    assert len(r) == 3 and [x["last_ts"] for x in r] == sorted((x["last_ts"] for x in r), reverse=True)
    assert {x["count"] for x in r} == {2} and any(x["text"] == "Hostel mess menu" for x in r)
    assert max(len(x["text"]) for x in r) <= 120
    s = str(r)
    for bad in ("bob@example.com", "<b>", "evil.example", "Ravi", "other college"):
        assert bad not in s, bad
    assert all(set(x) == {"text", "count", "last_ts"} for x in r)


def test_thumbs_hidden_when_few_and_total_matches_days():
    chat(STU, "user", "q")
    chat(STU, "assistant", "a", rating=1)
    chat(STU, "assistant", "b", rating=-1)
    m = get().json()["messages"]
    assert m["thumbs_up"] is None and m["thumbs_down"] is None
    chat(STU, "assistant", "c", rating=1)
    m = get().json()["messages"]
    assert (m["thumbs_up"], m["thumbs_down"]) == (2, 1)
    chat(STU, "user", "future", ts=time.time() + 3600)
    r = get().json()
    assert r["messages"]["total"] == sum(x["messages"] for x in r["per_day"]) == 1


def test_tickets_scoped():
    now = time.time()
    with db.session() as c:
        c.execute("DELETE FROM ticket_messages")
        c.execute("DELETE FROM tickets")
        c.executemany("INSERT INTO tickets(college_id,user_id,category,summary,status,created_ts,updated_ts,first_response_ts) "
                      "VALUES (?,?,?,?,?,?,?,?)", [
            (1, STU, "bug", "a", "open", now - 3 * 86400, now, None),
            (1, STU, "bug", "b", "open", now - 60, now, None),
            (1, STU, "bug", "c", "waiting_on_user", now - 7200, now, now - 3600),
            (1, STU, "bug", "d", "resolved", now - 7200, now, now - 7200 + 600),
            (2, STU2, "bug", "e", "open", now - 3 * 86400, now, None)])
    assert get().json()["tickets"] == {"scope": "all_time", "open": 2, "waiting_on_user": 1, "resolved": 1, "median_first_response_min": 35.0, "over_sla": 1}
    assert get(who=ADMIN2).json()["tickets"]["median_first_response_min"] is None
