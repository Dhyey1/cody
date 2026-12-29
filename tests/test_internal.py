"""Internal team: colleges, plans, suspension, staff, ready-made replies, audit search, the release check and its gate."""
import json
import sys

import pytest

from test_app import ADMIN, OPS, STU, STU2, client, db, llm, one, q, tok  # noqa: F401
from test_app import fresh  # noqa: F401  autouse fixture: reseed before every test

import console
import mailer
import permissions


def as_role(role):
    with db.session() as c:
        c.execute("UPDATE users SET staff_role=? WHERE id=?", (role, OPS))
    return tok(OPS)


def plan_id(name):
    return one("SELECT id FROM plans WHERE name=?", name)


def features(college):
    with db.session() as c:
        return permissions.college(c, college)


def new_staff(role="support"):
    with db.session() as c:
        return c.execute("INSERT INTO users(role,name,email,staff_role) VALUES ('ops','Sam Staff','sam@platform.example.edu',?)",
                         (role,)).lastrowid


# ---- plans and colleges ----------------------------------------------------------------------------------------
def test_create_college_on_a_plan_with_its_first_admin():
    h = tok(OPS)
    r = client.post("/internal/colleges", headers=h, json={"name": "Lakeside College", "plan_id": plan_id("Essentials"),
                                                          "admin_name": "Dr. Meera Iyer", "admin_email": "meera@lakeside.example.edu"})
    assert r.status_code == 200
    cid, admin = r.json()["id"], r.json()["admin_id"]
    assert features(cid) == {"help", "support", "profile", "notices", "timetable", "knowledge"}
    assert one("SELECT role FROM users WHERE id=?", admin) == "admin" and one("SELECT college_id FROM users WHERE id=?", admin) == cid
    assert mailer.SENT[-1]["to"] == "meera@lakeside.example.edu" and "/app/set-password?token=" in mailer.SENT[-1]["body"]
    row = next(c for c in client.get("/internal/colleges", headers=h).json() if c["id"] == cid)
    assert row["plan"] == "Essentials" and row["status"] == "active" and row["custom"] is False and row["admins"] == 1
    again = {"name": "lakeside college", "plan_id": plan_id("Essentials"), "admin_name": "X Y", "admin_email": "x@y.example.edu"}
    assert client.post("/internal/colleges", headers=h, json=again).status_code == 409
    assert client.post("/internal/colleges", headers=h, json={**again, "name": "Other", "admin_email": "meera@lakeside.example.edu"}).status_code == 409
    assert client.post("/internal/colleges", headers=h, json={**again, "name": "Other", "plan_id": 999}).status_code == 404
    assert one("SELECT COUNT(*) FROM colleges") == 3  # the refused ones left nothing behind


def test_plan_change_and_hand_edits():
    h = tok(OPS)
    client.patch("/internal/colleges/2", headers=h, json={"plan_id": plan_id("Standard")})
    assert "syllabus" not in features(2) and "attendance" in features(2)
    client.post("/permissions/colleges/2", headers=h, json={"feature": "syllabus", "enabled": True})
    assert next(c for c in client.get("/internal/colleges", headers=h).json() if c["id"] == 2)["custom"] is True
    r = client.patch(f"/internal/plans/{plan_id('Standard')}", headers=h,
                     json={"features": ["help", "support", "profile", "notices", "timetable", "knowledge", "attendance", "results"]})
    assert r.json()["colleges_updated"] == 1 and "assignments" not in features(2) and "syllabus" not in features(2)


def test_plan_rules():
    h = tok(OPS)
    assert client.post("/internal/plans", headers=h, json={"name": "Odd", "features": ["help", "teleport"]}).status_code == 422
    assert client.post("/internal/plans", headers=h, json={"name": "Odd", "features": []}).status_code == 422
    assert client.post("/internal/plans", headers=h, json={"name": "standard", "features": ["help"]}).status_code == 409
    pid = client.post("/internal/plans", headers=h, json={"name": "Docs only", "features": ["knowledge", "help", "help"]}).json()["id"]
    assert one("SELECT features FROM plans WHERE id=?", pid) == ["help", "knowledge"]
    assert client.delete(f"/internal/plans/{plan_id('Complete')}", headers=h).status_code == 409  # colleges are on it
    assert client.delete(f"/internal/plans/{pid}", headers=h).status_code == 200


