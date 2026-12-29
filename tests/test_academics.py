"""Academics admin API: authz, college walls, CSV dry run / all-or-nothing / upsert / duplicates."""
import pytest

from test_app import ADMIN, ADMIN2, FAC, FAC2, OPS, PARENT, STU, client, db, one, q, tok  # noqa: F401
from test_app import fresh  # noqa: F401  autouse fixture: reseed before every test

SH = "class,subject,faculty_email\n"
TH = "class,weekday,slot,subject\n"


def imp(kind, csv, dry=True, who=ADMIN):
    return client.post(f"/academics/import?kind={kind}&dry_run={'true' if dry else 'false'}", json={"csv": csv}, headers=tok(who))


def email(uid):
    return one("SELECT email FROM users WHERE id=?", uid)


def snap():
    return q("SELECT * FROM subjects ORDER BY id"), q("SELECT * FROM timetable ORDER BY 1,2,3"), one("SELECT count(*) FROM audit WHERE action!='login'")


@pytest.mark.parametrize("who", [OPS, FAC, STU, PARENT])
def test_admin_only(who):
    h = tok(who)
    assert client.get("/academics/classes", headers=h).status_code == 403
    assert client.post("/academics/classes", json={"name": "Z"}, headers=h).status_code == 403
    assert client.get("/academics/subjects", headers=h).status_code == 403
    assert imp("subjects", SH, who=who).status_code == 403
    assert imp("timetable", TH, dry=False, who=who).status_code == 403


def test_classes_and_idor():
    r = client.get("/academics/classes", headers=tok(ADMIN)).json()
    assert [x["name"] for x in r] == ["FY-A", "FY-B"] and r[0]["student_count"] > 0
    assert client.post("/academics/classes", json={"name": "fy-a"}, headers=tok(ADMIN)).status_code == 409
    assert client.post("/academics/classes", json={"name": "FY-A"}, headers=tok(ADMIN2)).status_code == 200  # other college may reuse it
    for bad in ("", "  ", "x" * 81, "a\x07b", "a‮b"):
        assert client.post("/academics/classes", json={"name": bad}, headers=tok(ADMIN)).status_code == 422, bad
    new = client.post("/academics/classes", json={"name": " TY-A "}, headers=tok(ADMIN)).json()["id"]
    assert one("SELECT name FROM classes WHERE id=?", new) == "TY-A" and one("SELECT count(*) FROM audit WHERE action='class_add'") == 2
    foreign = one("SELECT id FROM classes WHERE college_id=2 AND name='SY-CS'")
    assert client.get(f"/academics/subjects?class_id={foreign}", headers=tok(ADMIN)).status_code == 404
    assert client.get("/academics/subjects?class_id=0", headers=tok(ADMIN)).status_code == 422


def test_subjects_list_scoped():
    rows = client.get("/academics/subjects", headers=tok(ADMIN)).json()
    assert rows and {r["class_name"] for r in rows} <= {"FY-A", "FY-B"} and all(r["faculty_name"] for r in rows)
    cid = rows[0]["class_id"]
    assert {r["class_id"] for r in client.get(f"/academics/subjects?class_id={cid}", headers=tok(ADMIN)).json()} == {cid}


def test_subjects_import_dry_run_writes_nothing_then_upserts():
    before = snap()
    csv = "﻿" + " Class , SUBJECT ,Faculty_Email\n" + f"FY-A,Chemistry 2,{email(FAC)}\nFY-A,Physics,{email(FAC)}\nNope,X,{email(FAC)}\n"
    r = imp("subjects", csv).json()
    assert [x["ok"] for x in r["rows"]] == [True, True, False] and r["created"] == r["updated"] == 0  # a failing row: no counts
    assert snap() == before
    assert imp("subjects", csv, dry=False).json()["rows"][2]["error"] and snap() == before  # all-or-nothing
    ok = SH + f"FY-A,Chemistry 2,{email(FAC)}\nFY-A,Physics,{email(FAC)}\n"
    n = one("SELECT count(*) FROM subjects")
    r = imp("subjects", ok, dry=False).json()
    assert (r["created"], r["updated"]) == (1, 1) and one("SELECT count(*) FROM subjects") == n + 1
    assert one("SELECT faculty_id FROM subjects WHERE name='Physics' AND class_id=1") == FAC
    assert one("SELECT count(*) FROM audit WHERE action='subjects_import'") == 1
    assert imp("subjects", ok, dry=False).json()["created"] == 0  # idempotent


def test_subjects_import_rejects():
    other_fac = email(FAC2)
    stu = email(STU)
    csv = (SH + f"FY-A,A,{other_fac}\nFY-A,B,{stu}\nFY-A,C,nobody@x.example.edu\nFY-A,D,{email(FAC)}\nFY-A,D,{email(FAC)}\n"
           f"FY-A,,{email(FAC)}\nFY-A,E\x07,{email(FAC)}\n")
    r = imp("subjects", csv, dry=False)
    assert [x["ok"] for x in r.json()["rows"]] == [False, False, False, True, False, False, False]
    assert "Duplicate" in r.json()["rows"][4]["error"]
    assert one("SELECT count(*) FROM subjects WHERE name IN ('A','B','C','D')") == 0
    with db.session() as c:
        c.execute("UPDATE users SET status='disabled' WHERE id=?", (FAC,))
    assert not imp("subjects", SH + f"FY-A,Z,{email(FAC)}\n").json()["rows"][0]["ok"]


