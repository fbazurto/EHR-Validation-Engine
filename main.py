# The FastAPI app. Its jobs:
#   1. Serve the web pages (login, clinician chart, patient portal, admin)
#   2. Accounts: sign-up, clinician access requests, login, logout, password change
#   3. Patients: search, create (with duplicate-patient warnings), history, activation codes
#   4. Vitals: check first (nothing saved), then file; signed corrections
#   5. Patient portal: a patient's own record and readings, nothing else
#   6. Admin: accounts, approvals, linking, merges, per-person entry logs, analytics
#
# Permissions are checked here, on the server, for every request. The pages hide
# buttons a user cannot use, but hiding a button is not security; these checks are.
#   require_staff   -> physician, rn, lvn, cna, admin
#   require_admin   -> admin only
#   require_patient -> patient only (and only ever their own record)
# Only /login, the sign-up endpoints, and /health work without logging in.

import os
from datetime import date, datetime, timedelta, timezone
from typing import List, Literal, Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import text

import auth
import patient_service
from db_clock import iso, offset_minutes
from auth import require_admin, require_login, require_login_any, require_patient, require_staff
from fhir_parser import parse_observation
from time_format import format_time_ago
from validation_service import ValidationService, engine, range_service

app = FastAPI(title="EHR Validation Engine")
validation_service = ValidationService()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")

# Shared CSS and JavaScript for the pages. These hold no patient data.
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

# Readings can be corrected by the person who filed them for this long; after that, admins only
CORRECTION_WINDOW_SECONDS = 12 * 60 * 60

CORRECTION_REASONS = {
    "wrong_value": "Wrong value typed",
    "wrong_unit": "Wrong unit",
    "wrong_vital": "Wrong vital sign selected",
    "wrong_patient": "Filed on the wrong patient",
}


# request shapes
class LoginRequest(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


class SignupRequest(BaseModel):
    first_name: str = Field(max_length=60)
    last_name: str = Field(max_length=60)
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)
    activation_code: Optional[str] = Field(default=None, max_length=20)


class AccessRequest(BaseModel):
    first_name: str = Field(max_length=60)
    last_name: str = Field(max_length=60)
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)
    role: Literal["physician", "rn", "lvn", "cna"]
    job_title: Optional[str] = Field(default=None, max_length=80)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(max_length=200)
    new_password: str = Field(max_length=200)


class PatientCreateRequest(BaseModel):
    first_name: str = Field(max_length=60)
    last_name: str = Field(max_length=60)
    dob: date
    sex: Literal["M", "F"]
    confirm_new: bool = False        # True after the clinician has seen the possible matches


class PatientUpdateRequest(BaseModel):
    first_name: str = Field(max_length=60)
    last_name: str = Field(max_length=60)
    dob: date
    sex: Literal["M", "F"]
    reason: str = Field(max_length=500)
    confirm: bool = False            # True after the clinician has seen any look-alike patients


class Reading(BaseModel):
    field: str = Field(max_length=50)
    value: float
    unit: Optional[str] = Field(default=None, max_length=10)


class VitalsRequest(BaseModel):
    mrn: str = Field(max_length=12)
    readings: List[Reading] = Field(min_length=1, max_length=12)


class CorrectionRequest(BaseModel):
    reason: Literal["wrong_value", "wrong_unit", "wrong_vital", "wrong_patient"]
    note: str = Field(min_length=3, max_length=500)
    password: str = Field(max_length=200)                    # the signature
    value: Optional[float] = None                            # the right value
    unit: Optional[str] = Field(default=None, max_length=10)
    field: Optional[str] = Field(default=None, max_length=50)  # for "wrong vital sign selected"
    target_mrn: Optional[str] = Field(default=None, max_length=12)  # for "wrong patient"


class ActivateRequest(BaseModel):
    code: str = Field(max_length=20)


class AdminCreateUserRequest(BaseModel):
    first_name: str = Field(max_length=60)
    last_name: str = Field(max_length=60)
    email: str = Field(max_length=254)
    role: Literal["physician", "rn", "lvn", "cna", "admin"]
    job_title: Optional[str] = Field(default=None, max_length=80)
    temporary_password: str = Field(max_length=200)


class ApproveRequest(BaseModel):
    role: Optional[Literal["physician", "rn", "lvn", "cna"]] = None   # change the role while approving


class RoleRequest(BaseModel):
    role: Literal["physician", "rn", "lvn", "cna", "admin"]


class StatusRequest(BaseModel):
    status: Literal["active", "deactivated"]


class ResetPasswordRequest(BaseModel):
    temporary_password: str = Field(max_length=200)


class LinkRequest(BaseModel):
    user_id: int
    mrn: str = Field(max_length=12)


class MergeRequest(BaseModel):
    keep_mrn: str = Field(max_length=12)
    merge_mrn: str = Field(max_length=12)
    reason: str = Field(min_length=3, max_length=500)


