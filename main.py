# main.py
# The FastAPI app. It has three jobs:
#   1. Serve the web page people interact with (GET /)
#   2. Validate vital signs (POST /validate/vitals and POST /validate/fhir-observation)
#   3. Provide summary numbers for the dashboard section (GET /analytics/...)
# To run app: venv\Scripts\python.exe -m uvicorn main:app --reload and open http://127.0.0.1:8000
import os

# Optional lets a request field be left out
from typing import Optional

# FastAPI creates the web app; FileResponse sends an HTML file to the browser
from fastapi import FastAPI
from fastapi.responses import FileResponse

# BaseModel defines what JSON shape each request must have
from pydantic import BaseModel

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


# The shape of the JSON that POST /validate/vitals expects
class VitalSignRequest(BaseModel):
    field: str                    # example: "systolic_bp"
    value: float                  # example: 225
    age: int                      # example: 45
    sex: str                      # "M" or "F"
    unit: Optional[str] = None    # example: "C" for a Celsius temperature. Can be left out.


# GET / : the web page. This is what a user sees in the browser.
@app.get("/")
def home():
    return FileResponse(os.path.join(BASE_DIR, "static", "index.html"))


# GET /health : quick check that the server is running (the old hello world endpoint)
@app.get("/health")
def health():
    return {"message": "EHR Validation Engine is running"}


# POST /validate/vitals : validate one vital sign sent as simple JSON
@app.post("/validate/vitals")
def validate_vitals(request: VitalSignRequest):
    # Pass the request values to ValidationService and return what it decides
    return validation_service.validate_vital(
        field=request.field,
        value=request.value,
        age=request.age,
        sex=request.sex,
        unit=request.unit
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

    # Run the parsed values through the same validation logic
    return validation_service.validate_vital(
        field=parsed["field"],
        value=parsed["value"],
        age=parsed["age"],
        sex=parsed["sex"]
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


# GET /analytics/recent-alerts : the 10 most recent validations
# No patient names or IDs are stored in this table, so none can be returned.
@app.get("/analytics/recent-alerts")
def recent_alerts():
    with engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT id, timestamp, field_name, submitted_value, submitted_unit,
                   value, rule_severity, message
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