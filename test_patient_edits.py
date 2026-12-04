# Tests for editing a patient's details (POST /patients/{mrn}/details, GET /patients/{mrn}/edits).
# Rules: a reason is required; only real changes are saved; every change is recorded with
# old and new values, who, and when; the MRN never changes; new details that look like
# another patient need confirming; readings already filed keep their result.
# Run with: venv\Scripts\python.exe -m pytest test_patient_edits.py -v

from sqlalchemy import text

from validation_service import engine
from test_patients import unique_last


def details(patient, **changes):
    body = {"first_name": patient["first_name"], "last_name": patient["last_name"],
            "dob": patient["dob"], "sex": patient["sex"], "reason": "Fixing a registration mistake"}
    body.update(changes)
    return body


def edit(client, patient, **changes):
    return client.post(f"/patients/{patient['mrn']}/details", json=details(patient, **changes))


def test_swapped_names_are_fixed_and_recorded(made):
    user = made.user("rn")
    client = made.client(user)
    last = unique_last()
    patient = made.patient(client, first=last, last="Alba")          # entered the wrong way round

    r = edit(client, patient, first_name="Alba", last_name=last, reason="First and last name were swapped")
    assert r.status_code == 200, r.text
    updated = r.json()
    assert (updated["first_name"], updated["last_name"]) == ("Alba", last)
    assert updated["mrn"] == patient["mrn"]                          # the MRN never changes

    history = client.get(f"/patients/{patient['mrn']}/edits").json()
    assert len(history) == 1
    change = history[0]
    assert change["changes"] == {"first_name": {"from": last, "to": "Alba"},
                                 "last_name": {"from": "Alba", "to": last}}
    assert change["reason"] == "First and last name were swapped"
    assert change["edited_by"] == "Test Rn" and change["edited_at"] is not None


def test_only_changed_fields_are_recorded(made):
    client = made.client(made.user("cna"))
    patient = made.patient(client, last=unique_last())
    assert edit(client, patient, sex="M").status_code == 200
    history = client.get(f"/patients/{patient['mrn']}/edits").json()
    assert history[0]["changes"] == {"sex": {"from": "F", "to": "M"}}


def test_a_reason_is_required(made):
    client = made.client(made.user("rn"))
    patient = made.patient(client, last=unique_last())
    assert edit(client, patient, sex="M", reason="  ").status_code == 400
    assert client.get(f"/patients/{patient['mrn']}").json()["sex"] == "F"


def test_nothing_changed_is_refused(made):
    client = made.client(made.user("rn"))
    patient = made.patient(client, last=unique_last())
    r = edit(client, patient)
    assert r.status_code == 400 and "Nothing" in r.json()["detail"]
    assert client.get(f"/patients/{patient['mrn']}/edits").json() == []


def test_bad_birth_dates_are_refused(made):
    client = made.client(made.user("rn"))
    patient = made.patient(client, last=unique_last())
    assert edit(client, patient, dob="2999-01-01").status_code == 400
    assert edit(client, patient, dob="1800-01-01").status_code == 400


def test_looking_like_another_patient_needs_confirming(made):
    client = made.client(made.user("rn"))
    last = unique_last()
    existing = made.patient(client, first="Maria", last=last, dob="1975-05-05")
    other = made.patient(client, first="Maria", last=unique_last(), dob="1990-01-01")

    # Typing the existing patient's details onto the other record
    r = edit(client, other, last_name=last, dob="1975-05-05")
    assert r.status_code == 409
    matches = r.json()["detail"]["matches"]
    assert existing["mrn"] in [m["mrn"] for m in matches]
    assert other["mrn"] not in [m["mrn"] for m in matches]           # never matches itself
    assert client.get(f"/patients/{other['mrn']}").json()["last_name"] != last   # nothing saved

    r = client.post(f"/patients/{other['mrn']}/details",
                    json=details(other, last_name=last, dob="1975-05-05", confirm=True))
    assert r.status_code == 200, r.text


def test_filed_readings_keep_their_result(made):
    client = made.client(made.user("rn"))
    patient = made.patient(client, last=unique_last(), dob="1981-03-14")
    filed = client.post("/vitals/file", json={"mrn": patient["mrn"],
                                              "readings": [{"field": "heart_rate", "value": 130}]}).json()
    event_id = filed["results"][0]["event_id"]
    with engine.connect() as conn:
        before = conn.execute(text("SELECT rule_severity FROM validation_events WHERE id = :i"), {"i": event_id}).scalar()

    assert edit(client, patient, dob="2024-01-01").status_code == 200    # now a toddler
    with engine.connect() as conn:
        after = conn.execute(text("SELECT rule_severity FROM validation_events WHERE id = :i"), {"i": event_id}).scalar()
    assert after == before
    assert client.get(f"/patients/{patient['mrn']}").json()["age"] < 5


def test_who_may_edit(made):
    staff = made.client(made.user("rn"))
    patient = made.patient(staff, last=unique_last())
    patient_client = made.client(made.user("patient"))
    assert patient_client.post(f"/patients/{patient['mrn']}/details", json=details(patient, sex="M")).status_code == 404
    assert patient_client.get(f"/patients/{patient['mrn']}/edits").status_code == 404
    anonymous = made.client()
    assert anonymous.post(f"/patients/{patient['mrn']}/details", json=details(patient, sex="M")).status_code == 401
    assert edit(staff, {**patient, "mrn": "00000000"}, sex="M").status_code == 404