# The old single-reading shape, kept for the FHIR-style API and its tests
class VitalSignRequest(BaseModel):
    field: str
    value: float
    age: int = Field(ge=0, le=120)
    sex: Literal["M", "F"]
    unit: Optional[str] = None
    patient_id: Optional[str] = Field(default=None, max_length=50)


# pages
def _page(name):
    return FileResponse(os.path.join(STATIC_DIR, name))


def _page_for(request, allowed_roles, name):
    """Serves a page if the user may see it, otherwise sends them where they belong."""
    user = auth.user_from_request(request)
    if user is None or user["must_change_password"]:
        return RedirectResponse("/login", status_code=303)
    if user["role"] not in allowed_roles:
        return RedirectResponse(user["home"], status_code=303)
    return _page(name)


@app.get("/login")
def login_page():
    return _page("login.html")


@app.get("/")
def chart_page(request: Request):
    return _page_for(request, auth.STAFF_ROLES, "index.html")


@app.get("/portal")
def portal_page(request: Request):
    return _page_for(request, ("patient",), "portal.html")


@app.get("/admin")
def admin_page(request: Request):
    return _page_for(request, ("admin",), "admin.html")


# GET /health : is the system ready? (no login needed; it reveals nothing)
@app.get("/health")
def health():
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        database = "connected"
    except Exception:
        database = "not connected"
    return {"api": "running", "database": database}


# accounts
@app.post("/auth/signup")
def signup(body: SignupRequest, response: Response):
    """A patient creates their own account. An activation code (optional) links their record."""
    with engine.connect() as conn:
        user_id = auth.create_user(conn, body.first_name, body.last_name, body.email,
                                   body.password, role="patient")
        conn.commit()
        linked = None
        if body.activation_code and body.activation_code.strip():
            try:
                linked = patient_service.redeem_activation_code(conn, user_id, body.activation_code)
            except HTTPException as err:
                # The account is still made; the patient can enter a code later
                linked = {"error": err.detail}
        token = auth.start_session(conn, user_id)
        conn.commit()
    auth.set_session_cookie(response, token)
    return {"created": True, "home": "/portal",
            "linked": bool(linked and "error" not in linked),
            "link_error": linked.get("error") if linked else None}


@app.post("/auth/request-access")
def request_access(body: AccessRequest):
    """A clinician asks for an account. It stays pending until an admin approves it."""
    with engine.connect() as conn:
        auth.create_user(conn, body.first_name, body.last_name, body.email, body.password,
                         role=body.role, status="pending", job_title=body.job_title)
        conn.commit()
    return {"requested": True,
            "message": "Request sent. You can log in once an administrator approves it."}


@app.post("/auth/login")
def login(body: LoginRequest, response: Response):
    with engine.connect() as conn:
        user = auth.login(conn, body.email, body.password)
        token = auth.start_session(conn, user["id"])
        must_change = conn.execute(text("SELECT must_change_password FROM users WHERE id = :i"),
                                   {"i": user["id"]}).scalar()
        conn.commit()
    auth.set_session_cookie(response, token)
    return {"home": auth.HOME_PAGE.get(user["role"], "/login"),
            "must_change_password": bool(must_change)}


@app.post("/auth/logout")
def logout(request: Request, response: Response):
    token = request.cookies.get(auth.SESSION_COOKIE)
    if token:
        with engine.connect() as conn:
            auth.end_session(conn, token)
            conn.commit()
    auth.clear_session_cookie(response)
    return {"logged_out": True}


@app.get("/auth/me")
def me(user=Depends(require_login_any)):
    return user


@app.post("/auth/change-password")
def change_password(body: ChangePasswordRequest, request: Request, user=Depends(require_login_any)):
    auth.check_password_rules(body.new_password)
    with engine.connect() as conn:
        stored = conn.execute(text("SELECT password_hash FROM users WHERE id = :i"), {"i": user["id"]}).scalar()
        if not auth.verify_password(body.current_password, stored):
            raise HTTPException(400, "The current password is not correct.")
        if body.new_password == body.current_password:
            raise HTTPException(400, "Choose a password different from the current one.")
        conn.execute(text("""
            UPDATE users SET password_hash = :h, must_change_password = FALSE WHERE id = :i
        """), {"h": auth.hash_password(body.new_password), "i": user["id"]})
        # Log out every other browser that was logged in as this user
        conn.execute(text("DELETE FROM sessions WHERE user_id = :u AND token_hash <> SHA2(:t, 256)"),
                     {"u": user["id"], "t": request.cookies.get(auth.SESSION_COOKIE, "")})
        conn.commit()
    return {"changed": True, "home": user["home"]}


# reference data
@app.get("/reference/fields")
def reference_fields(user=Depends(require_login)):
    return _fields()


