# Everything about accounts and logging in:
#   - password hashing with bcrypt
#   - checking names, emails, and passwords at sign-up
#   - sessions (the "you are logged in" cookie) with a 30-minute idle timeout
#   - locking an account for 15 minutes after 5 wrong passwords
#   - FastAPI "dependencies" that block a request unless the user has the right role

import hashlib
import os
import re
import secrets

import bcrypt
from fastapi import HTTPException, Request
from sqlalchemy import text

from validation_service import engine


# roles
# physician also covers nurse practitioners (NP) and physician assistants (PA)
CLINICAL_ROLES = ("physician", "rn", "lvn", "cna")
STAFF_ROLES = CLINICAL_ROLES + ("admin",)
ALL_ROLES = STAFF_ROLES + ("patient",)

ROLE_LABELS = {
    "physician": "Physician / NP / PA",
    "rn": "Registered nurse (RN)",
    "lvn": "Licensed vocational nurse (LVN)",
    "cna": "Certified nursing assistant (CNA)",
    "patient": "Patient",
    "admin": "Administrator",
}

# Where each role lands after logging in
HOME_PAGE = {"patient": "/portal", "admin": "/admin"}
for _role in CLINICAL_ROLES:
    HOME_PAGE[_role] = "/"


# settings
SESSION_COOKIE = "ehr_session"
SESSION_IDLE_SECONDS = 30 * 60          # log out after 30 minutes without a request
MAX_FAILED_LOGINS = 5                   # lock after this many wrong passwords in a row
LOCK_MINUTES = 15
PASSWORD_MIN = 5
PASSWORD_MAX_BYTES = 72                 # bcrypt only reads the first 72 bytes, so longer is refused

# The cookie is only sent over HTTPS when COOKIE_SECURE=true is in .env.
# Locally the app runs on plain http://127.0.0.1, where a Secure cookie would never be sent.
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "false").lower() == "true"

# A real bcrypt hash used when the email is unknown, so a wrong email takes as long
# as a wrong password. Otherwise the response time would reveal which emails exist.
_DUMMY_HASH = bcrypt.hashpw(b"not-a-real-password", bcrypt.gensalt())

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
NAME_PATTERN = re.compile(r"^[A-Za-zÀ-ÖØ-öø-ÿ' .-]{1,60}$")


# passwords
def hash_password(password):
    """Returns the bcrypt hash of a password, as text for the database."""
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password, stored_hash):
    """True when the password matches the stored bcrypt hash."""
    try:
        return bcrypt.checkpw(password.encode("utf-8"), stored_hash.encode("utf-8"))
    except ValueError:
        # Password too long for bcrypt, or a damaged hash: treat it as a wrong password
        return False


# checking input
def clean_email(email):
    """Lowercases and trims an email. Raises a 400 error if it is not a valid address."""
    email = (email or "").strip().lower()
    if len(email) > 254 or not EMAIL_PATTERN.match(email):
        raise HTTPException(400, "Enter a valid email address, for example name@example.com.")
    return email


def clean_name(name, which):
    name = (name or "").strip()
    if not NAME_PATTERN.match(name):
        raise HTTPException(400, f"Enter a {which} using letters, spaces, apostrophes, periods, or hyphens (up to 60 characters).")
    return name


def check_password_rules(password):
    if len(password or "") < PASSWORD_MIN:
        raise HTTPException(400, f"The password must be at least {PASSWORD_MIN} characters long.")
    if len(password.encode("utf-8")) > PASSWORD_MAX_BYTES:
        raise HTTPException(400, f"The password must be at most {PASSWORD_MAX_BYTES} characters long.")


def email_taken(conn, email):
    return conn.execute(text("SELECT COUNT(*) FROM users WHERE email = :e"), {"e": email}).scalar() > 0


def create_user(conn, first_name, last_name, email, password, role,
                status="active", job_title=None, must_change_password=False,
                approved_by=None):
    """Checks every field, then inserts a user. Returns the new user's id. Does not commit."""
    first_name = clean_name(first_name, "first name")
    last_name = clean_name(last_name, "last name")
    email = clean_email(email)
    check_password_rules(password)
    if role not in ALL_ROLES:
        raise HTTPException(400, "Unknown account type.")
    if job_title is not None:
        job_title = job_title.strip()[:80] or None
    if email_taken(conn, email):
        raise HTTPException(409, "An account with this email already exists.")

    result = conn.execute(text("""
        INSERT INTO users (first_name, last_name, email, password_hash, role, job_title,
                           status, must_change_password, approved_by_user_id, approved_at)
        VALUES (:first, :last, :email, :hash, :role, :job, :status, :must,
                :approved_by, IF(:approved_by IS NULL, NULL, NOW()))
    """), {
        "first": first_name, "last": last_name, "email": email,
        "hash": hash_password(password), "role": role, "job": job_title,
        "status": status, "must": must_change_password, "approved_by": approved_by,
    })
    return result.lastrowid


# sessions
def _token_hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def start_session(conn, user_id):
    """Creates a session and returns the random token that goes in the cookie."""
    token = secrets.token_urlsafe(32)
    conn.execute(text("INSERT INTO sessions (token_hash, user_id) VALUES (:h, :u)"),
                 {"h": _token_hash(token), "u": user_id})
    return token


