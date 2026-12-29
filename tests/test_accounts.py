"""Accounts: passwords, lockout, sessions and refresh rotation, staff two-factor, invites, resets, email codes."""
import os
import subprocess
import sys

import pyotp
from fastapi.testclient import TestClient

from test_app import ADMIN, FAC, LOW_STU, OPS, PARENT, STU, appmod, client, db, one, seed, tok  # noqa: F401  (fixture)
from test_app import fresh  # noqa: F401  autouse fixture: reseed before every test

import accounts
import mailer

PW = seed.DEMO_PASSWORD


def email(uid):
    return one("SELECT email FROM users WHERE id=?", uid)


def login(uid, password=PW, area="app", c=None):
    return (c or client).post("/auth/login", json={"email": email(uid), "password": password, "area": area})


def bearer(r):
    return {"Authorization": "Bearer " + r.json()["access_token"]}


def browser():
    return TestClient(appmod.app, base_url="http://testserver/api")


def last_link():
    return mailer.SENT[-1]["body"].split("token=")[1].split()[0]


def test_password_sign_in_and_generic_errors():
    r = login(STU)
    assert r.status_code == 200 and client.get("/me", headers=bearer(r)).json()["id"] == STU
    cookie = r.headers["set-cookie"]
    assert "ca_refresh_app=" in cookie and "HttpOnly" in cookie and "samesite=strict" in cookie.lower() and "Path=/api/auth" in cookie
    wrong = login(STU, "nope-nope-nope")
    nobody = client.post("/auth/login", json={"email": "nobody@nowhere.example.edu", "password": "nope-nope-nope"})
    assert wrong.status_code == nobody.status_code == 401 and wrong.json() == nobody.json()  # no account enumeration
    assert login(STU, area="staff").status_code == 403 and login(OPS).status_code == 403  # each area has its own door


def test_five_wrong_passwords_lock_the_account():
    for _ in range(accounts.LOCK_AFTER):
        assert login(FAC, "wrong-password-1").status_code == 401
    assert login(FAC).status_code == 429  # even the right password, for 15 minutes
    with db.session() as c:
        c.execute("UPDATE users SET locked_until=0 WHERE id=?", (FAC,))
    assert login(FAC).status_code == 200


def test_auth_endpoints_are_throttled_per_ip():
    codes = [client.post("/auth/forgot", json={"email": "x@y.example.edu"}).status_code for _ in range(appmod.AUTH_LIMIT + 1)]
    assert codes[-1] == 429 and 429 not in codes[:-1]


def test_staff_need_two_factor_and_enrol_on_first_sign_in():
    r = login(OPS, area="staff").json()
    assert r["mfa"] == "setup" and "access_token" not in r and r["otpauth_uri"].startswith("otpauth://totp/")
    assert client.post("/auth/mfa", json={"mfa_token": r["mfa_token"], "code": "000000"}).status_code == 401
    ok = client.post("/auth/mfa", json={"mfa_token": r["mfa_token"], "code": pyotp.TOTP(r["secret"]).now()})
    assert ok.status_code == 200 and client.get("/ops/overview", headers=bearer(ok)).status_code == 200
    again = login(OPS, area="staff").json()
    assert again["mfa"] == "code" and "secret" not in again
    attacker = pyotp.random_base32()  # a setup token can never replace an enrolled secret
    forged = accounts.auth.issue(str(OPS), "mfa", 300, setup=attacker)
    assert client.post("/auth/mfa", json={"mfa_token": forged, "code": pyotp.TOTP(attacker).now()}).status_code == 401
    good = client.post("/auth/mfa", json={"mfa_token": again["mfa_token"], "code": pyotp.TOTP(r["secret"]).now()})
    assert good.status_code == 200


