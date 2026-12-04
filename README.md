# FHIR Vital Sign Data-Quality Validation and Feedback Engine

A system that checks a patient's vital sign data for possible errors before it gets saved into an Electronic Health Record (EHR). When a nurse or medical assistant enters a blood pressure reading, this system checks whether the number fits within the normal range for the patient's age and sex. If something looks wrong, it returns a warning or a critical alert with a plain message explaining what the problem might be.

The system works with two input formats: simple JSON for testing and FHIR R4 Observation resources, which is the standard data format used by hospital systems like Epic.

The alert thresholds come from published medical references. Results are split into two kinds of alert: **implausible** means the value is physically impossible (for example a blood pressure of 1200 or oxygen above 100%) and is most likely a typo, while **critical** means the value is possible but may be a medical emergency. Both come with suggested next steps (check the entry, or notify the provider / emergency department).

## What Each Feature Does

| Feature | What it does |
|---------|-------------|
| Feature 1: Input Validation and Rules | Checks two things separately: first, is the submitted data complete and correctly formatted? Second, does the vital sign value fall within a normal range for this patient? Returns ok, warning, or critical. Logs every check into the database. |
| Feature 2: Unit Conversion | Before checking any value, converts it to one standard unit. For example, if someone submits temperature in Celsius, it is converted to Fahrenheit first. This prevents false alerts caused by the wrong unit rather than a wrong value. Saves both the original and converted value so you can tell what kind of error occurred. |
| Feature 3: Additional Checks | Rules that go beyond simple range checks. Values a living patient could not produce (for example oxygen saturation above 100% or a systolic blood pressure of 1200) are flagged as likely entry errors, with a hint about the most likely mistake (an extra digit, a stray minus sign, a Celsius temperature entered as Fahrenheit). On the chart, a diastolic pressure equal to or higher than the systolic is flagged as possibly swapped. |
| Feature 4: Duplicate Detection | Checks whether the same vital sign was already submitted for the same patient in the last 10 minutes. Returns a confidence level: possible duplicate, probable duplicate, or exact duplicate, along with a reason. Never automatically deletes anything. Always asks a human to review. |
| Feature 5: Feedback Dashboard | An admin web page for the person managing the system. Shows alerts per day (last 7, 14, 30, or 90 days), alerts by vital sign split into outside normal, critical, and likely entry error, corrections by reason, and the latest readings with patient identifiers hidden. Latest readings can be filtered by who entered them (including "Me") and by date and time. On the clinician chart, **My recent entries** lists only the readings that clinician filed, with the patient's name and MRN; selecting the patient opens their chart. It can be filtered by date and time. |

## How a Request Gets Processed
Every request goes through these steps in order:
1. Read the input (FHIR Observation or simple JSON)
2. Check that the required fields are present (status, LOINC code, patient ID, value, unit)
3. Check that the unit is one that the system recognizes
4. Convert the value to a standard unit (e.g. Celsius -> Fahrenheit)
5. Check that the value is physically plausible (otherwise it is flagged as a likely entry error)
6. Check the converted value against the rules for this patient's age and sex
7. Check for a duplicate of a recent reading
8. Save the event to the database (original value, converted value, rule version, result)
9. Return the result with an explanation and next steps

## Unit Conversion
This system converts everything to one agreed-upon unit before checking anything. Those agreed-upon units are:

| Vital Sign | Standard Unit Used |
|---------|-------------|
| Temperature | Fahrenheit (°F); Celsius is converted |
| Weight | Kilograms (kg); pounds are converted (weight ranges are planned) |
| Blood Pressure | mmHg |
| Oxygen Saturation | Percent (%) |
| Heart Rate | Beats per minute |
| Respiratory Rate | Breaths per minute |

Both the original submitted value and the converted value are saved in the database. This way you can tell the difference between someone who entered the wrong number and someone who entered the right number in the wrong unit.

## Duplicate Detection
Before a reading is saved, it is compared with readings for the **same patient** and the **same vital sign** filed in the **last 10 minutes**. Older readings are ignored, because rechecking a vital sign later is normal care.

| What it finds | Result |
|---|---|
| Same value within the last 60 seconds (a double click or double submit) | Exact duplicate |
| Same value within the last 10 minutes | Probable duplicate |
| Value within 2% within the last 10 minutes | Possible duplicate |
| Nothing close | Not a duplicate |

## Why Rules Have Version Numbers
The alert thresholds in this system can change. For example, the threshold for a critical systolic blood pressure might start at 180 mmHg and later get adjusted to 160 mmHg.

If the database doesn't track which version of the rule was used for each alert, you can't tell which alerts fired at 180 and which fired at 160. That makes it impossible to know whether the change helped or not.

Every rule in this project has a version number and an effective date saved in the database. Every logged alert records which rule version triggered it. This lets an administrator compare alert rates before and after a threshold change and make data-driven decisions.

