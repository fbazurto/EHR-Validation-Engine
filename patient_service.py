# Patient records: search, create (with duplicate-patient warnings), automatic MRNs,
# activation codes for the patient portal, merges, and reading history.
#
# Safeguards against patient-identity errors:
#   - MRNs are random 8-digit numbers chosen by the system, never typed by a person,
#     and never sequential (so they cannot be guessed by counting).
#   - Before a new patient is created, records with the same date of birth or a
#     similar-sounding name are shown, and the clinician must confirm "this is a new
#     patient". The same name + DOB + sex gets a stronger warning, but is not blocked
#     (two different people can share all three).
#   - Duplicates that slip through are fixed by an admin merge, which is recorded in
#     patient_merges and never deletes anything.
#   - A name, date of birth, or sex entered wrong is fixed with an edit that needs a
#     reason and is recorded in patient_edits (old value, new value, who, when).
#     The MRN never changes.

import hashlib
import json
import re
import secrets
from datetime import date, datetime

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from auth import clean_name
from db_clock import iso


ACTIVATION_DAYS = 30
# No 0/O or 1/I/L, so a code read aloud or copied by hand is not mistyped
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"

PATIENT_COLUMNS = "id, mrn, first_name, last_name, dob, sex, created_at, merged_into"


# small helpers
def age_on(dob, on_day=None):
    """Age in whole years on a given day (today when not given)."""
    on_day = on_day or date.today()
    return on_day.year - dob.year - ((on_day.month, on_day.day) < (dob.month, dob.day))


def to_dict(row):
    """A patient row as JSON-friendly values, with the current age added."""
    if row is None:
        return None
    p = dict(row)
    p["age"] = age_on(p["dob"])
    p["dob"] = p["dob"].isoformat()
    if p.get("created_at") is not None:
        p["created_at"] = iso(p["created_at"])
    return p


def parse_dob(text_value):
    """Accepts 2024-03-14 or 03/14/2024. Returns a date or None."""
    text_value = (text_value or "").strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(text_value, fmt).date()
        except ValueError:
            pass
    return None


def check_dob(dob):
    if dob is None:
        raise HTTPException(400, "Enter a valid date of birth.")
    if dob > date.today():
        raise HTTPException(400, "The date of birth cannot be in the future.")
    if age_on(dob) > 120:
        raise HTTPException(400, "The date of birth gives an age over 120.")
    return dob


# lookups
def get_by_mrn(conn, mrn, follow_merge=True):
    """
    Returns a patient dict, or None.
    If the record was merged into another one, the kept record is returned instead,
    with "merged_from" set to the MRN that was asked for.
    """
    row = conn.execute(text(f"SELECT {PATIENT_COLUMNS} FROM patients WHERE mrn = :m"),
                       {"m": (mrn or "").strip()}).mappings().first()
    if row is None:
        return None
    if follow_merge and row["merged_into"]:
        kept = get_by_id(conn, row["merged_into"])
        if kept:
            kept["merged_from"] = row["mrn"]
        return kept
    return to_dict(row)


def get_by_id(conn, patient_id):
    row = conn.execute(text(f"SELECT {PATIENT_COLUMNS} FROM patients WHERE id = :i"),
                       {"i": patient_id}).mappings().first()
    if row is not None and row["merged_into"]:
        return get_by_id(conn, row["merged_into"])
    return to_dict(row)


def search(conn, query):
    """
    One search box:
      - a date (2024-03-14 or 03/14/2024)  -> patients born that day
      - otherwise                          -> exact MRN, OR every word matches part of
                                              the first or last name ("riv ana", "Rivera, Ana")
    Merged records are left out. At most 50 results.
    """
    query = (query or "").strip()
    if len(query) < 2:
        raise HTTPException(400, "Type at least 2 characters: a name, an MRN, or a date of birth.")

    dob = parse_dob(query)
    if dob is not None:
        rows = conn.execute(text(f"""
            SELECT {PATIENT_COLUMNS} FROM patients
            WHERE merged_into IS NULL AND dob = :d
            ORDER BY last_name, first_name LIMIT 50
        """), {"d": dob}).mappings().all()
        return [to_dict(r) for r in rows]

    words = [w for w in re.split(r"[\s,]+", query) if w][:4]
    conditions, params = [], {"mrn": query}
    for i, word in enumerate(words):
        # LIKE wildcards typed by the user are treated as plain characters
        safe = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        params[f"w{i}"] = f"%{safe}%"
        conditions.append(f"(first_name LIKE :w{i} OR last_name LIKE :w{i})")
    rows = conn.execute(text(f"""
        SELECT {PATIENT_COLUMNS} FROM patients
        WHERE merged_into IS NULL AND (mrn = :mrn OR ({' AND '.join(conditions)}))
        ORDER BY (mrn = :mrn) DESC, last_name, first_name LIMIT 50
    """), params).mappings().all()
    return [to_dict(r) for r in rows]