def _fields():
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT DISTINCT field_name FROM reference_ranges ORDER BY field_name"
        )).fetchall()
    return [row[0] for row in rows]


@app.get("/reference/ranges")
def reference_ranges(age: int = Query(ge=0, le=120), sex: Literal["M", "F"] = Query(),
                     user=Depends(require_login)):
    result = {}
    for field in _fields():
        row = range_service.get_range(field, age, sex)
        if row:
            low_value, high_value, critical_low, critical_high = row
            result[field] = {"low": low_value, "high": high_value,
                             "critical_low": critical_low, "critical_high": critical_high}
    return result


# patients (staff)
def _patient_or_404(conn, mrn):
    patient = patient_service.get_by_mrn(conn, mrn)
    if patient is None:
        raise HTTPException(404, "No patient with this MRN.")
    return patient


@app.get("/patients/search")
def search_patients(q: str = Query(max_length=100), user=Depends(require_staff)):
    with engine.connect() as conn:
        return patient_service.search(conn, q)


@app.post("/patients")
def create_patient(body: PatientCreateRequest, user=Depends(require_staff)):
    """Creates a patient with an automatic MRN. Returns 409 with possible matches first."""
    with engine.connect() as conn:
        return patient_service.create(conn, body.first_name, body.last_name, body.dob, body.sex,
                                      created_by=user["id"], confirm_new=body.confirm_new)


@app.get("/patients/{mrn}")
def get_patient(mrn: str, user=Depends(require_staff)):
    with engine.connect() as conn:
        patient = _patient_or_404(conn, mrn)
        patient["has_portal_account"] = bool(conn.execute(
            text("SELECT COUNT(*) FROM users WHERE patient_id = :p"), {"p": patient["id"]}).scalar())
    return patient


@app.post("/patients/{mrn}/details")
def update_patient(mrn: str, body: PatientUpdateRequest, user=Depends(require_staff)):
    """Fixes the name, date of birth, or sex, with a reason. Recorded in patient_edits.
    Returns 409 with possible matches when the new details look like another patient."""
    with engine.connect() as conn:
        patient = _patient_or_404(conn, mrn)
        return patient_service.update(conn, patient, body.first_name, body.last_name, body.dob, body.sex,
                                      body.reason, edited_by=user["id"], confirm=body.confirm)


@app.get("/patients/{mrn}/edits")
def patient_edits(mrn: str, user=Depends(require_staff)):
    """Every change to this patient's details, newest first."""
    with engine.connect() as conn:
        patient = _patient_or_404(conn, mrn)
        return patient_service.edit_history(conn, patient["id"])