Each rule stores:

1. A short rule ID (e.g. sbp-adult-critical-high)
2. Which vital sign it applies to
3. The age range it covers
4. The warning and critical thresholds
5. Where the threshold number came from
6. The version number and date it became active

## Accounts and Roles

Everyone logs in, and every filed vital sign records who filed it. Go to http://127.0.0.1:8000/login.

| Role | How the account is made | Can do |
|------|------------------------|---------|
| Physician (also NP / PA) | Requests access on the login page, or an admin creates it | Search any patient (name, MRN, or birth date), create patients, enter vitals, see trends, correct their own readings within 12 hours |
| RN | Same | Same |
| LVN | Same | Same |
| CNA | Same | Same (corrections need no co-sign) |
| Patient | Signs up on the login page | See only their own record, readings, and trend charts |
| Administrator | The first one with `create_admin.py`; later ones by an admin | Everything above, plus approve or deny access requests, create, deactivate, re-role, and reset accounts, link patient accounts, merge duplicate patients, see each person's entry log, alert analytics, and correct any reading at any time |

**Passwords** are at least 5 characters and stored only as bcrypt hashes. bcrypt scrambles a password one way, with a random salt, and is deliberately slow, so a stolen database does not reveal passwords. Five wrong passwords lock an account for 15 minutes. A session ends after 30 minutes without activity.

**Alerts by role.** How severe a reading is never depends on who enters it. The *next steps* do: an RN is told to notify the provider, an LVN to notify the RN and provider, a CNA to tell the RN right away, and a physician to evaluate and decide on orders.

**Patients and MRNs.** Clinicians create patients from the chart. The system assigns a random 8-digit MRN. Before creating, it lists existing patients with the same birth date or a similar-sounding first and last name and asks the clinician to confirm the person is new. Similar-sounding names are found with MySQL's SOUNDEX, which turns a name into a code based on how it sounds, so "Jon Smyth" matches "John Smith". A matching name, birth date, and sex gets a stronger warning. Duplicates that slip through are merged by an admin; merges are recorded and nothing is deleted.

**Editing patient details.** A name, date of birth, or sex entered wrong is fixed with **Edit details** on the patient banner, by any clinician or admin. A reason is required, and every change is recorded with the old and new values, who made it, and when; the history is shown in the same box. The MRN never changes. If the new details look like another existing patient, the clinician must confirm before saving (or ask an admin to merge the records instead). A new date of birth or sex changes the normal ranges for new readings; readings already filed keep the result they were checked with.

**Linking a patient account.** From a patient's chart, a clinician makes a one-time **activation code** (expires in 30 days) and gives it to the patient, who enters it at sign-up or later in the portal. A name and birth date alone are never enough to open a record, because anyone can know them.

**Check first, then file.** *Check vitals* shows every alert without saving anything, so a typo is fixed by editing the form. *File vitals* runs the same checks again on the server and saves. Editing any value after a check requires checking again.

**Corrections.** A filed reading is never overwritten. A correction is a new reading that points to the original, with a required reason (wrong value, wrong unit, wrong vital sign, wrong patient), a note, the signer (who re-enters their password as the signature), and the server's date and time. The original is kept and shown crossed out. Clinicians can correct only readings they filed, within 12 hours of first filing; after that, only an admin can. Corrected readings drop out of the alert counts.

## Tech Stack

- **Backend:** Python, FastAPI, Uvicorn
- **Database:** MySQL hosted on cikeys.com, accessed through SQLAlchemy and PyMySQL
- **FHIR Server:** HAPI FHIR R4 running in Docker (the testing sandbox)
- **Security:** bcrypt password hashes, session cookies, role checks on the server
- **Web pages:** HTML, CSS, and JavaScript served by FastAPI (login, clinician chart, patient portal, admin dashboard)
- **Charts:** SVG charts drawn in JavaScript with no chart library; each has a "Show as table" view
- **Testing:** pytest

## API Endpoints
Every endpoint except the login page, sign-up, login, and /health requires logging in. Roles are checked on the server.