def test_timetable_import_upsert_and_errors():
    cid = one("SELECT id FROM classes WHERE name='FY-A'")
    names = [r[0] for r in q("SELECT name FROM subjects WHERE class_id=? ORDER BY id", cid)]
    a, b = names[0], names[1]
    sid = lambda n: one("SELECT id FROM subjects WHERE class_id=? AND name=?", cid, n)  # noqa: E731
    before = snap()
    csv = TH + f"FY-A,Mon,23:00-23:30,{a}\nFY-A,6,23:00-23:30,{b}\nFY-A,Sunday,x,{a}\n"
    r = imp("timetable", csv).json()
    assert all(x["ok"] for x in r["rows"]) and snap() == before
    r = imp("timetable", csv, dry=False).json()
    assert (r["created"], r["updated"]) == (3, 0)
    assert one("SELECT subject_id FROM timetable WHERE class_id=? AND weekday=0 AND slot='23:00-23:30'", cid) == sid(a)
    r = imp("timetable", TH + f"FY-A,monday,23:00-23:30,{b}\n", dry=False).json()  # upsert on the key
    assert (r["created"], r["updated"]) == (0, 1)
    assert one("SELECT subject_id FROM timetable WHERE class_id=? AND weekday=0 AND slot='23:00-23:30'", cid) == sid(b)
    mid = snap()
    bad = (TH + f"FY-A,1,s1,{a}\nFY-A,1,s1,{b}\nFY-A,7,s2,{a}\nFY-A,Funday,s2,{a}\nFY-A,2,,{a}\nFY-A,2,s3,NoSuch\nFY-B,2,s3,{a}\nFY-A,2,s4\x01,{a}\n")
    r = imp("timetable", bad, dry=False).json()
    assert [x["ok"] for x in r["rows"]] == [True, False, False, False, False, False, False, False]
    assert snap() == mid
    foreign_subject = one("SELECT name FROM subjects WHERE class_id=(SELECT id FROM classes WHERE college_id=2)")
    assert not imp("timetable", TH + f"FY-A,3,s5,{foreign_subject}\n").json()["rows"][0]["ok"]


def test_import_limits_and_scope():
    assert imp("subjects", "a,b,c\n").status_code == 422  # wrong header
    assert imp("subjects", SH).status_code == 422  # no rows
    assert imp("bogus", SH).status_code == 422
    assert imp("subjects", SH + f"FY-A,S,{email(FAC)}\n" * 501).status_code == 422
    assert imp("subjects", "x" * (256 * 1024 + 1)).status_code == 422
    # other college's admin can't see this college's classes
    r = imp("subjects", SH + f"FY-A,S,{email(FAC2)}\n", who=ADMIN2).json()
    assert not r["rows"][0]["ok"]


def test_case_insensitive_and_weekday_forms():
    cid = one("SELECT id FROM classes WHERE name='FY-A'")
    name = q("SELECT name FROM subjects WHERE class_id=? ORDER BY id", cid)[0][0]
    n = one("SELECT count(*) FROM subjects")
    r = imp("subjects", SH + f"fy-a,{name.upper()},{email(FAC)}\nFY-A,{name.lower()},{email(FAC)}\n", dry=False).json()
    assert not r["rows"][1]["ok"] and "Duplicate" in r["rows"][1]["error"] and one("SELECT count(*) FROM subjects") == n
    r = imp("subjects", SH + f"fy-a,{name.upper()},{email(FAC)}\n", dry=False).json()
    assert (r["created"], r["updated"]) == (0, 1) and one("SELECT count(*) FROM subjects") == n
    days = ["Tues", "Thur", "thurs", "TUE", "\u0663", "7"]
    rows = "".join(f"FY-A,{d},s{i},{name.upper()}\n" for i, d in enumerate(days))
    r = imp("timetable", TH + rows).json()
    assert [x["ok"] for x in r["rows"]] == [True] * 4 + [False] * 2 and r["created"] == 0
    r = imp("timetable", TH + "".join(rows.splitlines(True)[:4]), dry=False).json()
    assert r["created"] == 4 and sorted(x[0] for x in q("SELECT weekday FROM timetable WHERE slot LIKE 's_'")) == [1, 1, 3, 3]


def test_oversized_csv_field_is_422_not_500():
    big = "x" * 140000
    assert imp("subjects", SH + f"FY-A,{big},a@b.zz\n").status_code == 422
    assert client.post("/people/import", json={"csv": "name,email,role\n" + big + ",a@b.zz,faculty\n"}, headers=tok(ADMIN)).status_code == 422