@app.get("/patients/{mrn}/readings")
def patient_readings(mrn: str, user=Depends(require_staff)):
    """Every reading, with can_correct worked out for the logged-in user."""
    with engine.connect() as conn:
        patient = _patient_or_404(conn, mrn)
        rows = patient_service.readings(conn, patient["mrn"])
        known = {row["id"]: row for row in rows}
        for row in rows:
            row["can_correct"], row["correct_blocked_reason"] = _correction_permission(conn, row, user, known)
    return {"patient": patient, "readings": rows,
            "correction_window_hours": CORRECTION_WINDOW_SECONDS // 3600}


@app.post("/patients/{mrn}/activation-code")
def activation_code(mrn: str, user=Depends(require_staff)):
    with engine.connect() as conn:
        patient = _patient_or_404(conn, mrn)
        return patient_service.new_activation_code(conn, patient["id"], user["id"])


# vitals (staff)
def _run_vitals(body, user, log):
    """Checks (log=False) or files (log=True) a set of readings for one patient."""
    with engine.connect() as conn:
        patient = _patient_or_404(conn, body.mrn)
    # Age and sex come from the patient record, never from the page
    age = patient_service.age_on(date.fromisoformat(patient["dob"]))
    results = []
    for reading in body.readings:
        result = validation_service.validate_vital(
            field=reading.field, value=reading.value, age=age, sex=patient["sex"],
            unit=reading.unit, patient_id=patient["mrn"],
            log=log, role=user["role"], entered_by=user["id"])
        result["field"] = reading.field
        results.append(result)
    return {"patient": patient, "filed": log, "results": results}


@app.post("/vitals/check")
def check_vitals(body: VitalsRequest, user=Depends(require_staff)):
    """Step 1: shows every warning. Nothing is saved."""
    return _run_vitals(body, user, log=False)


@app.post("/vitals/file")
def file_vitals(body: VitalsRequest, user=Depends(require_staff)):
    """Step 2: runs the same checks again on the server and saves the readings."""
    return _run_vitals(body, user, log=True)


def _chain_root(conn, event_id, known=None):
    """
    Follows corrections back to the first reading. Returns a dict with id, entered_by_user_id,
    measured_at, and seconds_since_filed, or None.
    known: readings already loaded ({id: row}), so a patient's history needs no extra queries.
    Only a chain that leaves this patient (a "wrong patient" move) is looked up in the database.
    """
    seen = set()
    while event_id and event_id not in seen:
        seen.add(event_id)
        row = (known or {}).get(event_id)
        if row is None:
            row = conn.execute(text("""
                SELECT id, corrects_event_id, entered_by_user_id, COALESCE(measured_at, timestamp) AS measured_at,
                       TIMESTAMPDIFF(SECOND, timestamp, NOW()) AS seconds_since_filed
                FROM validation_events WHERE id = :i
            """), {"i": event_id}).mappings().first()
        if row is None:
            return None
        if not row["corrects_event_id"]:
            return row
        event_id = row["corrects_event_id"]
    return None


def _correction_permission(conn, row, user, known=None):
    """
    (True, None) when this user may correct this reading, else (False, reason).
    Rules: only a current ("filed") reading; admins any time; a clinician only for a
    reading THEY originally filed, within 12 hours of when it was first filed.
    Correcting a correction does not restart the 12 hours.
    """
    if row["status"] != "filed":
        return False, "Already corrected"
    if user["role"] == "admin":
        return True, None
    root = _chain_root(conn, row["id"], known)
    if root is None or root["entered_by_user_id"] != user["id"]:
        return False, "Only the person who filed it (or an admin) can correct it"
    if root["seconds_since_filed"] > CORRECTION_WINDOW_SECONDS:
        return False, "More than 12 hours ago: ask an admin"
    return True, None


@app.post("/vitals/{event_id}/correct")
def correct_reading(event_id: int, body: CorrectionRequest, user=Depends(require_staff)):
    """
    A signed correction. The original is kept and marked "corrected"; the correction is
    a new reading pointing to it, with the reason, note, signer, and server time.
    The signature is the user's own password, typed again now.
    """
    with engine.connect() as conn:
        original = conn.execute(text("""
            SELECT id, field_name, submitted_value, submitted_unit, value, patient_id, status
            FROM validation_events WHERE id = :i
        """), {"i": event_id}).mappings().first()
        if original is None:
            raise HTTPException(404, "No reading with this id.")
        allowed, why_not = _correction_permission(conn, original, user)
        if not allowed:
            raise HTTPException(403, why_not)

        stored = conn.execute(text("SELECT password_hash FROM users WHERE id = :i"), {"i": user["id"]}).scalar()
        if not auth.verify_password(body.password, stored):
            raise HTTPException(403, "Signature failed: the password is not correct.")

        # Which patient the corrected reading belongs to
        if body.reason == "wrong_patient":
            if not body.target_mrn:
                raise HTTPException(400, "Enter the MRN of the patient this reading belongs to.")
            target = _patient_or_404(conn, body.target_mrn)
            if target["mrn"] == original["patient_id"]:
                raise HTTPException(400, "That is the same patient. Choose a different reason.")
        else:
            if not original["patient_id"]:
                raise HTTPException(400, "This reading has no patient, so it cannot be corrected here.")
            target = _patient_or_404(conn, original["patient_id"])

        field = body.field or original["field_name"]
        if body.reason == "wrong_vital" and field == original["field_name"]:
            raise HTTPException(400, "Choose the vital sign this reading should have been.")
        if body.value is not None:
            value, unit = body.value, body.unit
        elif body.reason in ("wrong_patient", "wrong_vital"):
            # Same number, just moved to the right patient or vital
            value = original["submitted_value"] if original["submitted_value"] is not None else original["value"]
            unit = original["submitted_unit"]
        else:
            raise HTTPException(400, "Enter the corrected value.")

        root = _chain_root(conn, event_id)
        if root is None:
            raise HTTPException(409, "The history of this reading is incomplete, so it cannot be corrected.")

    # Age on the day the original measurement was taken
    measured_on = root["measured_at"].date()
    age = patient_service.age_on(date.fromisoformat(target["dob"]), measured_on)
    try:
        result = validation_service.validate_vital(
            field=field, value=value, age=age, sex=target["sex"], unit=unit,
            patient_id=target["mrn"], log=True, role=user["role"], entered_by=user["id"],
            correction={"corrects_event_id": event_id, "reason": body.reason,
                        "note": body.note.strip(), "signed_by": user["id"],
                        "measured_at": root["measured_at"]})
    except ValueError as err:
        raise HTTPException(409, str(err))
    result["field"] = field
    result["corrected_event_id"] = event_id
    result["patient"] = target
    return result


@app.get("/vitals/correction-reasons")
def correction_reasons(user=Depends(require_staff)):
    return {"reasons": CORRECTION_REASONS, "window_hours": CORRECTION_WINDOW_SECONDS // 3600}


# patient portal
def _my_patient(conn, user):
    if not user["patient_id"]:
        return None
    return patient_service.get_by_id(conn, user["patient_id"])


@app.get("/me/patient")
def my_patient(user=Depends(require_patient)):
    with engine.connect() as conn:
        patient = _my_patient(conn, user)
    if patient is None:
        return {"linked": False}
    patient.pop("merged_into", None)
    return {"linked": True, "patient": patient}


@app.get("/me/readings")
def my_readings(user=Depends(require_patient)):
    with engine.connect() as conn:
        patient = _my_patient(conn, user)
        if patient is None:
            return {"linked": False, "readings": []}
        rows = patient_service.readings(conn, patient["mrn"])
    # A patient sees who took a reading and its role, but not staff ids or internal notes
    keep = ("id", "measured_at", "timestamp", "field_name", "value", "normalized_unit",
            "submitted_value", "submitted_unit", "rule_severity", "status", "corrects_event_id",
            "correction_reason", "signed_at", "entered_by_name", "entered_by_role")
    return {"linked": True, "readings": [{k: r[k] for k in keep} for r in rows]}


@app.post("/me/activate")
def activate(body: ActivateRequest, user=Depends(require_patient)):
    with engine.connect() as conn:
        patient = patient_service.redeem_activation_code(conn, user["id"], body.code)
    return {"linked": True, "patient": patient}


# admin
def _not_self(user, user_id, action):
    if user["id"] == user_id:
        raise HTTPException(400, f"You cannot {action} your own account.")


def _user_exists(conn, user_id):
    row = conn.execute(text("SELECT id, role, status FROM users WHERE id = :i"), {"i": user_id}).mappings().first()
    if row is None:
        raise HTTPException(404, "No account with this id.")
    return row


@app.get("/admin/users")
def admin_users(user=Depends(require_admin)):
    with engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT u.id, u.first_name, u.last_name, u.email, u.role, u.job_title, u.status,
                   u.must_change_password, u.created_at, u.approved_at,
                   u.locked_until > NOW() AS locked, p.mrn AS linked_mrn,
                   (SELECT COUNT(*) FROM validation_events e WHERE e.entered_by_user_id = u.id) AS entries,
                   (SELECT COUNT(*) FROM validation_events e WHERE e.signed_by_user_id = u.id) AS corrections
            FROM users u LEFT JOIN patients p ON p.id = u.patient_id
            ORDER BY u.status = 'pending' DESC, u.last_name, u.first_name
        """)).mappings().all()
    result = []
    for row in rows:
        item = dict(row)
        item["created_at"] = iso(item["created_at"])
        item["approved_at"] = iso(item["approved_at"])
        item["locked"] = bool(item["locked"])
        item["must_change_password"] = bool(item["must_change_password"])
        item["role_label"] = auth.ROLE_LABELS.get(item["role"], item["role"])
        result.append(item)
    return result


@app.post("/admin/users")
def admin_create_user(body: AdminCreateUserRequest, user=Depends(require_admin)):
    """A staff account with a temporary password the person must change at first login."""
    with engine.connect() as conn:
        user_id = auth.create_user(conn, body.first_name, body.last_name, body.email,
                                   body.temporary_password, role=body.role, job_title=body.job_title,
                                   must_change_password=True, approved_by=user["id"])
        conn.commit()
    return {"created": True, "user_id": user_id}


@app.post("/admin/users/{user_id}/approve")
def admin_approve(user_id: int, body: ApproveRequest, user=Depends(require_admin)):
    with engine.connect() as conn:
        target = _user_exists(conn, user_id)
        if target["status"] != "pending":
            raise HTTPException(400, "This account is not waiting for approval.")
        conn.execute(text("""
            UPDATE users SET status = 'active', role = COALESCE(:r, role),
                   approved_by_user_id = :a, approved_at = NOW() WHERE id = :i
        """), {"r": body.role, "a": user["id"], "i": user_id})
        conn.commit()
    return {"approved": True}


@app.post("/admin/users/{user_id}/status")
def admin_set_status(user_id: int, body: StatusRequest, user=Depends(require_admin)):
    _not_self(user, user_id, "change the status of")
    with engine.connect() as conn:
        _user_exists(conn, user_id)
        conn.execute(text("UPDATE users SET status = :s WHERE id = :i"), {"s": body.status, "i": user_id})
        if body.status != "active":
            auth.end_all_sessions(conn, user_id)
        conn.commit()
    return {"status": body.status}


@app.post("/admin/users/{user_id}/role")
def admin_set_role(user_id: int, body: RoleRequest, user=Depends(require_admin)):
    _not_self(user, user_id, "change the role of")
    with engine.connect() as conn:
        target = _user_exists(conn, user_id)
        if target["role"] == "patient":
            raise HTTPException(400, "Patient accounts cannot be changed to staff accounts.")
        conn.execute(text("UPDATE users SET role = :r WHERE id = :i"), {"r": body.role, "i": user_id})
        auth.end_all_sessions(conn, user_id)   # the new role applies from their next login
        conn.commit()
    return {"role": body.role}


@app.post("/admin/users/{user_id}/reset-password")
def admin_reset_password(user_id: int, body: ResetPasswordRequest, user=Depends(require_admin)):
    _not_self(user, user_id, "reset the password of")
    auth.check_password_rules(body.temporary_password)
    with engine.connect() as conn:
        _user_exists(conn, user_id)
        conn.execute(text("""
            UPDATE users SET password_hash = :h, must_change_password = TRUE,
                   failed_logins = 0, locked_until = NULL WHERE id = :i
        """), {"h": auth.hash_password(body.temporary_password), "i": user_id})
        auth.end_all_sessions(conn, user_id)
        conn.commit()
    return {"reset": True}


@app.get("/admin/users/{user_id}/entries")
def admin_user_entries(user_id: int, user=Depends(require_admin)):
    """Everything one person filed or signed, newest first."""
    with engine.connect() as conn:
        _user_exists(conn, user_id)
        rows = conn.execute(text("""
            SELECT e.id, e.timestamp, e.patient_id AS mrn, e.field_name, e.value, e.submitted_value,
                   e.submitted_unit, e.rule_severity, e.status, e.corrects_event_id,
                   e.correction_reason, e.correction_note, e.signed_at
            FROM validation_events e
            WHERE e.entered_by_user_id = :u OR e.signed_by_user_id = :u
            ORDER BY e.timestamp DESC, e.id DESC LIMIT 500
        """), {"u": user_id}).mappings().all()
    result = []
    for row in rows:
        item = dict(row)
        item["timestamp"] = iso(item["timestamp"])
        item["signed_at"] = iso(item["signed_at"])
        result.append(item)
    return result


@app.get("/admin/patients")
def admin_patients(user=Depends(require_admin)):
    with engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT p.id, p.mrn, p.first_name, p.last_name, p.dob, p.sex, p.created_at, p.merged_into,
                   m.mrn AS merged_into_mrn,
                   u.id AS account_id, u.email AS account_email,
                   (SELECT COUNT(*) FROM validation_events e WHERE e.patient_id = p.mrn) AS readings
            FROM patients p
            LEFT JOIN patients m ON m.id = p.merged_into
            LEFT JOIN users u ON u.patient_id = p.id
            ORDER BY p.merged_into IS NOT NULL, p.last_name, p.first_name LIMIT 1000
        """)).mappings().all()
    result = []
    for row in rows:
        item = dict(row)
        item["dob"] = item["dob"].isoformat()
        item["created_at"] = iso(item["created_at"])
        result.append(item)
    return result