def possible_matches(conn, first_name, last_name, dob, sex, exclude_id=None):
    """
    Existing patients that might be the same person:
      same date of birth, OR a similar-sounding first AND last name (MySQL SOUNDEX,
      so "Smith"/"Smyth" and "Jon"/"John" match).
    exclude_id leaves one record out (the patient being edited).
    Each match says why it was listed. "exact" = same name, DOB, and sex.
    """
    rows = conn.execute(text(f"""
        SELECT {PATIENT_COLUMNS},
               (SOUNDEX(last_name) = SOUNDEX(:last) AND SOUNDEX(first_name) = SOUNDEX(:first)) AS name_alike
        FROM patients
        WHERE merged_into IS NULL AND id <> :exclude
          AND (dob = :dob
               OR (SOUNDEX(last_name) = SOUNDEX(:last) AND SOUNDEX(first_name) = SOUNDEX(:first)))
        ORDER BY last_name, first_name LIMIT 20
    """), {"dob": dob, "first": first_name, "last": last_name, "exclude": exclude_id or 0}).mappings().all()

    matches = []
    for row in rows:
        p = to_dict(row)
        name_alike = bool(p.pop("name_alike"))
        same_name = (p["first_name"].lower() == first_name.lower()
                     and p["last_name"].lower() == last_name.lower())
        same_dob = row["dob"] == dob
        reasons = []
        if same_name:
            reasons.append("same name")
        elif name_alike:
            reasons.append("similar-sounding name")
        if same_dob:
            reasons.append("same date of birth")
        if p["sex"] == sex:
            reasons.append("same sex")
        p["reasons"] = reasons
        p["exact"] = same_name and same_dob and p["sex"] == sex
        matches.append(p)
    # Strongest matches first
    matches.sort(key=lambda m: (not m["exact"], -len(m["reasons"])))
    return matches


def _new_mrn(conn):
    """A random 8-digit MRN that no patient has and no earlier reading used."""
    for _ in range(50):
        mrn = str(secrets.randbelow(90_000_000) + 10_000_000)
        taken = conn.execute(text("""
            SELECT (SELECT COUNT(*) FROM patients WHERE mrn = :m)
                 + (SELECT COUNT(*) FROM validation_events WHERE patient_id = :m)
        """), {"m": mrn}).scalar()
        if not taken:
            return mrn
    raise HTTPException(500, "Could not assign an MRN. Try again.")


def create(conn, first_name, last_name, dob, sex, created_by, confirm_new=False):
    """
    Creates a patient and assigns an MRN.
    If possible matches exist and confirm_new is False, nothing is created: a 409 error
    is raised whose detail lists the matches, so the page can ask the clinician to
    pick one of them or confirm this is a new patient.
    Commits on success and returns the new patient.
    """
    first_name = clean_name(first_name, "first name")
    last_name = clean_name(last_name, "last name")
    dob = check_dob(dob)
    if sex not in ("M", "F"):
        raise HTTPException(400, "Choose the patient's sex.")

    matches = possible_matches(conn, first_name, last_name, dob, sex)
    if matches and not confirm_new:
        raise HTTPException(409, {
            "message": "Possible existing patient. Check these records before creating a new one.",
            "matches": matches,
        })

    # Retry if two patients were created at the same moment with the same random MRN
    for _ in range(3):
        mrn = _new_mrn(conn)
        try:
            result = conn.execute(text("""
                INSERT INTO patients (mrn, first_name, last_name, dob, sex, created_by_user_id)
                VALUES (:mrn, :first, :last, :dob, :sex, :by)
            """), {"mrn": mrn, "first": first_name, "last": last_name,
                   "dob": dob, "sex": sex, "by": created_by})
            conn.commit()
            return get_by_id(conn, result.lastrowid)
        except IntegrityError:
            conn.rollback()
    raise HTTPException(500, "Could not assign an MRN. Try again.")


# editing details
EDITABLE_FIELDS = ("first_name", "last_name", "dob", "sex")


