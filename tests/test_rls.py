"""Row-level security: the database itself keeps colleges apart, even when the SQL forgets to."""
import pytest

from test_app import ADMIN, OPS, STU, STU2, client, db, one, tok  # noqa: F401
from test_app import fresh  # noqa: F401  autouse fixture: reseed before every test

TABLES = ["classes", "notices", "events", "tickets", "college_features", "students", "subjects", "timetable",
          "attendance", "results", "syllabus", "assignments", "feedback"]


def visible(table, college):
    """What an unfiltered SELECT returns inside a college's request: the 'code forgot the WHERE' case."""
    with db.as_tenant(college), db.session() as c:
        return c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


@pytest.mark.parametrize("table", TABLES)
def test_unfiltered_select_sees_one_college(table):
    everything = visible(table, None)
    riverside, hillview = visible(table, 1), visible(table, 2)
    assert riverside + hillview == everything and riverside > 0
    assert visible(table, 99) == 0
    if table != "tickets":  # every seeded ticket is Riverside's
        assert riverside < everything


def test_writes_into_another_college_are_refused():
    with db.as_tenant(1), db.session() as c:
        with pytest.raises(db.IntegrityError.__mro__[1]):  # row-level security violation
            c.execute("INSERT INTO notices(college_id,audience,title,body,created_by,ts) VALUES (2,'all','x','y',2,0)")
    with db.as_tenant(1), db.session() as c:
        assert c.execute("UPDATE notices SET title='hacked' WHERE college_id=2").rowcount == 0
        assert c.execute("DELETE FROM attendance WHERE student_id IN (SELECT id FROM students WHERE user_id=?)", (STU2,)).rowcount == 0
    assert one("SELECT COUNT(*) FROM notices WHERE title='hacked'") == 0


def test_the_app_role_is_not_privileged():
    with db.session() as c:
        role, superuser, bypass = c.execute("SELECT current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname=current_user").fetchone()
    assert role == db.APP_ROLE and not superuser and not bypass  # otherwise every policy above would be skipped


def test_requests_run_as_their_college():
    """A college user's request carries their college into the database; staff and sign-in carry none."""
    import app as appmod
    seen = []
    real = db.session

    def spy():
        seen.append(db.tenant.get())
        return real()
    appmod.db.session, before = spy, appmod.db.session
    student, staff = tok(STU), tok(OPS)  # signing in itself runs with no college
    try:
        seen.clear()
        client.get("/chips", headers=student)
        assert seen and set(seen) == {1}
        seen.clear()
        client.get("/ops/overview", headers=staff)
        assert seen and set(seen) == {None}
    finally:
        appmod.db.session = before


def test_a_token_naming_another_college_is_refused():
    import auth
    import jwt
    good = tok(STU)["Authorization"][7:]
    claims = jwt.decode(good, options={"verify_signature": False})
    forged = auth.issue(claims["sub"], "app", 60, sid=claims["sid"], cid=2)  # even correctly signed
    assert client.get("/me", headers={"Authorization": f"Bearer {forged}"}).status_code == 401