def test_refresh_rotates_and_reuse_revokes_the_session():
    c = browser()
    login(STU, c=c)
    first = c.cookies.get("ca_refresh_app")
    r2 = c.post("/auth/refresh", json={"area": "app"})
    assert r2.status_code == 200 and c.cookies.get("ca_refresh_app") != first
    assert client.get("/me", headers=bearer(r2)).status_code == 200
    with db.session() as conn:  # well past the two-tabs grace
        conn.execute("UPDATE sessions SET rotated_ts=0")
    thief = browser()
    thief.cookies.set("ca_refresh_app", first, path="/api/auth")
    assert thief.post("/auth/refresh", json={"area": "app"}).status_code == 401
    assert c.post("/auth/refresh", json={"area": "app"}).status_code == 401  # the whole session is gone
    assert client.get("/me", headers=bearer(r2)).status_code == 401           # and its access tokens with it
    assert one("SELECT COUNT(*) FROM audit WHERE action='refresh_reuse'") == 1


def test_two_tabs_refreshing_at_once_is_not_theft():
    c = browser()
    login(STU, c=c)
    old = c.cookies.get("ca_refresh_app")
    assert c.post("/auth/refresh", json={"area": "app"}).status_code == 200
    other_tab = browser()
    other_tab.cookies.set("ca_refresh_app", old, path="/api/auth")
    assert other_tab.post("/auth/refresh", json={"area": "app"}).status_code == 200
    assert c.post("/auth/refresh", json={"area": "app"}).status_code == 200


def test_logout_and_logout_everywhere():
    c = browser()
    h = bearer(login(STU, c=c))
    assert c.post("/auth/logout", json={"area": "app"}).status_code == 200
    assert client.get("/me", headers=h).status_code == 401 and c.post("/auth/refresh", json={"area": "app"}).status_code == 401
    a, b = bearer(login(STU)), bearer(login(STU))
    assert client.post("/auth/logout-all", headers=a).json()["sessions"] >= 2
    assert client.get("/me", headers=a).status_code == client.get("/me", headers=b).status_code == 401


def test_disabled_account_is_out_at_once():
    h = bearer(login(STU))
    with db.session() as c:
        c.execute("UPDATE users SET status='disabled' WHERE id=?", (STU,))
    assert client.get("/me", headers=h).status_code == 401 and login(STU).status_code == 401


def test_invite_sets_password_once():
    new = "new.student@riverside.example.edu"
    r = client.post("/auth/invite", headers=tok(ADMIN), json={"email": new, "name": "New Student", "role": "student"})
    assert r.status_code == 200
    uid = r.json()["id"]
    assert one("SELECT status FROM users WHERE id=?", uid) == "invited" and one("SELECT college_id FROM users WHERE id=?", uid) == 1
    token = last_link()
    assert client.post("/auth/login", json={"email": new, "password": "x" * 12}).status_code == 401
    assert client.post("/auth/set-password", json={"token": token, "password": "short"}).status_code == 422
    assert client.post("/auth/set-password", json={"token": token, "password": "aaaaaaaaaaaa"}).status_code == 422
    assert client.post("/auth/set-password", json={"token": token, "password": "violet harbour lamp 42"}).json()["area"] == "app"
    assert client.post("/auth/set-password", json={"token": token, "password": "another fine phrase"}).status_code == 400  # once
    assert client.post("/auth/login", json={"email": new, "password": "violet harbour lamp 42"}).status_code == 200
    assert token.split(".")[1] not in one("SELECT code_hash FROM one_time_codes WHERE user_id=?", uid)  # stored hashed


def test_who_may_invite_whom():
    body = {"email": "x1@riverside.example.edu", "name": "X", "role": "admin"}
    assert client.post("/auth/invite", headers=tok(ADMIN), json=body).status_code == 403          # admins can't make admins
    assert client.post("/auth/invite", headers=tok(ADMIN), json={**body, "role": "faculty", "college_id": 2}).status_code == 403
    assert client.post("/auth/invite", headers=tok(STU), json={**body, "role": "student"}).status_code == 403
    assert client.post("/auth/invite", headers=tok(ADMIN), json={**body, "email": email(STU), "role": "student"}).status_code == 409
    staff = {"email": "eng@platform.example.edu", "name": "Eng", "role": "ops", "staff_role": "engineer"}
    with db.session() as c:
        c.execute("UPDATE users SET staff_role='support' WHERE id=?", (OPS,))
    assert client.post("/auth/invite", headers=tok(OPS), json=staff).status_code == 403             # only owners invite staff
    with db.session() as c:
        c.execute("UPDATE users SET staff_role='owner' WHERE id=?", (OPS,))
    assert client.post("/auth/invite", headers=tok(OPS), json=staff).status_code == 200
    assert client.post("/auth/invite", headers=tok(OPS), json=body).status_code == 422             # an admin needs a college


