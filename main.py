# main.py
# The FastAPI app. It has four jobs:
#   1. Serve the web page people interact with            (GET /)
#   2. Report whether the system is ready                  (GET /health)
#   3. Validate vital signs                                (POST /validate/...)
#   4. Provide lists and summary numbers for the page      (GET /reference/..., GET /analytics/...)

import os

# Optional lets a request field be left out; Literal limits a field to exact choices
from typing import Optional, Literal

# FastAPI creates the web app; FileResponse sends an HTML file to the browser
from fastapi import FastAPI
from fastapi.responses import FileResponse

# BaseModel defines what JSON shape each request must have; Field adds limits
from pydantic import BaseModel, Field

# text lets SQL be written as a string
from sqlalchemy import text

# ValidationService does the checking; engine is the database connection it already built
from validation_service import ValidationService, engine

# parse_observation turns a FHIR Observation into field, value, age, and sex
from fhir_parser import parse_observation

# Create the app
app = FastAPI(title="EHR Validation Engine")

# One ValidationService reused for every request
validation_service = ValidationService()

# Folder that holds this file. Used to find static/index.html no matter where uvicorn starts.
BASE_DIR = os.path.dirname(os.path.abspath(__file__))


# The shape of the JSON that POST /validate/vitals expects.
# FastAPI rejects anything that does not fit (wrong type, age out of range)
# with a 422 error before the validation code ever runs.
class VitalSignRequest(BaseModel):
    field: str                                   # example: "systolic_bp"
    value: float                                 # any number the user types
    age: int = Field(ge=0, le=120)               # ge = greater or equal, le = less or equal
    sex: Literal["M", "F"]                       # only "M" or "F" is accepted
    unit: Optional[str] = None                   # example: "C". Can be left out.
    patient_id: Optional[str] = Field(default=None, max_length=50)  # fake ID, example: "P001"


# GET / : the web page. This is what a user sees in the browser.
@app.get("/")
def home():
    return FileResponse(os.path.join(BASE_DIR, "static", "index.html"))


# GET /health : is the system ready?
# The page calls this when it opens and shows the answer at the top.
@app.get("/health")
def health():
    # Try the simplest possible query. If it works, the database is reachable.
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        database = "connected"
    except Exception:
        database = "not connected"
    return {"api": "running", "database": database}


# GET /reference/fields : the vital signs the system has reference ranges for.
# The page uses this list to fill its dropdown, so the form only ever offers
# vital signs the system can actually check.
@app.get("/reference/fields")
def reference_fields():
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT DISTINCT field_name FROM reference_ranges ORDER BY field_name"
        )).fetchall()
    # Each row is a one-item tuple like ("heart_rate",), so take item 0
    return [row[0] for row in rows]


# POST /validate/vitals : validate one vital sign sent as simple JSON
@app.post("/validate/vitals")
def validate_vitals(request: VitalSignRequest):
    # Pass the request values to ValidationService and return what it decides
    return validation_service.validate_vital(
        field=request.field,
        value=request.value,
        age=request.age,
        sex=request.sex,
        unit=request.unit,
        patient_id=request.patient_id
    )


# POST /validate/fhir-observation : validate a raw FHIR R4 Observation
# Needs the HAPI FHIR server running in Docker (it looks up the patient's age and sex).
@app.post("/validate/fhir-observation")
def validate_fhir_observation(observation: dict):
    # Pull field, value, age, and sex out of the Observation
    parsed = parse_observation(observation)

    # If parsing failed, send the error back instead of crashing
    if "error" in parsed:
        return parsed

    # Use the Observation's patient reference (example: "Patient/1000") as the
    # patient ID, so duplicate detection also works for FHIR input.
    subject = observation.get("subject") or {}
    patient_id = subject.get("reference")

    # Run the parsed values through the same validation logic
    return validation_service.validate_vital(
        field=parsed["field"],
        value=parsed["value"],
        age=parsed["age"],
        sex=parsed["sex"],
        patient_id=patient_id
    )


# GET /analytics/alerts-by-severity : how many validations ended as ok, warning, critical, unknown
@app.get("/analytics/alerts-by-severity")
def alerts_by_severity():
    # Count rows in validation_events grouped by severity
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT rule_severity, COUNT(*) FROM validation_events GROUP BY rule_severity"
        )).fetchall()

    # Start every category at 0 so the page always has all four numbers
    counts = {"ok": 0, "warning": 0, "critical": 0, "unknown": 0}
    for severity, number in rows:
        counts[severity] = number
    return counts


# GET /analytics/duplicates : how many readings were flagged as possible, probable, or exact duplicates
@app.get("/analytics/duplicates")
def duplicates_summary():
    with engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT duplicate_status, COUNT(*)
            FROM validation_events
            WHERE duplicate_status IN ('possible_duplicate', 'probable_duplicate', 'exact_duplicate')
            GROUP BY duplicate_status
        """)).fetchall()

    # Start every level at 0, fill in what the database returned, then add a total
    counts = {"possible_duplicate": 0, "probable_duplicate": 0, "exact_duplicate": 0}
    for status, number in rows:
        counts[status] = number
    counts["total_flagged"] = sum(counts.values())
    return counts


# GET /analytics/recent-alerts : the 10 most recent validations
# patient_id is deliberately NOT selected, so the page never shows who a reading belongs to.
@app.get("/analytics/recent-alerts")
def recent_alerts():
    with engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT id, timestamp, field_name, submitted_value, submitted_unit,
                   value, rule_severity, duplicate_status, message
            FROM validation_events
            ORDER BY timestamp DESC, id DESC
            LIMIT 10
        """)).mappings().all()

    # Turn each database row into a plain dictionary. Timestamps become text for JSON.
    result = []
    for row in rows:
        item = dict(row)
        item["timestamp"] = str(item["timestamp"])
        result.append(item)
    return result