@app.post("/admin/link")
def admin_link(body: LinkRequest, user=Depends(require_admin)):
    with engine.connect() as conn:
        target = _user_exists(conn, body.user_id)
        if target["role"] != "patient":
            raise HTTPException(400, "Only patient accounts can be linked to a patient record.")
        patient = _patient_or_404(conn, body.mrn)
        if conn.execute(text("SELECT COUNT(*) FROM users WHERE patient_id = :p AND id <> :u"),
                        {"p": patient["id"], "u": body.user_id}).scalar():
            raise HTTPException(409, "This patient record is already linked to another account.")
        conn.execute(text("UPDATE users SET patient_id = :p WHERE id = :u"), {"p": patient["id"], "u": body.user_id})
        conn.commit()
    return {"linked": True, "mrn": patient["mrn"]}


@app.post("/admin/users/{user_id}/unlink")
def admin_unlink(user_id: int, user=Depends(require_admin)):
    with engine.connect() as conn:
        _user_exists(conn, user_id)
        conn.execute(text("UPDATE users SET patient_id = NULL WHERE id = :u"), {"u": user_id})
        conn.commit()
    return {"unlinked": True}


@app.post("/admin/patients/merge")
def admin_merge(body: MergeRequest, user=Depends(require_admin)):
    with engine.connect() as conn:
        return patient_service.merge(conn, body.keep_mrn, body.merge_mrn, body.reason, user["id"])


