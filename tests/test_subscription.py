"""College admin subscription: read-only feature view, change requests become desk tickets."""
import pytest

from test_app import ADMIN, ADMIN2, FAC, OPS, PARENT, STU, client, db, one, tok  # noqa: F401
from test_app import fresh  # noqa: F401  autouse fixture: reseed before every test

import permissions

REQ = {"feature": "results", "note": "Please enable results for us."}


@pytest.mark.parametrize("who", [OPS, FAC, STU, PARENT])
def test_admin_only(who):
    assert client.get("/subscription", headers=tok(who)).status_code == 403
    assert client.post("/subscription/request", json=REQ, headers=tok(who)).status_code == 403
    assert one("SELECT count(*) FROM tickets WHERE summary LIKE 'Feature request%'") == 0
    assert client.get("/subscription").status_code in (401, 403)


def test_view_scoped_and_shows_disabled():
    with db.session() as c:
        permissions.set_college(c, 1, "results", False)
    a = client.get("/subscription", headers=tok(ADMIN)).json()
    assert a["college"]["id"] == one("SELECT college_id FROM users WHERE id=?", ADMIN)
    assert [f["key"] for f in a["features"]] == list(permissions.FEATURES)
    on = {f["key"]: f["enabled"] for f in a["features"]}
    assert on["results"] is False and on["attendance"] is True
    b = client.get("/subscription", headers=tok(ADMIN2)).json()
    assert b["college"]["id"] != a["college"]["id"]
    assert all(f["enabled"] for f in b["features"])


def test_no_write_route():
    for m in (client.put, client.patch, client.delete):
        assert m("/subscription", headers=tok(ADMIN)).status_code in (404, 405)
    assert client.post("/subscription", json={"results": True}, headers=tok(ADMIN)).status_code in (404, 405)


def test_request_creates_one_desk_ticket():
    r = client.post("/subscription/request", json=REQ, headers=tok(ADMIN))
    assert r.status_code == 200
    tid = r.json()["ticket_id"]
    row = one("SELECT summary FROM tickets WHERE id=?", tid)
    assert row == "Feature request: Results"
    assert one("SELECT category||assignee_id FROM tickets WHERE id=?", tid) is None  # assignee null -> desk
    assert one("SELECT body FROM ticket_messages WHERE ticket_id=?", tid) == REQ["note"]
    assert one("SELECT count(*) FROM audit WHERE action='subscription_request'") == 1
    desk = client.get("/tickets", headers=tok(OPS)).json()
    assert any(t["id"] == tid and t["desk"] for t in desk)
    assert not any(t["id"] == tid for t in client.get("/tickets", headers=tok(ADMIN2)).json())
    g = client.post("/subscription/request", json={"feature": None, "note": "Something new"}, headers=tok(ADMIN))
    assert one("SELECT summary FROM tickets WHERE id=?", g.json()["ticket_id"]) == "Feature request: general"


@pytest.mark.parametrize("body", [
    {"feature": "nope", "note": "x"}, {"feature": "results", "note": ""}, {"feature": "results", "note": "   "},
    {"feature": "results", "note": "x" * 501}, {"feature": "results", "note": "a\x07b"},
    {"feature": "results", "note": "a‮b"}, {"feature": "results", "note": "​​"},
    {"feature": "results", "note": "󠁁󠁂"}, {"feature": "results", "note": "<b></b>"}, {"feature": "results"}, {"note": 5}])
def test_validation(body):
    assert client.post("/subscription/request", json=body, headers=tok(ADMIN)).status_code == 422
    assert one("SELECT count(*) FROM tickets WHERE summary LIKE 'Feature request%'") == 0


def test_rate_limit_per_admin():
    for _ in range(5):
        assert client.post("/subscription/request", json=REQ, headers=tok(ADMIN)).status_code == 200
    assert client.post("/subscription/request", json=REQ, headers=tok(ADMIN)).status_code == 429
    assert one("SELECT count(*) FROM tickets WHERE summary LIKE 'Feature request%'") == 5
    assert client.post("/subscription/request", json=REQ, headers=tok(ADMIN2)).status_code == 200