def end_session(conn, token):
    conn.execute(text("DELETE FROM sessions WHERE token_hash = :h"), {"h": _token_hash(token)})


def end_all_sessions(conn, user_id):
    conn.execute(text("DELETE FROM sessions WHERE user_id = :u"), {"u": user_id})


def set_session_cookie(response, token):
    # HttpOnly: page JavaScript cannot read it. SameSite=Strict: other websites
    # cannot make the browser send it, which blocks cross-site request forgery.
    response.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="strict",
                        secure=COOKIE_SECURE, path="/")


def clear_session_cookie(response):
    response.delete_cookie(SESSION_COOKIE, path="/")


# login
def login(conn, email, password):
    """
    Checks an email and password. Returns the user row on success.
    Raises 401 for a wrong email or password (the same message for both, so the
    page never reveals which emails have accounts), 423 when locked, 403 when the
    account is pending or deactivated.
    """
    email = (email or "").strip().lower()
    user = conn.execute(text("""
        SELECT id, password_hash, role, status, failed_logins,
               locked_until, locked_until > NOW() AS is_locked,
               CEIL(TIMESTAMPDIFF(SECOND, NOW(), locked_until) / 60) AS minutes_left
        FROM users WHERE email = :e
    """), {"e": email}).mappings().first()

    if user is None:
        verify_password(password or "", _DUMMY_HASH.decode())   # same time as a real check
        raise HTTPException(401, "The email or password is not correct.")

    if user["is_locked"]:
        raise HTTPException(423, f"Too many wrong passwords. This account is locked for {int(user['minutes_left'] or 1)} more minute(s).")

    if not verify_password(password or "", user["password_hash"]):
        failed = user["failed_logins"] + 1
        if failed >= MAX_FAILED_LOGINS:
            conn.execute(text("""
                UPDATE users SET failed_logins = 0,
                       locked_until = NOW() + INTERVAL :m MINUTE WHERE id = :id
            """), {"m": LOCK_MINUTES, "id": user["id"]})
            conn.commit()
            raise HTTPException(423, f"Too many wrong passwords. This account is locked for {LOCK_MINUTES} minutes.")
        conn.execute(text("UPDATE users SET failed_logins = :f WHERE id = :id"),
                     {"f": failed, "id": user["id"]})
        conn.commit()
        raise HTTPException(401, "The email or password is not correct.")

    # The password is right. Only now say whether the account can be used.
    if user["status"] == "pending":
        raise HTTPException(403, "Your account request is waiting for an administrator to approve it.")
    if user["status"] != "active":
        raise HTTPException(403, "This account has been deactivated. Contact an administrator.")

    conn.execute(text("UPDATE users SET failed_logins = 0, locked_until = NULL WHERE id = :id"),
                 {"id": user["id"]})
    return user


# who is asking?
USER_COLUMNS = """
    u.id, u.first_name, u.last_name, u.email, u.role, u.job_title, u.status,
    u.must_change_password, u.patient_id
"""


def user_from_request(request):
    """
    Returns the logged-in user as a dict, or None.
    A session idle for more than 30 minutes is deleted and counts as logged out.
    Each successful call counts as activity and restarts the 30 minutes.
    """
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    token_hash = _token_hash(token)
    with engine.connect() as conn:
        row = conn.execute(text(f"""
            SELECT {USER_COLUMNS},
                   TIMESTAMPDIFF(SECOND, s.last_seen, NOW()) AS idle_seconds
            FROM sessions s JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = :h
        """), {"h": token_hash}).mappings().first()
        if row is None:
            return None
        if row["idle_seconds"] > SESSION_IDLE_SECONDS or row["status"] != "active":
            conn.execute(text("DELETE FROM sessions WHERE token_hash = :h"), {"h": token_hash})
            conn.commit()
            return None
        conn.execute(text("UPDATE sessions SET last_seen = NOW() WHERE token_hash = :h"), {"h": token_hash})
        conn.commit()
    user = dict(row)
    user.pop("idle_seconds")
    user["must_change_password"] = bool(user["must_change_password"])
    user["role_label"] = ROLE_LABELS.get(user["role"], user["role"])
    user["home"] = HOME_PAGE.get(user["role"], "/login")
    return user


# FastAPI dependencies
# Use these as a parameter default, for example:  def f(user = Depends(require_staff))

def require_login_any(request: Request):
    """Any logged-in user, even one who still has to change a temporary password."""
    user = user_from_request(request)
    if user is None:
        raise HTTPException(401, "Please log in.")
    return user


def require_login(request: Request):
    """Any logged-in user whose password is not a temporary one."""
    user = require_login_any(request)
    if user["must_change_password"]:
        raise HTTPException(403, "Change your temporary password before continuing.")
    return user


def _require_roles(request, roles):
    user = require_login(request)
    if user["role"] not in roles:
        # A patient gets "not found" rather than "forbidden", so trying a staff
        # address does not even confirm that the data exists.
        if user["role"] == "patient":
            raise HTTPException(404, "Not found.")
        raise HTTPException(403, "Your account type cannot do this.")
    return user


def require_staff(request: Request):
    """Clinicians (physician, RN, LVN, CNA) and admins."""
    return _require_roles(request, STAFF_ROLES)


def require_admin(request: Request):
    return _require_roles(request, ("admin",))


def require_patient(request: Request):
    return _require_roles(request, ("patient",))