@app.get("/admin/merges")
def admin_merges(user=Depends(require_admin)):
    with engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT m.id, m.kept_mrn, m.merged_mrn, m.readings_moved, m.reason, m.merged_at,
                   CONCAT(u.first_name, ' ', u.last_name) AS merged_by
            FROM patient_merges m LEFT JOIN users u ON u.id = m.merged_by_user_id
            ORDER BY m.merged_at DESC LIMIT 200
        """)).mappings().all()
    return [dict(r, merged_at=iso(r["merged_at"])) for r in rows]


# older single-reading APIs
# Kept for API clients and the integration test. Staff only; the reading is filed
# immediately (there is no separate check step here).
@app.post("/validate/vitals")
def validate_vitals(request: VitalSignRequest, user=Depends(require_staff)):
    return validation_service.validate_vital(
        field=request.field, value=request.value, age=request.age, sex=request.sex,
        unit=request.unit, patient_id=request.patient_id,
        role=user["role"], entered_by=user["id"])


# Needs the HAPI FHIR server running in Docker (it looks up the patient's age and sex).
@app.post("/validate/fhir-observation")
def validate_fhir_observation(observation: dict, user=Depends(require_staff)):
    parsed = parse_observation(observation)
    if "error" in parsed:
        return parsed
    subject = observation.get("subject") or {}
    return validation_service.validate_vital(
        field=parsed["field"], value=parsed["value"], age=parsed["age"], sex=parsed["sex"],
        patient_id=subject.get("reference"), role=user["role"], entered_by=user["id"])


# analytics (staff)
# Readings replaced by a correction are left out of every count: their value was wrong.

@app.get("/analytics/alerts-by-severity")
def alerts_by_severity(user=Depends(require_staff)):
    with engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT rule_severity, COUNT(*) FROM validation_events
            WHERE status <> 'corrected' GROUP BY rule_severity
        """)).fetchall()
    counts = {"ok": 0, "warning": 0, "critical": 0, "implausible": 0, "unknown": 0}
    for severity, number in rows:
        counts[severity] = number
    return counts


