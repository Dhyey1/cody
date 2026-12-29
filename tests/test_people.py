"""College admin people API: authz, college walls, CSV dry run / all-or-nothing, admin guards, disable kills sessions."""
import pytest

from test_app import ADMIN, ADMIN2, FAC, OPS, PARENT, STU, STU2, client, db, one, tok  # noqa: F401
from test_app import fresh  # noqa: F401  autouse fixture: reseed before every test
from test_accounts import bearer, login

import mailer

HEAD = "name,email,role,class,roll\n"


def age(uid):
    with db.session() as c:
        c.execute("UPDATE one_time_codes SET created_ts=created_ts-120 WHERE user_id=?", (uid,))


def count():
    return one("SELECT count(*) FROM users")


def imp(csv, dry=True, who=ADMIN):
    return client.post(f"/people/import?dry_run={'true' if dry else 'false'}", json={"csv": csv}, headers=tok(who))


@pytest.mark.parametrize("who", [OPS, FAC, STU, PARENT])
def test_admin_only(who):
    assert client.get("/people", headers=tok(who)).status_code == 403
    assert client.post("/people/invite", json={"name": "x", "email": "x@y.zz", "role": "faculty"}, headers=tok(who)).status_code == 403
    assert client.patch(f"/people/{STU}", json={"status": "disabled"}, headers=tok(who)).status_code == 403
    assert client.get("/people/links", headers=tok(who)).status_code == 403
    assert imp(HEAD, who=who).status_code == 403


def test_list_scoped_and_filtered():
    rows = client.get("/people", headers=tok(ADMIN)).json()["items"]
    ids = {r["id"] for r in rows}
    assert STU in ids and ADMIN2 not in ids and OPS not in ids and STU2 not in ids
    first = one("SELECT name FROM users WHERE id=?", STU)[:5]
    s = client.get("/people?role=student&q=" + first, headers=tok(ADMIN)).json()["items"]
    assert any(r["id"] == STU and r["class_name"] and r["roll"] for r in s) and all(r["role"] == "student" for r in s)
    for typed in (first.lower(), first.upper()):  # people type names in any case
        assert any(r["id"] == STU for r in client.get("/people?q=" + typed, headers=tok(ADMIN)).json()["items"])
    assert client.get("/people?q=%25", headers=tok(ADMIN)).json() == {"items": [], "truncated": False}
    assert len(client.get("/people", headers=tok(ADMIN2)).json()["items"]) == 12  # LIKE wildcards are literal


def test_invite_student_and_errors():
    cls = one("SELECT class_id FROM students WHERE user_id=?", STU)
    r = client.post("/people/invite", json={"name": "New Kid", "email": "New@Kid.example.edu", "role": "student",
                                            "class_id": cls, "roll": "R9"}, headers=tok(ADMIN))
    assert r.status_code == 200
    assert one("SELECT status FROM users WHERE id=?", r.json()["id"]) == "invited"
    assert one("SELECT roll FROM students WHERE user_id=?", r.json()["id"]) == "R9"
    assert "set-password" in mailer.SENT[-1]["body"]
    body = {"name": "Dup", "email": "new@kid.example.edu", "role": "faculty"}
    assert client.post("/people/invite", json=body, headers=tok(ADMIN)).status_code == 409
    base = {"name": "A", "email": "a@b.example.edu", "role": "student"}
    other = one("SELECT id FROM classes WHERE college_id=2")
    for extra in ({}, {"class_id": cls}, {"class_id": other, "roll": "1"}, {"class_id": cls, "roll": "1", "name": "a\x07b"},
                  {"role": "ops"}):
        assert client.post("/people/invite", json=base | extra, headers=tok(ADMIN)).status_code == 422, extra


def test_import_dry_run_writes_nothing_and_sends_nothing():
    n, sent = count(), len(mailer.SENT)
    csv = HEAD + "A One,a1@x.example.edu,faculty,,\nB Two,b2@x.example.edu,student,FY-A,Q1\nbad,not-an-email,faculty,,\n"
    r = imp(csv).json()
    assert [x["ok"] for x in r["rows"]] == [True, True, False] and r["created"] == 0
    assert [x["line"] for x in r["rows"]] == [2, 3, 4]
    assert count() == n and len(mailer.SENT) == sent


