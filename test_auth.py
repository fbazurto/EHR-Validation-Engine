# Tests for accounts, logging in, sessions, and who may call what.
# Run with: venv\Scripts\python.exe -m pytest test_auth.py -v
# Needs the database from .env (the tests clean up after themselves).

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import text

import auth
from main import app
from validation_service import engine
from conftest import PASSWORD


# no database needed

def test_bcrypt_hash_round_trip():
    stored = auth.hash_password("secret5")
    assert stored != "secret5"                      # the password itself is never stored
    assert auth.verify_password("secret5", stored)
    assert not auth.verify_password("secret6", stored)

def test_same_password_gets_different_hashes():
    # The random salt means two people with the same password have different hashes
    assert auth.hash_password("same1") != auth.hash_password("same1")

@pytest.mark.parametrize("email", ["a@b.co", "  First.Last@Example.ORG "])
def test_valid_emails(email):
    assert auth.clean_email(email) == email.strip().lower()

@pytest.mark.parametrize("email", ["", "no-at-sign.com", "a@b", "a b@c.com", "a@b.c"])
def test_invalid_emails(email):
    with pytest.raises(HTTPException):
        auth.clean_email(email)

def test_password_at_least_5_characters():
    with pytest.raises(HTTPException):
        auth.check_password_rules("abcd")
    auth.check_password_rules("abcde")              # exactly 5 is allowed

def test_password_over_72_bytes_refused():
    with pytest.raises(HTTPException):
        auth.check_password_rules("x" * 73)


# sign-up

def test_patient_signup_logs_in(made):
    c = TestClient(app)
    r = c.post("/auth/signup", json={"first_name": "Pat", "last_name": "Ient",
                                     "email": made.email("signup"), "password": PASSWORD})
    assert r.status_code == 200, r.text
    assert r.json()["home"] == "/portal"
    me = c.get("/auth/me").json()
    assert me["role"] == "patient" and me["patient_id"] is None

def test_signup_rejects_bad_input_and_duplicate_email(made):
    c = TestClient(app)
    email = made.email("dup")
    good = {"first_name": "Pat", "last_name": "Ient", "email": email, "password": PASSWORD}
    assert c.post("/auth/signup", json={**good, "email": "not-an-email"}).status_code == 400
    assert c.post("/auth/signup", json={**good, "password": "abcd"}).status_code == 400
    assert c.post("/auth/signup", json={**good, "first_name": ""}).status_code == 400
    assert c.post("/auth/signup", json=good).status_code == 200
    assert TestClient(app).post("/auth/signup", json={**good, "email": email.upper()}).status_code == 409