@app.get("/analytics/duplicates")
def duplicates_summary(user=Depends(require_staff)):
    with engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT duplicate_status, COUNT(*) FROM validation_events
            WHERE status <> 'corrected'
              AND duplicate_status IN ('possible_duplicate', 'probable_duplicate', 'exact_duplicate')
            GROUP BY duplicate_status
        """)).fetchall()
    counts = {"possible_duplicate": 0, "probable_duplicate": 0, "exact_duplicate": 0}
    for status, number in rows:
        counts[status] = number
    counts["total_flagged"] = sum(counts.values())
    return counts


@app.get("/analytics/alerts-by-field")
def alerts_by_field(user=Depends(require_staff)):
    """For each vital sign: how many readings ended as each severity."""
    with engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT field_name, rule_severity, COUNT(*) AS n FROM validation_events
            WHERE status <> 'corrected' GROUP BY field_name, rule_severity
        """)).fetchall()
    result = {}
    for field, severity, n in rows:
        result.setdefault(field, {"ok": 0, "warning": 0, "critical": 0, "implausible": 0, "unknown": 0})
        result[field][severity] = n
    return result


@app.get("/analytics/alerts-over-time")
def alerts_over_time(days: int = Query(default=14, ge=1, le=90),
                     tz_offset: int = Query(default=0, ge=-840, le=840),
                     user=Depends(require_staff)):
    """
    Readings per day for the last N days, every day present even when 0.
    tz_offset: the viewer's offset from UTC in minutes (-480 in California in winter), so
    "a day" is the viewer's day, not the database server's (which runs on UTC).
    """
    shift = tz_offset - offset_minutes()          # minutes to move database time to viewer time
    with engine.connect() as conn:
        today = conn.execute(text("SELECT DATE(NOW() + INTERVAL :s MINUTE)"), {"s": shift}).scalar()
        rows = conn.execute(text("""
            SELECT DATE(timestamp + INTERVAL :s MINUTE) AS day, rule_severity, COUNT(*) AS n
            FROM validation_events
            WHERE status <> 'corrected'
              AND timestamp + INTERVAL :s MINUTE >= :first_day
            GROUP BY DATE(timestamp + INTERVAL :s MINUTE), rule_severity
        """), {"s": shift, "first_day": today - timedelta(days=days - 1)}).fetchall()
    series = {}
    for i in range(days - 1, -1, -1):
        day = (today - timedelta(days=i)).isoformat()
        series[day] = {"day": day, "ok": 0, "warning": 0, "critical": 0, "implausible": 0, "unknown": 0}
    for day, severity, n in rows:
        key = day.isoformat()
        if key in series:
            series[key][severity] = n
    return list(series.values())