def test_import_all_or_nothing_and_real_run():
    n = count()
    r = imp(HEAD + "A,a1@x.example.edu,faculty,,\nB,b1@x.example.edu,student,SY-CS,1\n", dry=False).json()
    assert r["created"] == 0 and r["rows"][1]["error"] and count() == n  # SY-CS belongs to college 2
    sent = len(mailer.SENT)
    r = imp(HEAD + "A,a1@x.example.edu,faculty,,\nB,b1@x.example.edu,student,FY-A,Q1\nC,c1@x.example.edu,parent,,\n", dry=False).json()
    assert r["created"] == 3 and count() == n + 3 and len(mailer.SENT) == sent + 3 and r["mail_failed"] == []
    assert one("SELECT college_id FROM users WHERE email='b1@x.example.edu'") == 1
    dup = imp(HEAD + "D,d1@x.example.edu,faculty,,\nE,D1@x.example.edu,faculty,,\nF,a1@x.example.edu,faculty,,\n").json()
    assert [x["ok"] for x in dup["rows"]] == [True, False, False]  # dup inside the file, dup of an existing account
    assert imp("name,email\nA,a@b.example.edu\n").status_code == 422
    assert imp(HEAD + "A,a@b.example.edu,ops,,\n").json()["rows"][0]["ok"] is False
    assert imp(HEAD + "A\x07,a@b.example.edu,faculty,,\n").json()["rows"][0]["ok"] is False
    big = HEAD + "".join(f"P{i},p{i}@x.example.edu,faculty,,\n" for i in range(501))
    assert imp(big).status_code == 422


def test_patch_walls_and_guards():
    h = tok(ADMIN)
    assert client.patch(f"/people/{STU2}", json={"status": "disabled"}, headers=h).status_code == 404  # other college
    assert client.patch(f"/people/{ADMIN2}", json={"role": "faculty"}, headers=h).status_code == 404
    assert client.patch(f"/people/{OPS}", json={"status": "disabled"}, headers=h).status_code == 404
    assert client.patch(f"/people/{ADMIN}", json={"status": "disabled"}, headers=h).status_code == 409  # self
    assert client.patch(f"/people/{ADMIN}", json={"role": "faculty"}, headers=h).status_code == 409
    assert client.patch(f"/people/{STU}", json={}, headers=h).status_code == 422
    assert client.patch(f"/people/{STU}", json={"role": "faculty"}, headers=h).status_code == 422
    assert one("SELECT status FROM users WHERE id=?", ADMIN) == "active"


def test_last_active_admin_guard():
    with db.session() as c:  # FAC becomes a second admin; ADMIN is then removed by FAC, leaving FAC the only one
        c.execute("UPDATE users SET role='admin' WHERE id=?", (FAC,))
    assert client.patch(f"/people/{ADMIN}", json={"status": "disabled"}, headers=tok(FAC)).status_code == 200
    assert client.patch(f"/people/{FAC}", json={"role": "faculty"}, headers=tok(FAC)).status_code == 409  # self
    with db.session() as c:  # a non-self actor cannot take the last one either: make ADMIN active again, FAC is the only other
        c.execute("UPDATE users SET status='active' WHERE id=?", (ADMIN,))
        c.execute("UPDATE users SET status='disabled' WHERE id=?", (FAC,))
    assert client.patch(f"/people/{ADMIN}", json={"role": "faculty"}, headers=tok(ADMIN)).status_code == 409
    assert one("SELECT count(*) FROM audit WHERE action='people_update'") == 1


def test_disable_revokes_sessions():
    h = bearer(login(STU))
    assert client.get("/me", headers=h).status_code == 200
    assert client.patch(f"/people/{STU}", json={"status": "disabled"}, headers=tok(ADMIN)).json() == {"ok": True}
    assert client.get("/me", headers=h).status_code == 401
    assert login(STU).status_code == 401
    assert client.patch(f"/people/{STU}", json={"status": "active"}, headers=tok(ADMIN)).status_code == 200
    assert login(STU).status_code == 200


def test_links():
    h = tok(ADMIN)
    rows = client.get("/people/links", headers=h).json()
    assert len(rows) == 10 and {"parent_id", "parent_name", "student_id", "student_name", "roll", "verified"} == set(rows[0])
    p = next(r for r in rows if not r["verified"])
    url = f"/people/links/{p['parent_id']}/{p['student_id']}"
    assert client.post(url, json={"verified": True}, headers=h).json() == {"ok": True}
    assert one("SELECT verified FROM parent_child WHERE parent_id=? AND student_id=?", p["parent_id"], p["student_id"]) == 1
    s2 = one("SELECT id FROM students WHERE user_id=?", STU2)
    assert client.post(f"/people/links/{p['parent_id']}/{s2}", json={"verified": True}, headers=h).status_code == 404
    assert client.post(url, json={"verified": True}, headers=tok(ADMIN2)).status_code == 404
    assert client.post(f"/people/links/{FAC}/{p['student_id']}", json={"verified": True}, headers=h).status_code == 404
    assert client.get("/people/links", headers=tok(ADMIN2)).json() == []