def test_clinician_request_waits_for_admin_approval(made):
    email = made.email("request")
    anon = TestClient(app)
    r = anon.post("/auth/request-access", json={"first_name": "Rae", "last_name": "Nurse", "email": email,
                                                "password": PASSWORD, "role": "rn", "job_title": "Night RN"})
    assert r.status_code == 200
    # Cannot log in yet
    r = anon.post("/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 403 and "approve" in r.json()["detail"]

    admin = made.client(made.user("admin"))
    pending = [u for u in admin.get("/admin/users").json() if u["email"] == email][0]
    assert pending["status"] == "pending"
    # Approve as an LVN instead of the RN they asked for
    assert admin.post(f"/admin/users/{pending['id']}/approve", json={"role": "lvn"}).status_code == 200

    c = TestClient(app)
    assert c.post("/auth/login", json={"email": email, "password": PASSWORD}).status_code == 200
    assert c.get("/auth/me").json()["role"] == "lvn"

def test_cannot_request_admin_or_patient_through_access_form(made):
    for role in ("admin", "patient"):
        r = TestClient(app).post("/auth/request-access", json={
            "first_name": "X", "last_name": "Y", "email": made.email("bad"), "password": PASSWORD, "role": role})
        assert r.status_code == 422


# login, lockout, logout, timeout

def test_wrong_email_and_wrong_password_give_the_same_message(made):
    user = made.user("rn")
    c = TestClient(app)
    a = c.post("/auth/login", json={"email": "nobody-here@example.com", "password": PASSWORD})
    b = c.post("/auth/login", json={"email": user["email"], "password": "wrong1"})
    assert a.status_code == b.status_code == 401
    assert a.json() == b.json()

def test_lockout_after_five_wrong_passwords(made):
    user = made.user("rn")
    c = TestClient(app)
    for _ in range(4):
        assert c.post("/auth/login", json={"email": user["email"], "password": "wrong1"}).status_code == 401
    assert c.post("/auth/login", json={"email": user["email"], "password": "wrong1"}).status_code == 423
    # Even the right password is refused while locked
    assert c.post("/auth/login", json={"email": user["email"], "password": PASSWORD}).status_code == 423
    # After 15 minutes it works again
    with engine.begin() as conn:
        conn.execute(text("UPDATE users SET locked_until = NOW() - INTERVAL 1 MINUTE WHERE id = :i"), {"i": user["id"]})
    assert c.post("/auth/login", json={"email": user["email"], "password": PASSWORD}).status_code == 200

def test_logout_ends_the_session(made):
    c = made.client(made.user("cna"))
    assert c.get("/auth/me").status_code == 200
    c.post("/auth/logout")
    assert c.get("/auth/me").status_code == 401

def test_session_expires_after_30_idle_minutes(made):
    user = made.user("rn")
    c = made.client(user)
    with engine.begin() as conn:
        conn.execute(text("UPDATE sessions SET last_seen = NOW() - INTERVAL 31 MINUTE WHERE user_id = :u"), {"u": user["id"]})
    assert c.get("/auth/me").status_code == 401

def test_deactivated_user_is_logged_out(made):
    user = made.user("rn")
    c = made.client(user)
    admin = made.client(made.user("admin"))
    assert admin.post(f"/admin/users/{user['id']}/status", json={"status": "deactivated"}).status_code == 200
    assert c.get("/auth/me").status_code == 401
    assert TestClient(app).post("/auth/login", json={"email": user["email"], "password": PASSWORD}).status_code == 403


# temporary passwords

def test_admin_created_account_must_change_password_first(made):
    admin = made.client(made.user("admin"))
    email = made.email("temp")
    r = admin.post("/admin/users", json={"first_name": "Doc", "last_name": "Tor", "email": email,
                                         "role": "physician", "temporary_password": "temp1"})
    assert r.status_code == 200
    c = TestClient(app)
    r = c.post("/auth/login", json={"email": email, "password": "temp1"})
    assert r.json()["must_change_password"] is True
    assert c.get("/patients/search", params={"q": "ab"}).status_code == 403   # blocked until changed
    r = c.post("/auth/change-password", json={"current_password": "temp1", "new_password": "mine12"})
    assert r.status_code == 200
    assert c.get("/patients/search", params={"q": "ab"}).status_code == 200


# who may call what

def test_anonymous_requests_are_refused():
    c = TestClient(app)
    assert c.get("/health").status_code == 200
    for path in ("/patients/search?q=ab", "/analytics/alerts-by-severity", "/admin/users",
                 "/me/patient", "/reference/fields", "/analytics/recent-alerts", "/vitals/my-entries"):
        assert c.get(path).status_code == 401, path
    assert c.post("/vitals/check", json={"mrn": "1", "readings": [{"field": "heart_rate", "value": 70}]}).status_code == 401
    assert c.post("/validate/vitals", json={"field": "heart_rate", "value": 70, "age": 30, "sex": "M"}).status_code == 401

def test_patient_gets_not_found_on_staff_and_admin_endpoints(made):
    c = made.client(made.user("patient"))
    for path in ("/patients/search?q=ab", "/admin/users", "/analytics/alerts-by-severity"):
        assert c.get(path).status_code == 404, path

def test_clinicians_are_refused_admin_endpoints(made):
    for role in ("physician", "rn", "lvn", "cna"):
        c = made.client(made.user(role))
        assert c.get("/admin/users").status_code == 403
        assert c.get("/patients/search", params={"q": "ab"}).status_code == 200

def test_admin_cannot_demote_or_deactivate_self(made):
    admin_user = made.user("admin")
    admin = made.client(admin_user)
    assert admin.post(f"/admin/users/{admin_user['id']}/role", json={"role": "rn"}).status_code == 400
    assert admin.post(f"/admin/users/{admin_user['id']}/status", json={"status": "deactivated"}).status_code == 400

def test_pages_redirect_by_role(made):
    anon = TestClient(app, follow_redirects=False)
    assert anon.get("/").headers["location"] == "/login"
    patient = made.client(made.user("patient"))
    patient.follow_redirects = False
    assert patient.get("/").headers["location"] == "/portal"
    assert patient.get("/admin").headers["location"] == "/portal"
    rn = made.client(made.user("rn"))
    rn.follow_redirects = False
    assert rn.get("/").status_code == 200
    assert rn.get("/admin").headers["location"] == "/"