def test_multiline_note_ok():
    r = client.post("/subscription/request", json={"feature": None, "note": "line one\r\n\tline two"}, headers=tok(ADMIN))
    assert r.status_code == 200
    assert "line two" in one("SELECT body FROM ticket_messages WHERE ticket_id=?", r.json()["ticket_id"])


def test_quota_counts_requests_not_summaries():
    for _ in range(3):  # ordinary tickets neither use up nor fake the quota
        client.post("/support", json={"category": "other", "message": "help me"}, headers=tok(ADMIN))
    with db.session() as c:
        c.execute("UPDATE tickets SET summary='Feature request: x'")
    for _ in range(5):
        assert client.post("/subscription/request", json=REQ, headers=tok(ADMIN)).status_code == 200
    assert client.post("/subscription/request", json=REQ, headers=tok(ADMIN)).status_code == 429


def test_platform_ticket_ops_only_for_other_admins():
    with db.session() as c:
        c.execute("UPDATE users SET role='admin' WHERE id=?", (FAC,))  # a 2nd admin of the same college
    tid = client.post("/subscription/request", json=REQ, headers=tok(ADMIN)).json()["ticket_id"]
    assert one("SELECT platform FROM tickets WHERE id=?", tid) == 1
    assert one("SELECT platform FROM tickets WHERE id<>?  ORDER BY id DESC LIMIT 1", tid) == 0
    other = tok(FAC)
    assert not any(t["id"] == tid for t in client.get("/tickets", headers=other).json())
    assert client.get(f"/tickets/{tid}", headers=other).status_code == 404
    assert client.post(f"/tickets/{tid}/messages", json={"body": "x"}, headers=other).status_code == 404
    assert client.post(f"/tickets/{tid}/status", json={"status": "resolved"}, headers=other).status_code == 404
    assert client.post(f"/tickets/{tid}/assign", json={"assignee_id": None}, headers=other).status_code == 404
    mine = client.get("/tickets", headers=tok(ADMIN)).json()
    assert any(t["id"] == tid and t["mine"] for t in mine)
    d = client.get(f"/tickets/{tid}", headers=tok(ADMIN)).json()
    assert d["can_note"] is False and d["transcript"] is None
    assert client.post(f"/tickets/{tid}/messages", json={"body": "internal", "internal": True}, headers=tok(ADMIN)).status_code == 403
    assert client.post(f"/tickets/{tid}/messages", json={"body": "more info"}, headers=tok(ADMIN)).status_code == 200
    assert client.post(f"/tickets/{tid}/assign", json={"assignee_id": None}, headers=tok(ADMIN)).status_code == 403
    assert client.post(f"/tickets/{tid}/messages", json={"body": "on it"}, headers=tok(OPS)).status_code == 200
    assert one("SELECT status FROM tickets WHERE id=?", tid) == "waiting_on_user"
    assert one("SELECT first_response_ts FROM tickets WHERE id=?", tid) is not None
    assert any(t["id"] == tid and t["desk"] for t in client.get("/tickets", headers=tok(OPS)).json())


def test_platform_ticket_cannot_be_assigned_to_faculty():
    with db.session() as c:
        c.execute("UPDATE users SET role='faculty' WHERE id=?", (FAC,))
    tid = client.post("/subscription/request", json=REQ, headers=tok(ADMIN)).json()["ticket_id"]
    r = client.post(f"/tickets/{tid}/assign", json={"assignee_id": FAC}, headers=tok(OPS))
    assert r.status_code == 400 and "platform" in r.text
    assert client.get(f"/tickets/{tid}", headers=tok(OPS)).json()["assignees"] == []
    assert not any(t["id"] == tid for t in client.get("/tickets", headers=tok(FAC)).json())