def update(conn, patient, first_name, last_name, dob, sex, reason, edited_by, confirm=False):
    """
    Changes a patient's name, date of birth, or sex. patient is the dict from get_by_mrn.
    A reason is required. Only the fields that actually change are recorded, in
    patient_edits, with their old and new values.
    If the new details look like another existing patient and confirm is False, nothing
    is saved: a 409 error lists the matches, like create().
    Readings already filed keep the result they were checked with.
    Commits on success and returns the updated patient.
    """
    new = {
        "first_name": clean_name(first_name, "first name"),
        "last_name": clean_name(last_name, "last name"),
        "dob": check_dob(dob),
        "sex": sex,
    }
    if sex not in ("M", "F"):
        raise HTTPException(400, "Choose the patient's sex.")
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise HTTPException(400, "Give a reason for the change.")

    old = {"first_name": patient["first_name"], "last_name": patient["last_name"],
           "dob": date.fromisoformat(patient["dob"]), "sex": patient["sex"]}
    changes = {f: {"from": str(old[f]), "to": str(new[f])} for f in EDITABLE_FIELDS if old[f] != new[f]}
    if not changes:
        raise HTTPException(400, "Nothing was changed.")

    # Only worth asking when the identifying details changed
    if not confirm and (set(changes) & {"first_name", "last_name", "dob"}):
        matches = possible_matches(conn, new["first_name"], new["last_name"], new["dob"], new["sex"],
                                   exclude_id=patient["id"])
        if matches:
            raise HTTPException(409, {
                "message": "With these details, this record looks like another existing patient. Check before saving.",
                "matches": matches,
            })

    conn.execute(text("""
        UPDATE patients SET first_name = :first_name, last_name = :last_name, dob = :dob, sex = :sex
        WHERE id = :id
    """), {**new, "id": patient["id"]})
    conn.execute(text("""
        INSERT INTO patient_edits (patient_id, changes, reason, edited_by_user_id)
        VALUES (:p, :c, :r, :by)
    """), {"p": patient["id"], "c": json.dumps(changes), "r": reason, "by": edited_by})
    conn.commit()
    return get_by_id(conn, patient["id"])


def edit_history(conn, patient_id):
    """Every change to a patient's details, newest first, with who made it."""
    rows = conn.execute(text("""
        SELECT e.id, e.changes, e.reason, e.edited_at,
               CONCAT(u.first_name, ' ', u.last_name) AS edited_by, u.role AS edited_by_role
        FROM patient_edits e LEFT JOIN users u ON u.id = e.edited_by_user_id
        WHERE e.patient_id = :p
        ORDER BY e.edited_at DESC, e.id DESC
    """), {"p": patient_id}).mappings().all()
    return [dict(r, changes=json.loads(r["changes"]), edited_at=iso(r["edited_at"])) for r in rows]


# reading history
def readings(conn, mrn):
    """
    Every reading for a patient, oldest first, including corrected (replaced) ones.
    Each row says who entered it, and for corrections who signed, when, and why.
    seconds_since_filed is used to decide whether the 12-hour correction window is open.
    """
    rows = conn.execute(text("""
        SELECT e.id, e.timestamp, e.field_name, e.value, e.submitted_value, e.submitted_unit,
               e.normalized_unit, e.rule_severity, e.message, e.duplicate_status,
               e.status, e.corrects_event_id, e.correction_reason, e.correction_note,
               e.signed_at, e.entered_by_user_id,
               COALESCE(e.measured_at, e.timestamp) AS measured_at,
               TIMESTAMPDIFF(SECOND, e.timestamp, NOW()) AS seconds_since_filed,
               CONCAT(u.first_name, ' ', u.last_name) AS entered_by_name, u.role AS entered_by_role,
               CONCAT(s.first_name, ' ', s.last_name) AS signed_by_name
        FROM validation_events e
        LEFT JOIN users u ON u.id = e.entered_by_user_id
        LEFT JOIN users s ON s.id = e.signed_by_user_id
        WHERE e.patient_id = :mrn
        ORDER BY COALESCE(e.measured_at, e.timestamp), e.id
    """), {"mrn": mrn}).mappings().all()

    result = []
    for row in rows:
        item = dict(row)
        item["timestamp"] = iso(item["timestamp"])
        item["measured_at"] = iso(item["measured_at"])
        item["signed_at"] = iso(item["signed_at"])
        result.append(item)
    return result


# activation codes
def _code_hash(code):
    normalized = re.sub(r"[^A-Z0-9]", "", (code or "").upper())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def new_activation_code(conn, patient_id, created_by):
    """
    Makes a one-time code (like "K7QM-3XPR") that links a patient account to this record.
    Any earlier unused code for the same patient stops working.
    Only the hash is stored, so the code is shown once and cannot be looked up later.
    """
    if conn.execute(text("SELECT COUNT(*) FROM users WHERE patient_id = :p"), {"p": patient_id}).scalar():
        raise HTTPException(409, "This patient already has a portal account linked.")
    raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
    conn.execute(text("""
        UPDATE activation_codes SET expires_at = NOW()
        WHERE patient_id = :p AND used_at IS NULL AND expires_at > NOW()
    """), {"p": patient_id})
    conn.execute(text("""
        INSERT INTO activation_codes (code_hash, patient_id, created_by_user_id, expires_at)
        VALUES (:h, :p, :by, NOW() + INTERVAL :days DAY)
    """), {"h": _code_hash(raw), "p": patient_id, "by": created_by, "days": ACTIVATION_DAYS})
    expires = conn.execute(text("SELECT NOW() + INTERVAL :days DAY"), {"days": ACTIVATION_DAYS}).scalar()
    conn.commit()
    return {"code": raw[:4] + "-" + raw[4:], "expires_at": iso(expires), "valid_days": ACTIVATION_DAYS}


