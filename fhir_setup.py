# Creates a sample Patient and Observation in the local HAPI FHIR server.
# Run: venv\Scripts\python.exe fhir_setup.py
import requests
import json

# The base URL of the local HAPI FHIR server
FHIR_BASE = "http://localhost:8080/fhir"

# Sample Patient resource (FHIR R4)
patient = {
    "resourceType": "Patient",
    "gender": "female",
    "birthDate": "1979-01-01"  # This makes the patient 45 years old
}

response = requests.post(
    f"{FHIR_BASE}/Patient",
    json=patient,
    headers={"Content-Type": "application/fhir+json"}
)

patient_id = response.json()["id"]

print(f"Status: {response.status_code}")
print(json.dumps(response.json(), indent=2))


# Sample systolic blood pressure Observation
observation = {
    "resourceType": "Observation",
    "status": "final",
    "code": {
        "coding": [{
            "system": "http://loinc.org",
            "code": "8480-6",          # LOINC code for systolic blood pressure
            "display": "Systolic blood pressure"
        }]
    },
    # Link this observation to our fake patient
    "subject": {
        "reference": f"Patient/{patient_id}"
    },
    "valueQuantity": {
        "value": 225,                  # The blood pressure reading
        "unit": "mmHg",
        "system": "http://unitsofmeasure.org",
        "code": "mm[Hg]"
    }
}

obs_response = requests.post(
    f"{FHIR_BASE}/Observation",
    json=observation,
    headers={"Content-Type": "application/fhir+json"}
)

print(f"Observation Status: {obs_response.status_code}")
print(json.dumps(obs_response.json(), indent=2))