def test_no_admin_minting():
    h = tok(ADMIN)
    assert client.post("/people/invite", json={"name": "A", "email": "a@b.example.edu", "role": "admin"}, headers=h).status_code == 422
    assert imp(HEAD + "A,a@b.example.edu,admin,,\n", dry=False).json()["rows"][0]["ok"] is False
    assert client.patch(f"/people/{FAC}", json={"role": "admin"}, headers=h).status_code == 422
    assert one("SELECT role FROM users WHERE id=?", FAC) == "faculty"


def test_mail_failure_keeps_accounts_and_resend(monkeypatch):
    h = tok(ADMIN)
    real = mailer.send

    def boom(*a):
        raise OSError("smtp down")
    monkeypatch.setattr(mailer, "send", boom)
    r = client.post("/people/invite", json={"name": "A", "email": "a@b.example.edu", "role": "faculty"}, headers=h)
    assert r.status_code == 200 and r.json()["mail_failed"] == ["a@b.example.edu"]
    uid = r.json()["id"]
    assert imp(HEAD + "B,b@b.example.edu,parent,,\n", dry=False).json()["mail_failed"] == ["b@b.example.edu"]
    assert one("SELECT count(*) FROM users WHERE email='b@b.example.edu'") == 1
    assert client.post(f"/people/{uid}/resend", headers=h).status_code == 429  # just invited
    age(uid)
    assert client.post(f"/people/{uid}/resend", headers=h).json()["mail_failed"] == ["a@b.example.edu"]
    age(uid)
    monkeypatch.setattr(mailer, "send", real)
    assert client.post(f"/people/{uid}/resend", headers=h).json() == {"ok": True, "mail_failed": []}
    assert mailer.SENT[-1]["to"] == "a@b.example.edu"
    assert client.post(f"/people/{STU}/resend", headers=h).status_code == 404  # active, not invited
    assert client.post(f"/people/{STU2}/resend", headers=h).status_code == 404  # other college
    assert client.post(f"/people/{uid}/resend", headers=tok(FAC)).status_code == 403


def test_reenable_without_password_goes_back_to_invite():
    h = tok(ADMIN)
    uid = client.post("/people/invite", json={"name": "A", "email": "a@b.example.edu", "role": "faculty"}, headers=h).json()["id"]
    assert client.patch(f"/people/{uid}", json={"status": "active"}, headers=h).status_code == 409
    assert client.patch(f"/people/{uid}", json={"status": "disabled"}, headers=h).status_code == 200
    assert client.patch(f"/people/{uid}", json={"status": "active"}, headers=h).status_code == 200
    assert one("SELECT status FROM users WHERE id=?", uid) == "invited"


def test_csv_bom_header_ambiguous_class_bidi_email():
    r = imp("\ufeff Name , EMAIL,Role,Class,Roll\nA,a@b.example.edu,Faculty,,\n").json()
    assert r["rows"][0]["ok"]
    with db.session() as c:
        c.execute("INSERT INTO classes(college_id,name) VALUES (1,'FY-A')")
    r = imp(HEAD + "A,a@b.example.edu,student,FY-A,1\nB,b@b.example.edu,student,SY-X,1\n").json()
    assert [x["ok"] for x in r["rows"]] == [False, False]
    assert imp(HEAD + "A\u202eB,a@b.example.edu,faculty,,\n").json()["rows"][0]["ok"] is False
    for ch in "‎‏؜  ":
        assert imp(HEAD + f"A{ch}B,a@b.example.edu,faculty,,\n").json()["rows"][0]["ok"] is False
    assert imp(HEAD + "A,a‮@b.example.edu,faculty,,\n").json()["rows"][0]["ok"] is False
    for bad in ("a‮b@x.example.edu", "a‏b@x.example.edu", "a,b@x.example.edu", "a;b@x.example.edu", "a<b@x.example.edu", "a\x01@x.example.edu"):
        assert client.post("/people/invite", json={"name": "A", "email": bad, "role": "faculty"}, headers=tok(ADMIN)).status_code == 422, bad


def test_list_truncated():
    with db.session() as c:
        c.executemany("INSERT INTO users(college_id,role,name,email) VALUES (1,'parent',?,?)",
                      [(f"Bulk {i}", f"bulk{i}@x.example.edu") for i in range(200)])
    r = client.get("/people", headers=tok(ADMIN)).json()
    assert len(r["items"]) == 200 and r["truncated"] is True


def test_csv_class_lookup_case_insensitive():
    row = "A,a@b.example.edu,student,%s,1\n"
    assert imp(HEAD + row % "fy-a").json()["rows"][0]["ok"]
    with db.session() as c:
        c.execute("INSERT INTO classes(college_id,name) VALUES (1,'fy-a')")
    assert not imp(HEAD + row % "Fy-A").json()["rows"][0]["ok"]  # FY-A and fy-a are one name: ambiguous