@app.get("/analytics/corrections")
def corrections_summary(user=Depends(require_staff)):
    """How many readings were corrected, by reason."""
    with engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT correction_reason, COUNT(*) FROM validation_events
            WHERE corrects_event_id IS NOT NULL GROUP BY correction_reason
        """)).fetchall()
    counts = {key: 0 for key in CORRECTION_REASONS}
    for reason, n in rows:
        counts[reason] = n
    return counts


def _to_db_time(value, name):
    """
    ISO 8601 text with a UTC offset (what the browser sends, e.g. "2026-11-21T22:00:00.000Z")
    -> a naive datetime on the DATABASE's clock, to compare with validation_events.timestamp.
    Text without an offset is refused, because it would be read in the wrong time zone.
    """
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(400, f"{name} is not a valid date and time.")
    if parsed.tzinfo is None:
        raise HTTPException(400, f"{name} must include a time zone offset.")
    utc = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return utc + timedelta(minutes=offset_minutes())


def _time_filters(since, until, where, params):
    """Adds the From / To filters (ISO date-times; To is exclusive) to a WHERE list."""
    if since:
        where.append("e.timestamp >= :since")
        params["since"] = _to_db_time(since, "From")
    if until:
        where.append("e.timestamp < :until")
        params["until"] = _to_db_time(until, "To")
    if since and until and params["since"] >= params["until"]:
        raise HTTPException(400, "The From time must be before the To time.")


def _with_times(rows):
    result = []
    for row in rows:
        item = dict(row)
        item["timestamp"] = iso(item["timestamp"])
        item["time_ago"] = format_time_ago(item["seconds_ago"])
        result.append(item)
    return result


# GET /analytics/recent-alerts : the most recent readings across all patients (admin dashboard).
# patient_id (the MRN) is deliberately not selected, so this feed never shows whose reading it is.
# Admin only: clinicians see their own entries, with the patient, at /vitals/my-entries.
# With no filters it returns the newest 10. Filters (any combination):
#   entered_by : "me" or a user id
#   since, until : ISO 8601 date-times with a UTC offset (until is exclusive)
# With any filter it returns up to the newest 50 matches.
@app.get("/analytics/recent-alerts")
def recent_alerts(entered_by: Optional[str] = Query(default=None, pattern=r"^(me|\d{1,10})$"),
                  since: Optional[str] = Query(default=None, max_length=40),
                  until: Optional[str] = Query(default=None, max_length=40),
                  user=Depends(require_admin)):
    where, params = [], {}
    if entered_by is not None:
        where.append("e.entered_by_user_id = :by")
        params["by"] = user["id"] if entered_by == "me" else int(entered_by)
    _time_filters(since, until, where, params)
    params["limit"] = 50 if where else 10
    where_sql = ("WHERE " + " AND ".join(where)) if where else ""

    with engine.connect() as conn:
        rows = conn.execute(text(f"""
            SELECT e.id, e.timestamp, e.field_name, e.submitted_value, e.submitted_unit,
                   e.value, e.rule_severity, e.duplicate_status, e.message, e.status,
                   e.corrects_event_id,
                   CONCAT(u.first_name, ' ', u.last_name) AS entered_by_name, u.role AS entered_by_role,
                   TIMESTAMPDIFF(SECOND, e.timestamp, NOW()) AS seconds_ago
            FROM validation_events e LEFT JOIN users u ON u.id = e.entered_by_user_id
            {where_sql}
            ORDER BY e.timestamp DESC, e.id DESC
            LIMIT :limit
        """), params).mappings().all()
    return _with_times(rows)


# GET /analytics/entered-by : everyone who has filed at least one reading, for the
# "Entered by" filter on the admin dashboard's Latest readings.
@app.get("/analytics/entered-by")
def entered_by_list(user=Depends(require_admin)):
    with engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT u.id, u.first_name, u.last_name, u.role
            FROM users u
            WHERE EXISTS (SELECT 1 FROM validation_events e WHERE e.entered_by_user_id = u.id)
            ORDER BY u.last_name, u.first_name
        """)).mappings().all()
    return [dict(row) for row in rows]


# GET /vitals/my-entries : readings the logged-in person filed (including corrections they
# signed), newest first, with the patient's name and MRN so the chart can be opened from it.
# Only ever the caller's own entries. since / until work like /analytics/recent-alerts.
# Newest 10 without a date filter, up to 50 with one.
@app.get("/vitals/my-entries")
def my_entries(since: Optional[str] = Query(default=None, max_length=40),
               until: Optional[str] = Query(default=None, max_length=40),
               user=Depends(require_staff)):
    where, params = ["e.entered_by_user_id = :me"], {"me": user["id"]}
    _time_filters(since, until, where, params)
    params["limit"] = 50 if (since or until) else 10

    with engine.connect() as conn:
        rows = conn.execute(text(f"""
            SELECT e.id, e.timestamp, e.patient_id AS mrn, p.first_name, p.last_name,
                   e.field_name, e.submitted_value, e.submitted_unit,
                   e.value, e.rule_severity, e.duplicate_status, e.status, e.corrects_event_id,
                   TIMESTAMPDIFF(SECOND, e.timestamp, NOW()) AS seconds_ago
            FROM validation_events e LEFT JOIN patients p ON p.mrn = e.patient_id
            WHERE {" AND ".join(where)}
            ORDER BY e.timestamp DESC, e.id DESC
            LIMIT :limit
        """), params).mappings().all()
    return _with_times(rows)