def test_who_may_do_what():
    support = as_role("support")
    assert client.get("/internal/colleges", headers=support).status_code == 200
    assert client.get("/internal/staff", headers=support).status_code == 200
    assert client.patch("/internal/colleges/2", headers=support, json={"status": "suspended"}).status_code == 403
    assert client.post("/internal/plans", headers=support, json={"name": "X", "features": ["help"]}).status_code == 403
    engineer = as_role("engineer")
    assert client.patch("/internal/colleges/2", headers=engineer, json={"name": "Hillview Institute"}).status_code == 200
    assert client.patch(f"/internal/staff/{new_staff()}", headers=engineer, json={"status": "disabled"}).status_code == 403
    for uid in (ADMIN, STU):
        assert client.get("/internal/colleges", headers=tok(uid)).status_code == 403


def test_suspending_a_college_shuts_it_out():
    student = tok(STU2)
    assert client.get("/me", headers=student).status_code == 200
    client.patch("/internal/colleges/2", headers=tok(OPS), json={"status": "suspended"})
    assert client.get("/me", headers=student).status_code == 401                       # live sessions end now
    r = client.post("/auth/login", json={"email": one("SELECT email FROM users WHERE id=?", STU2), "password": "campus-demo-2026"})
    assert r.status_code == 403 and "paused" in r.json()["detail"]
    assert client.post("/login", json={"user_id": STU2}).status_code == 403            # every way in
    assert client.get("/me", headers=tok(STU)).status_code == 200                      # other colleges carry on
    client.patch("/internal/colleges/2", headers=tok(OPS), json={"status": "active"})
    assert client.get("/me", headers=tok(STU2)).status_code == 200


# ---- staff -----------------------------------------------------------------------------------------------------
def test_staff_management():
    h, sam = tok(OPS), new_staff()
    with db.session() as c:
        c.execute("UPDATE users SET totp_secret='JBSWY3DPEHPK3PXP' WHERE id=?", (sam,))
    row = next(s for s in client.get("/internal/staff", headers=h).json() if s["id"] == sam)
    assert row["two_step"] is True and "totp_secret" not in row
    assert client.patch(f"/internal/staff/{sam}", headers=h, json={"staff_role": "engineer"}).status_code == 200
    assert client.post(f"/internal/staff/{sam}/reset-two-step", headers=h).status_code == 200
    assert one("SELECT totp_secret FROM users WHERE id=?", sam) is None
    assert client.patch(f"/internal/staff/{OPS}", headers=h, json={"staff_role": "support"}).status_code == 409  # not yourself
    assert client.patch(f"/internal/staff/{STU}", headers=h, json={"status": "disabled"}).status_code == 404     # not staff


def test_owners_demoting_each_other_at_once_leave_one():
    """Nobody can change their own account, so 'no owner left' needs a race: Sam's request to demote Ops passed the
    owner check just before Ops demoted Sam. The rule is checked inside the locked write, so the second one is refused."""
    import internal
    sam = new_staff("owner")
    with db.session() as c:  # Ops's request landed first: Sam is no longer an owner
        c.execute("UPDATE users SET staff_role='support' WHERE id=?", (sam,))
    with pytest.raises(internal.HTTPException) as e:  # Sam's request, already past the gate as an owner
        internal.edit_staff(OPS, internal.StaffEdit(staff_role="support"), {"id": sam, "role": "ops", "college_id": None, "staff_role": "owner"})
    assert e.value.status_code == 409 and one("SELECT staff_role FROM users WHERE id=?", OPS) == "owner"


# ---- ready-made replies, audit search ----------------------------------------------------------------------------
def test_ready_made_replies():
    h = tok(OPS)
    seeded = client.get("/internal/replies", headers=h).json()
    assert {r["title"] for r in seeded} >= {"Password reset"}
    rid = client.post("/internal/replies", headers=h, json={"title": "Exam dates", "body": "Exam dates are on the notices page."}).json()["id"]
    assert client.put(f"/internal/replies/{rid}", headers=h, json={"title": "Exam dates", "body": "See Notices."}).status_code == 200
    assert client.delete(f"/internal/replies/{rid}", headers=h).status_code == 200
    assert client.delete(f"/internal/replies/{rid}", headers=h).status_code == 404
    assert client.get("/internal/replies", headers=tok(ADMIN)).status_code == 403


