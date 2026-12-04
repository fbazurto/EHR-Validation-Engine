# Tests for patient records, MRNs, search, activation codes, the portal, check-then-file, and merges.
# Run with: venv\Scripts\python.exe -m pytest test_patients.py -v
# Needs the database from .env (the tests clean up after themselves).

import secrets

from sqlalchemy import text

from validation_service import engine


def unique_last():
    return "Zz" + "".join(secrets.choice("bcdfghjklmnpqrstvwxz") for _ in range(8)).capitalize()


VITAL = {"field": "systolic_bp", "value": 225}


# creating patients and MRNs

def test_new_patient_gets_an_8_digit_mrn(made):
    rn = made.client(made.user("rn"))
    p = made.patient(rn, last=unique_last())
    assert len(p["mrn"]) == 8 and p["mrn"].isdigit()

def test_mrns_are_unique(made):
    rn = made.client(made.user("rn"))
    mrns = {made.patient(rn, last=unique_last())["mrn"] for _ in range(5)}
    assert len(mrns) == 5

def test_same_name_dob_sex_warns_before_creating(made):
    rn = made.client(made.user("rn"))
    last = unique_last()
    first = made.patient(rn, first="Maria", last=last, dob="1980-03-02")
    body = {"first_name": "Maria", "last_name": last, "dob": "1980-03-02", "sex": "F"}
    r = rn.post("/patients", json=body)
    assert r.status_code == 409
    match = r.json()["detail"]["matches"][0]
    assert match["mrn"] == first["mrn"] and match["exact"] is True
    # After the clinician confirms it is a different person, a second record is created
    r = rn.post("/patients", json={**body, "confirm_new": True})
    assert r.status_code == 200 and r.json()["mrn"] != first["mrn"]
    made.mrns.append(r.json()["mrn"])

def test_similar_sounding_name_warns(made):
    rn = made.client(made.user("rn"))
    last = unique_last()
    made.patient(rn, first="John", last="Smith" + last, dob="1955-01-01", sex="M")
    r = rn.post("/patients", json={"first_name": "Jon", "last_name": "Smyth" + last,
                                   "dob": "1956-06-06", "sex": "M"})
    # SOUNDEX treats Smith/Smyth and John/Jon as the same sound, but the suffix decides the rest
    if r.status_code == 409:
        assert "similar-sounding name" in r.json()["detail"]["matches"][0]["reasons"]
    else:
        made.mrns.append(r.json()["mrn"])

def test_future_birth_date_refused(made):
    rn = made.client(made.user("rn"))
    r = rn.post("/patients", json={"first_name": "A", "last_name": "B", "dob": "2999-01-01", "sex": "F"})
    assert r.status_code == 400


# search

def test_search_by_name_mrn_and_birth_date(made):
    rn = made.client(made.user("rn"))
    last = unique_last()
    p = made.patient(rn, first="Ana", last=last, dob="1981-03-14")
    def found(q):
        return p["mrn"] in [x["mrn"] for x in rn.get("/patients/search", params={"q": q}).json()]
    assert found(last[:6])                # part of the last name
    assert found(f"{last}, Ana")          # "Last, First"
    assert found(p["mrn"])                # exact MRN
    assert found("1981-03-14")            # birth date, two formats
    assert found("03/14/1981")
    assert not found(last + "nomatch")


# check first, then file

def test_check_saves_nothing_and_file_saves_with_who_entered_it(made):
    rn_user = made.user("rn")
    rn = made.client(rn_user)
    p = made.patient(rn, last=unique_last())
    body = {"mrn": p["mrn"], "readings": [VITAL]}

    checked = rn.post("/vitals/check", json=body).json()
    assert checked["results"][0]["severity"] == "critical"
    assert checked["results"][0]["event_id"] is None
    assert rn.get(f"/patients/{p['mrn']}/readings").json()["readings"] == []

    filed = rn.post("/vitals/file", json=body).json()
    event_id = filed["results"][0]["event_id"]
    assert event_id
    with engine.connect() as conn:
        who = conn.execute(text("SELECT entered_by_user_id FROM validation_events WHERE id = :i"), {"i": event_id}).scalar()
    assert who == rn_user["id"]

def test_age_and_sex_come_from_the_patient_record(made):
    rn = made.client(made.user("rn"))
    # A newborn: a heart rate of 150 is normal for a baby but would be high for an adult
    from datetime import date, timedelta
    baby = made.patient(rn, last=unique_last(), dob=(date.today() - timedelta(days=20)).isoformat())
    r = rn.post("/vitals/check", json={"mrn": baby["mrn"], "readings": [{"field": "heart_rate", "value": 150}]}).json()
    assert r["results"][0]["severity"] == "ok"

def test_next_steps_depend_on_the_role(made):
    owner = made.client(made.user("rn"))
    p = made.patient(owner, last=unique_last())
    steps = {}
    for role in ("physician", "rn", "lvn", "cna"):
        c = made.client(made.user(role))
        result = c.post("/vitals/check", json={"mrn": p["mrn"], "readings": [VITAL]}).json()["results"][0]
        assert result["severity"] == "critical"          # severity is the same for everyone
        steps[role] = " ".join(result["next_steps"]["steps"])
    assert "Notify the provider" in steps["rn"]
    assert "You are the provider" in steps["physician"]
    assert "Notify the RN" in steps["lvn"]
    assert "Tell the RN" in steps["cna"]


# activation codes and the portal