def redeem_activation_code(conn, user_id, code):
    """Links a patient account to the record the code belongs to. Commits on success."""
    row = conn.execute(text("""
        SELECT id, patient_id, used_at IS NOT NULL AS used, expires_at <= NOW() AS expired
        FROM activation_codes WHERE code_hash = :h
    """), {"h": _code_hash(code)}).mappings().first()
    # The same message for unknown, used, and expired codes
    if row is None or row["used"] or row["expired"]:
        raise HTTPException(400, "This activation code is incorrect, expired, or already used. Ask your care team for a new one.")

    if conn.execute(text("SELECT patient_id FROM users WHERE id = :u"), {"u": user_id}).scalar():
        raise HTTPException(409, "Your account is already linked to a patient record.")

    # Follow a merge, so a code made before the merge links to the kept record
    patient = get_by_id(conn, row["patient_id"])
    if conn.execute(text("SELECT COUNT(*) FROM users WHERE patient_id = :p"), {"p": patient["id"]}).scalar():
        raise HTTPException(409, "This patient record is already linked to another account.")

    conn.execute(text("UPDATE users SET patient_id = :p WHERE id = :u"), {"p": patient["id"], "u": user_id})
    conn.execute(text("UPDATE activation_codes SET used_at = NOW(), used_by_user_id = :u WHERE id = :i"),
                 {"u": user_id, "i": row["id"]})
    conn.commit()
    return patient


# merge
def merge(conn, keep_mrn, merge_mrn, reason, admin_id):
    """
    Moves every reading from the duplicate record (merge_mrn) to the kept record
    (keep_mrn), marks the duplicate as merged, and records the merge. Nothing is deleted.
    """
    reason = (reason or "").strip()
    if not reason:
        raise HTTPException(400, "Give a reason for the merge.")
    keep = get_by_mrn(conn, keep_mrn, follow_merge=False)
    dupe = get_by_mrn(conn, merge_mrn, follow_merge=False)
    if keep is None or dupe is None:
        raise HTTPException(404, "Both MRNs must belong to existing patients.")
    if keep["id"] == dupe["id"]:
        raise HTTPException(400, "Choose two different patients.")
    if keep["merged_into"] or dupe["merged_into"]:
        raise HTTPException(400, "One of these records was already merged.")

    dupe_account = conn.execute(text("SELECT id FROM users WHERE patient_id = :p"), {"p": dupe["id"]}).scalar()
    keep_account = conn.execute(text("SELECT id FROM users WHERE patient_id = :p"), {"p": keep["id"]}).scalar()
    if dupe_account and keep_account:
        raise HTTPException(409, "Both records have a portal account. Unlink one account first.")

    moved = conn.execute(text("UPDATE validation_events SET patient_id = :k WHERE patient_id = :d"),
                         {"k": keep["mrn"], "d": dupe["mrn"]}).rowcount
    conn.execute(text("UPDATE patients SET merged_into = :k WHERE id = :d"), {"k": keep["id"], "d": dupe["id"]})
    if dupe_account:
        conn.execute(text("UPDATE users SET patient_id = :k WHERE id = :u"), {"k": keep["id"], "u": dupe_account})
    conn.execute(text("""
        UPDATE activation_codes SET expires_at = NOW()
        WHERE patient_id = :d AND used_at IS NULL AND expires_at > NOW()
    """), {"d": dupe["id"]})
    conn.execute(text("""
        INSERT INTO patient_merges (kept_patient_id, merged_patient_id, kept_mrn, merged_mrn,
                                    readings_moved, reason, merged_by_user_id)
        VALUES (:k, :d, :km, :dm, :n, :r, :by)
    """), {"k": keep["id"], "d": dupe["id"], "km": keep["mrn"], "dm": dupe["mrn"],
           "n": moved, "r": reason, "by": admin_id})
    conn.commit()
    return {"kept": get_by_id(conn, keep["id"]), "merged_mrn": dupe["mrn"], "readings_moved": moved}
