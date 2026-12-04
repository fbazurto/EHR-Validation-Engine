# Tests for signed corrections.
# Rules: the original is never overwritten; the signature is the user's password;
# the time comes from the server; a reason is required; a clinician may correct only
# their own readings within 12 hours of first filing; after that only an admin can.
# Run with: venv\Scripts\python.exe -m pytest test_corrections.py -v

import secrets

from sqlalchemy import text

from validation_service import engine
from conftest import PASSWORD
from test_patients import unique_last


def setup_reading(made, role="rn", value=1200):
    """A clinician, a patient, and one filed reading (1200 = a typo for 120)."""
    user = made.user(role)
    client = made.client(user)
    patient = made.patient(client, last=unique_last())
    filed = client.post("/vitals/file", json={"mrn": patient["mrn"],
                                              "readings": [{"field": "systolic_bp", "value": value}]}).json()
    return user, client, patient, filed["results"][0]["event_id"]


def fix(value=120, **extra):
    return {"reason": "wrong_value", "note": "Typed an extra zero", "password": PASSWORD, "value": value, **extra}


def row(event_id):
    with engine.connect() as conn:
        return conn.execute(text("SELECT * FROM validation_events WHERE id = :i"), {"i": event_id}).mappings().first()


def age_reading(event_id, hours):
    with engine.begin() as conn:
        conn.execute(text("UPDATE validation_events SET timestamp = NOW() - INTERVAL :h HOUR WHERE id = :i"),
                     {"h": hours, "i": event_id})


def test_own_correction_keeps_the_original_and_records_the_signature(made):
    user, client, patient, event_id = setup_reading(made)
    r = client.post(f"/vitals/{event_id}/correct", json=fix())
    assert r.status_code == 200, r.text
    new_id = r.json()["event_id"]
    assert r.json()["severity"] == "ok"           # the corrected value is checked again

    original, correction = row(event_id), row(new_id)
    assert original["status"] == "corrected" and original["value"] == 1200     # kept, not overwritten
    assert correction["corrects_event_id"] == event_id
    assert correction["correction_reason"] == "wrong_value"
    assert correction["correction_note"] == "Typed an extra zero"
    assert correction["signed_by_user_id"] == user["id"] and correction["signed_at"] is not None
    assert correction["measured_at"] == original["timestamp"]                  # plotted at the original time

    history = client.get(f"/patients/{patient['mrn']}/readings").json()["readings"]
    assert [h["status"] for h in history] == ["corrected", "filed"]

def test_wrong_password_signature_changes_nothing(made):
    _, client, _, event_id = setup_reading(made)
    r = client.post(f"/vitals/{event_id}/correct", json=fix(password="wrong1"))
    assert r.status_code == 403
    assert row(event_id)["status"] == "filed"

def test_reason_and_note_are_required(made):
    _, client, _, event_id = setup_reading(made)
    assert client.post(f"/vitals/{event_id}/correct", json=fix(reason="because")).status_code == 422
    assert client.post(f"/vitals/{event_id}/correct", json=fix(note="")).status_code == 422

def test_cannot_correct_someone_elses_reading(made):
    _, _, _, event_id = setup_reading(made)
    other = made.client(made.user("rn"))
    r = other.post(f"/vitals/{event_id}/correct", json=fix())
    assert r.status_code == 403
    assert row(event_id)["status"] == "filed"

def test_after_12_hours_only_an_admin_can_correct(made):
    _, client, _, event_id = setup_reading(made, role="cna")
    age_reading(event_id, 13)
    r = client.post(f"/vitals/{event_id}/correct", json=fix())
    assert r.status_code == 403 and "12 hours" in r.json()["detail"]
    admin = made.client(made.user("admin"))
    assert admin.post(f"/vitals/{event_id}/correct", json=fix()).status_code == 200

def test_cna_correction_needs_no_cosign(made):
    _, client, _, event_id = setup_reading(made, role="cna")
    r = client.post(f"/vitals/{event_id}/correct", json=fix())
    assert r.status_code == 200
    assert row(r.json()["event_id"])["status"] == "filed"

def test_correcting_a_correction_does_not_restart_the_12_hours(made):
    _, client, _, event_id = setup_reading(made)
    first_fix = client.post(f"/vitals/{event_id}/correct", json=fix(value=130)).json()["event_id"]
    age_reading(event_id, 13)            # the ORIGINAL was filed 13 hours ago
    r = client.post(f"/vitals/{first_fix}/correct", json=fix(value=120))
    assert r.status_code == 403

def test_cannot_correct_twice(made):
    _, client, _, event_id = setup_reading(made)
    assert client.post(f"/vitals/{event_id}/correct", json=fix()).status_code == 200
    assert client.post(f"/vitals/{event_id}/correct", json=fix()).status_code == 403

def test_wrong_patient_moves_the_reading(made):
    _, client, first_patient, event_id = setup_reading(made, value=118)
    right_patient = made.patient(client, last=unique_last())
    r = client.post(f"/vitals/{event_id}/correct", json={
        "reason": "wrong_patient", "note": "Charted on the wrong chart", "password": PASSWORD,
        "target_mrn": right_patient["mrn"]})
    assert r.status_code == 200, r.text
    moved = client.get(f"/patients/{right_patient['mrn']}/readings").json()["readings"]
    assert len(moved) == 1 and moved[0]["value"] == 118
    left = client.get(f"/patients/{first_patient['mrn']}/readings").json()["readings"]
    assert left[0]["status"] == "corrected"

def test_history_says_who_may_correct(made):
    _, client, patient, event_id = setup_reading(made)
    mine = client.get(f"/patients/{patient['mrn']}/readings").json()["readings"][0]
    assert mine["can_correct"] is True
    other = made.client(made.user("physician"))
    theirs = other.get(f"/patients/{patient['mrn']}/readings").json()["readings"][0]
    assert theirs["can_correct"] is False and theirs["correct_blocked_reason"]

def test_corrected_readings_leave_the_alert_counts(made):
    _, client, _, event_id = setup_reading(made)
    before = client.get("/analytics/alerts-by-severity").json()
    client.post(f"/vitals/{event_id}/correct", json=fix())
    after = client.get("/analytics/alerts-by-severity").json()
    assert after["implausible"] == before["implausible"] - 1
    assert after["ok"] == before["ok"] + 1