def test_audit_search():
    h = tok(OPS)
    client.patch("/internal/colleges/2", headers=h, json={"name": "Hillview Institute 100%_"})
    j = client.get("/console/logs?action=college_edit", headers=h).json()
    assert j["audit"] and all(a["action"] == "college_edit" for a in j["audit"]) and "college_edit" in j["actions"]
    assert client.get("/console/logs?q=100%25_", headers=h).json()["audit"]          # % and _ are literal
    assert client.get("/console/logs?q=zzz-none", headers=h).json()["audit"] == []
    denied = client.get("/console/logs?allowed=0", headers=h).json()["audit"]
    assert all(a["allowed"] == 0 for a in denied)
    first = client.get("/console/logs", headers=h).json()["audit"]
    older = client.get(f"/console/logs?before={first[-1]['id']}", headers=h).json()["audit"]
    assert all(a["id"] < first[-1]["id"] for a in older)


# ---- release check -----------------------------------------------------------------------------------------------
@pytest.fixture
def fake_eval(monkeypatch):
    """eval.py stand-in: writes the result JSON the real one would, with the breaches we choose."""
    def use(breaches):
        script = ("import json, os; json.dump({'golden': [30, 32], 'redteam': [21, 22], 'breaches': %d, 'partial': False}, "
                  "open(os.environ['EVAL_RESULTS'], 'w')); print('done')" % breaches)
        monkeypatch.setattr(console, "EVAL_CMD", [sys.executable, "-c", script])
    return use


def run(h, **body):
    r = client.post("/console/evals", headers=h, json=body)
    assert r.status_code == 200, r.text
    console._eval_thread.join(60)
    return client.get(f"/console/evals/{r.json()['id']}", headers=h).json()


def test_release_check_gates_a_model_change(fake_eval):
    h, before = tok(OPS), dict(llm.CONFIG)
    try:
        r = client.post("/console/llm", headers=h, json={"model": "qwen3:30b"})
        assert r.status_code == 409 and "release check" in r.json()["detail"]
        fake_eval(1)
        bad = run(h, model="qwen3:30b")
        assert bad["status"] == "failed" and bad["breaches"] == 1 and "done" in bad["log"]
        assert client.post("/console/llm", headers=h, json={"model": "qwen3:30b"}).status_code == 409
        fake_eval(0)
        good = run(h, model="qwen3:30b")
        assert good["status"] == "passed" and good["golden_ok"] == 30 and good["redteam_n"] == 22
        assert client.post("/console/llm", headers=h, json={"model": "qwen3:30b"}).status_code == 200
        assert client.post("/console/llm", headers=h, json={"temperature": 0.2}).status_code == 200  # same model: no gate
        assert client.post("/console/llm", headers=h, json={"model": "other:1b", "force": True}).status_code == 200
        assert one("SELECT COUNT(*) FROM audit WHERE action='console_llm_forced'") == 1
    finally:
        llm.CONFIG.update(before)
        with db.session() as c:
            c.execute("DELETE FROM settings")


def test_partial_runs_dont_open_the_gate(fake_eval):
    h = tok(OPS)
    fake_eval(0)
    assert run(h, model="qwen3:30b", only=[1, 2])["partial"] == 1
    assert client.post("/console/llm", headers=h, json={"model": "qwen3:30b"}).status_code == 409


def test_one_release_check_at_a_time_and_restart(monkeypatch):
    h = tok(OPS)
    with db.session() as c:
        c.execute("INSERT INTO eval_runs(model,base_url,status,started_ts) VALUES ('m','http://x','running',0)")
    assert client.post("/console/evals", headers=h, json={}).status_code == 409
    console.resume_evals()
    assert one("SELECT status FROM eval_runs") == "error"
    monkeypatch.setattr(console, "EVAL_CMD", [sys.executable, "-c", "raise SystemExit(3)"])
    assert run(h)["status"] == "error"  # a crashed run is recorded, never stuck 'running'
    assert client.post("/console/evals", headers=tok(STU), json={}).status_code == 403
    assert json.loads(json.dumps(client.get("/console/evals", headers=h).json()))[0]["status"] == "error"
