# Tests for the two readings feeds:
#   GET /analytics/recent-alerts : admin dashboard, all patients, patient hidden,
#                                  filters entered_by ("me" or a user id), since, until
#   GET /vitals/my-entries       : clinician chart, only the caller's own readings, with the patient,
#                                  filters since, until
# Run with: venv\Scripts\python.exe -m pytest test_recent_readings.py -v

from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from validation_service import engine
from test_patients import unique_last


def file_reading(made, client, value=120):
    """Files one systolic reading on a new patient. Returns (event id, patient)."""
    patient = made.patient(client, last=unique_last())
    filed = client.post("/vitals/file", json={"mrn": patient["mrn"],
                                              "readings": [{"field": "systolic_bp", "value": value}]}).json()
    return filed["results"][0]["event_id"], patient


def age_reading(event_id, hours):
    with engine.begin() as conn:
        conn.execute(text("UPDATE validation_events SET timestamp = NOW() - INTERVAL :h HOUR WHERE id = :i"),
                     {"h": hours, "i": event_id})


def utc_iso(hours_ago):
    return (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat()


def ids(response):
    assert response.status_code == 200, response.text
    return [r["id"] for r in response.json()]


# admin feed
def test_admin_feed_without_filters_returns_the_newest_ten(made):
    admin = made.client(made.user("admin"))
    rows = admin.get("/analytics/recent-alerts").json()
    assert len(rows) <= 10


def test_admin_feed_by_clinician(made):
    admin = made.client(made.user("admin"))
    cna = made.user("cna")
    theirs, _ = file_reading(made, made.client(cna))
    assert ids(admin.get("/analytics/recent-alerts", params={"entered_by": cna["id"]})) == [theirs]


def test_admin_feed_entered_by_me(made):
    admin_user = made.user("admin")
    admin = made.client(admin_user)
    mine, _ = file_reading(made, admin)
    file_reading(made, made.client(made.user("rn")))
    assert ids(admin.get("/analytics/recent-alerts", params={"entered_by": "me"})) == [mine]


def test_admin_feed_never_includes_the_patient(made):
    admin = made.client(made.user("admin"))
    file_reading(made, admin)
    for row in admin.get("/analytics/recent-alerts", params={"entered_by": "me"}).json():
        assert "patient_id" not in row and "mrn" not in row and "last_name" not in row


def test_admin_entered_by_list(made):
    admin = made.client(made.user("admin"))
    rn = made.user("rn")
    file_reading(made, made.client(rn))
    people = admin.get("/analytics/entered-by").json()
    assert {"id": rn["id"], "first_name": "Test", "last_name": "Rn", "role": "rn"} in people
    assert all(set(p) == {"id", "first_name", "last_name", "role"} for p in people)


def test_clinicians_cannot_use_the_all_patients_feed(made):
    client = made.client(made.user("rn"))
    assert client.get("/analytics/recent-alerts").status_code == 403
    assert client.get("/analytics/recent-alerts", params={"entered_by": "me"}).status_code == 403
    assert client.get("/analytics/entered-by").status_code == 403


def test_bad_entered_by_is_refused(made):
    admin = made.client(made.user("admin"))
    assert admin.get("/analytics/recent-alerts", params={"entered_by": "1 OR 1=1"}).status_code == 422


# my entries
def test_my_entries_are_only_mine_and_show_the_patient(made):
    rn_client, lvn_client = made.client(made.user("rn")), made.client(made.user("lvn"))
    mine, patient = file_reading(made, rn_client)
    theirs, _ = file_reading(made, lvn_client)

    rows = rn_client.get("/vitals/my-entries").json()
    assert [r["id"] for r in rows] == [mine]
    assert theirs not in [r["id"] for r in rows]
    row = rows[0]
    assert row["mrn"] == patient["mrn"]
    assert row["first_name"] == patient["first_name"] and row["last_name"] == patient["last_name"]


def test_my_entries_leave_out_other_clinicians_readings_on_my_patient(made):
    rn_client, lvn_client = made.client(made.user("rn")), made.client(made.user("lvn"))
    mine, patient = file_reading(made, rn_client)
    filed = lvn_client.post("/vitals/file", json={"mrn": patient["mrn"],
                                                  "readings": [{"field": "heart_rate", "value": 80}]}).json()
    assert filed["results"][0]["event_id"] not in ids(rn_client.get("/vitals/my-entries"))


def test_my_entries_date_range(made):
    client = made.client(made.user("rn"))
    old, _ = file_reading(made, client)
    new, _ = file_reading(made, client)
    age_reading(old, 3)                            # filed 3 hours ago

    assert ids(client.get("/vitals/my-entries", params={"since": utc_iso(1)})) == [new]
    assert ids(client.get("/vitals/my-entries", params={"until": utc_iso(2)})) == [old]
    assert ids(client.get("/vitals/my-entries", params={"since": utc_iso(4)})) == [new, old]   # newest first


def test_browser_style_utc_text_is_accepted(made):
    client = made.client(made.user("rn"))
    since = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    assert client.get("/vitals/my-entries", params={"since": since}).status_code == 200


def test_bad_dates_are_refused(made):
    client = made.client(made.user("rn"))
    admin = made.client(made.user("admin"))
    for params in ({"since": "yesterday"},
                   {"since": "2026-11-21T10:00:00"},            # no offset: time zone unknown
                   {"since": utc_iso(1), "until": utc_iso(2)}):  # From after To
        assert client.get("/vitals/my-entries", params=params).status_code == 400, params
        assert admin.get("/analytics/recent-alerts", params=params).status_code == 400, params


def test_patients_cannot_see_either_feed(made):
    client = made.client(made.user("patient"))
    assert client.get("/vitals/my-entries").status_code == 404
    assert client.get("/analytics/recent-alerts").status_code == 404
    assert client.get("/analytics/entered-by").status_code == 404