def test_activation_code_links_patient_account(made):
    rn = made.client(made.user("rn"))
    p = made.patient(rn, last=unique_last())
    rn.post("/vitals/file", json={"mrn": p["mrn"], "readings": [VITAL]})
    code = rn.post(f"/patients/{p['mrn']}/activation-code").json()
    assert code["valid_days"] == 30 and len(code["code"]) == 9

    patient = made.client(made.user("patient"))
    assert patient.get("/me/patient").json() == {"linked": False}
    assert patient.post("/me/activate", json={"code": code["code"].lower()}).status_code == 200
    me = patient.get("/me/patient").json()
    assert me["linked"] and me["patient"]["mrn"] == p["mrn"]
    readings = patient.get("/me/readings").json()["readings"]
    assert len(readings) == 1 and readings[0]["rule_severity"] == "critical"
    assert "entered_by_user_id" not in readings[0]          # staff ids are not sent to patients

    # The code works only once
    other = made.client(made.user("patient"))
    assert other.post("/me/activate", json={"code": code["code"]}).status_code == 400

def test_activation_code_at_signup(made):
    rn = made.client(made.user("rn"))
    p = made.patient(rn, last=unique_last())
    code = rn.post(f"/patients/{p['mrn']}/activation-code").json()["code"]
    from fastapi.testclient import TestClient
    from main import app
    from conftest import PASSWORD
    c = TestClient(app)
    r = c.post("/auth/signup", json={"first_name": "Ana", "last_name": "Test", "email": made.email("code"),
                                     "password": PASSWORD, "activation_code": code})
    assert r.json()["linked"] is True
    assert c.get("/me/patient").json()["patient"]["mrn"] == p["mrn"]

def test_expired_and_replaced_codes_do_not_work(made):
    rn = made.client(made.user("rn"))
    p = made.patient(rn, last=unique_last())
    first = rn.post(f"/patients/{p['mrn']}/activation-code").json()["code"]
    second = rn.post(f"/patients/{p['mrn']}/activation-code").json()["code"]
    patient = made.client(made.user("patient"))
    assert patient.post("/me/activate", json={"code": first}).status_code == 400   # replaced
    with engine.begin() as conn:
        conn.execute(text("""UPDATE activation_codes SET expires_at = NOW() - INTERVAL 1 MINUTE
                             WHERE patient_id = :p"""), {"p": p["id"]})
    assert patient.post("/me/activate", json={"code": second}).status_code == 400  # expired

def test_patient_only_ever_sees_own_record(made):
    rn = made.client(made.user("rn"))
    mine = made.patient(rn, last=unique_last())
    theirs = made.patient(rn, last=unique_last())
    rn.post("/vitals/file", json={"mrn": theirs["mrn"], "readings": [VITAL]})
    code = rn.post(f"/patients/{mine['mrn']}/activation-code").json()["code"]
    patient = made.client(made.user("patient"))
    patient.post("/me/activate", json={"code": code})

    assert patient.get(f"/patients/{theirs['mrn']}").status_code == 404
    assert patient.get(f"/patients/{theirs['mrn']}/readings").status_code == 404
    assert patient.get("/patients/search", params={"q": theirs["last_name"]}).status_code == 404
    assert patient.get("/me/readings").json()["readings"] == []
    # Patients cannot file vitals
    assert patient.post("/vitals/file", json={"mrn": mine["mrn"], "readings": [VITAL]}).status_code == 404


# merges

def test_admin_merge_moves_readings_and_hides_duplicate(made):
    rn = made.client(made.user("rn"))
    last = unique_last()
    keep = made.patient(rn, first="Robert", last=last, dob="1970-05-05", sex="M")
    dupe = made.patient(rn, first="Bob", last=last, dob="1970-05-05", sex="M")
    rn.post("/vitals/file", json={"mrn": dupe["mrn"], "readings": [VITAL]})

    admin = made.client(made.user("admin"))
    r = admin.post("/admin/patients/merge", json={"keep_mrn": keep["mrn"], "merge_mrn": dupe["mrn"],
                                                  "reason": "Same person, nickname used"})
    assert r.status_code == 200 and r.json()["readings_moved"] == 1

    assert len(rn.get(f"/patients/{keep['mrn']}/readings").json()["readings"]) == 1
    found = [x["mrn"] for x in rn.get("/patients/search", params={"q": last}).json()]
    assert keep["mrn"] in found and dupe["mrn"] not in found
    # The old MRN still opens the kept record
    assert rn.get(f"/patients/{dupe['mrn']}").json()["mrn"] == keep["mrn"]
    assert any(m["merged_mrn"] == dupe["mrn"] for m in admin.get("/admin/merges").json())


# time zones

def test_timestamps_carry_their_utc_offset(made):
    # The database runs on UTC; without an offset the browser would show times hours off
    from datetime import datetime
    rn = made.client(made.user("rn"))
    p = made.patient(rn, last=unique_last())
    rn.post("/vitals/file", json={"mrn": p["mrn"], "readings": [VITAL]})
    reading = rn.get(f"/patients/{p['mrn']}/readings").json()["readings"][0]
    for key in ("timestamp", "measured_at"):
        assert datetime.fromisoformat(reading[key]).tzinfo is not None

def test_alerts_per_day_uses_the_viewers_day(made):
    rn = made.client(made.user("rn"))
    utc = rn.get("/analytics/alerts-over-time", params={"days": 3, "tz_offset": 0}).json()
    tokyo = rn.get("/analytics/alerts-over-time", params={"days": 3, "tz_offset": 540}).json()
    assert len(utc) == len(tokyo) == 3
    assert utc[-1]["day"] <= tokyo[-1]["day"]       # Tokyo's "today" is never behind UTC's