def test_forgot_password_resets_and_signs_out_everywhere():
    h = bearer(login(PARENT))
    before = len(mailer.SENT)
    assert client.post("/auth/forgot", json={"email": email(PARENT)}).json() == \
        client.post("/auth/forgot", json={"email": "nobody@nowhere.example.edu"}).json()      # same answer either way
    assert len(mailer.SENT) == before + 1 and "/app/set-password?token=" in mailer.SENT[-1]["body"]
    assert client.post("/auth/set-password", json={"token": last_link(), "password": "copper kettle morning"}).status_code == 200
    assert client.get("/me", headers=h).status_code == 401 and login(PARENT).status_code == 401
    assert login(PARENT, "copper kettle morning").status_code == 200


def test_email_code_sign_in():
    client.post("/auth/otp/request", json={"email": email(PARENT)})
    code = mailer.SENT[-1]["subject"].split()[-1]
    wrong = f"{(int(code) + 1) % 10**6:06d}"
    assert client.post("/auth/otp/verify", json={"email": email(PARENT), "code": wrong}).status_code == 401
    r = client.post("/auth/otp/verify", json={"email": email(PARENT), "code": code})
    assert r.status_code == 200 and client.get("/me", headers=bearer(r)).json()["id"] == PARENT
    assert client.post("/auth/otp/verify", json={"email": email(PARENT), "code": code}).status_code == 401  # used
    before = len(mailer.SENT)
    client.post("/auth/otp/request", json={"email": email(OPS)})  # staff never get email codes
    assert len(mailer.SENT) == before


def test_email_code_has_five_tries():
    client.post("/auth/otp/request", json={"email": email(LOW_STU)})
    code = mailer.SENT[-1]["subject"].split()[-1]
    for k in range(accounts.OTP_TRIES):
        client.post("/auth/otp/verify", json={"email": email(LOW_STU), "code": f"{(int(code) + 1 + k) % 10**6:06d}"})
    with db.session() as c:
        c.execute("UPDATE users SET locked_until=0 WHERE id=?", (LOW_STU,))
    assert client.post("/auth/otp/verify", json={"email": email(LOW_STU), "code": code}).status_code == 401  # burned


def test_demo_sign_in_is_off_unless_demo_mode(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "DEMO_MODE"} | {"DATA_DIR": str(tmp_path)}
    probe = ("from fastapi.testclient import TestClient; import app; c = TestClient(app.app); "
             "print(c.post('/api/login', json={'user_id': 5}).status_code, c.get('/api/demo-users').status_code)")
    out = subprocess.run([sys.executable, "-c", probe], cwd=os.path.dirname(os.path.dirname(__file__)), env=env,
                         capture_output=True, text=True, timeout=120)
    login_code, users_code = out.stdout.split()[-2:]
    assert login_code in ("404", "405") and users_code == "404", out.stderr[-500:]  # 405: only the web app's GET matches


def test_mail_outage_changes_no_response(monkeypatch):
    def boom(*a):
        raise OSError("smtp down \u00e9")
    monkeypatch.setattr(mailer, "send", boom)
    known = client.post("/auth/forgot", json={"email": email(STU)})
    unknown = client.post("/auth/forgot", json={"email": "nobody@nowhere.example.edu"})
    assert known.status_code == unknown.status_code == 200 and known.json() == unknown.json()  # no oracle
    r = client.post("/auth/invite", json={"email": "j\u00e9@x.example.edu", "name": "J", "role": "faculty"}, headers=tok(ADMIN))
    assert r.status_code == 200 and one("SELECT status FROM users WHERE id=?", r.json()["id"]) == "invited"
    r = client.post("/people/invite", json={"email": "k\u00e9@x.example.edu", "name": "K", "role": "faculty"}, headers=tok(ADMIN))
    assert r.status_code == 200 and r.json()["mail_failed"] == ["k\u00e9@x.example.edu"]  # non-ascii address logged via ascii()