| Method | Endpoint | Who | What it does |
|--------|----------|-----|--------------|
| GET | /login, /, /portal, /admin | | Login page, clinician chart, patient portal, admin page |
| GET | /health | anyone | Is the API and database up |
| POST | /auth/signup, /auth/request-access, /auth/login, /auth/logout, /auth/change-password | | Accounts |
| GET | /patients/search?q= | staff | Search by name, MRN, or birth date |
| POST | /patients | staff | Create a patient (409 with possible matches unless confirm_new) |
| GET | /patients/{mrn}, /patients/{mrn}/readings | staff | Record and reading history |
| POST | /patients/{mrn}/details | staff | Edit name, date of birth, or sex, with a reason (409 with possible matches unless confirm) |
| GET | /patients/{mrn}/edits | staff | Every change to the patient's details |
| POST | /patients/{mrn}/activation-code | staff | One-time portal code |
| POST | /vitals/check | staff | Validate readings without saving |
| POST | /vitals/file | staff | Validate and save readings |
| POST | /vitals/{id}/correct | staff | Signed correction |
| GET | /me/patient, /me/readings; POST /me/activate | patient | The patient's own record only |
| GET/POST | /admin/... | admin | Accounts, approvals, linking, merges, entry logs |
| GET | /analytics/... | staff | Alert counts, by vital sign, per day, corrections, latest readings |
| GET | /vitals/my-entries?since=&until= | staff | The caller's own filed readings with the patient's name and MRN: the newest 10, or up to 50 in a date-time range |
| GET | /analytics/recent-alerts?entered_by=&since=&until= | admin | Latest readings across all patients, patient hidden: the newest 10, or up to 50 filtered by who entered them (`me` or a user id) and a date-time range |
| GET | /analytics/entered-by | admin | Everyone who has filed a reading (for the Entered by filter) |
| POST | /validate/vitals, /validate/fhir-observation | staff | Older single-reading APIs (save immediately) |

Example — Normal Value

```
POST /validate/vitals
{
  "field": "systolic_bp",
  "value": 115,
  "age": 45,
  "sex": "F"
}
```

```
{
  "valid": true,
  "severity": "ok",
  "message": "systolic_bp value of 115.0 is within the normal range of 90.0–120.0."
}
```

Example — Problem Detected

```
POST /validate/vitals
{
  "field": "systolic_bp",
  "value": 225,
  "age": 45,
  "sex": "F"
}
```

```
{
  "valid": false,
  "severity": "critical",
  "message": "systolic_bp value of 225.0 is critically high. Normal range is 90.0–120.0. Please verify the value and unit before submitting."
}
```

## Project Status

| Month | Goal | Status |
|-------|------|--------|
| April 2026 | Research, environment setup, system design | Complete |
| May - July 2026 | Feature 1 — vital sign rule validation + FHIR integration, unit tests, integration test | Complete |
| September 2026 | Features 2 and 3 — unit conversion and extra data quality rules | Complete |
| October 2026 | Feature 4 — duplicate detection and full integration testing | Complete |
| November 2026 | Feature 5 — feedback dashboard, accounts and roles, final report, demo prep | In progress |
| December 2026 | Submission | Planned |

## Setup

### Requirements
- Python 3.11+
- Docker Desktop
- MySQL database

### Step 1 — Create your Environment Variables File
Create a `.env` file in the project root with the following:

```
DB_USER=your_database_user
DB_PASSWORD=your_database_password
DB_HOST=your_database_host
DB_NAME=ehr_validation
```

### Step 2 — Install Python Packages

```
python -m venv venv
venv\Scripts\activate
venv\Scripts\python.exe -m pip install fastapi uvicorn sqlalchemy pymysql python-dotenv pytest httpx pandas requests bcrypt
```

### Step 3 — Create the Database Tables and Load Data

```
venv\Scripts\python.exe create_tables.py
venv\Scripts\python.exe add_unit_columns.py
venv\Scripts\python.exe add_duplicate_columns.py
venv\Scripts\python.exe seed_data.py
venv\Scripts\python.exe add_auth_tables.py     (accounts, patients, corrections; safe to run again)
venv\Scripts\python.exe create_admin.py        (the first administrator account)
```

When the app runs behind HTTPS, add `COOKIE_SECURE=true` to `.env` so the login cookie is only sent over HTTPS.

### Step 4 — Start the FHIR Server

```
docker run -p 8080:8080 hapiproject/hapi:latest
```

This starts HAPI FHIR on your computer at http://localhost:8080. It's the FHIR server used for testing. Run `fhir_setup.py` to create sample patient records inside it.

### Step 5 — Start the API

```
venv\Scripts\python.exe -m uvicorn main:app --reload
```

Go to http://127.0.0.1:8000/login to use the app, or http://127.0.0.1:8000/docs to test all endpoints interactively.

### Step 6 — Run Tests

Unit tests (the database from `.env` must be reachable; test accounts are removed afterwards):

```
venv\Scripts\python.exe -m pytest test_rules.py test_validation.py test_auth.py test_patients.py test_corrections.py test_recent_readings.py test_patient_edits.py -v
```

Full end-to-end test (HAPI FHIR and uvicorn must both be running):

```
venv\Scripts\python.exe -m pytest test_integration.py -v
```

## Where the Reference Ranges Come From

The normal and critical thresholds in this project come from:

- Medscape Clinical Reference — Normal Vital Signs
- University of Iowa Health Care — Pediatric Vital Signs Normal Ranges (Flynn et al. 2017)

Blood pressure ranges are split by sex for patients aged 1 through 17 using the Iowa pediatric reference. All other vital signs use age-grouped ranges that apply to both sexes.
