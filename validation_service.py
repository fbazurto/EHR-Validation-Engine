# validation_service.py
# Core validation logic. Order of work for every reading:
#   1. Convert the submitted value to the standard unit        (UnitConverter, Feature 2)
#   2. Check whether it looks like a repeat of a recent entry   (DuplicateDetector, Feature 4)
#   3. Look up the reference range for field, age, and sex     (RangeService)
#   4. Compare the NORMALIZED value to the range: ok / warning / critical
#   5. Save the event to the validation_events table
#   6. Return the result

# os lets the code read environment variables (the database login from .env)
import os

# load_dotenv reads the .env file and loads its values into the environment
from dotenv import load_dotenv

# create_engine opens the database connection; text lets SQL be written as a string
from sqlalchemy import create_engine, text

# RangeService looks up the reference range in the database
from range_service import RangeService

# UnitConverter converts submitted units (like Celsius) into the standard unit
from unit_converter import UnitConverter

# DuplicateDetector looks for recent matching readings for the same patient
from duplicate_detector import DuplicateDetector

# Load the .env file so os.getenv() can find the database login
load_dotenv()

# Build the database connection from the values in .env (no passwords in the code).
# pool_pre_ping=True tests the connection before each use, so a connection that
# went stale while the app sat idle is replaced instead of causing an error.
engine = create_engine(
    f"mysql+pymysql://{os.getenv('DB_USER')}:{os.getenv('DB_PASSWORD')}@{os.getenv('DB_HOST')}/{os.getenv('DB_NAME')}",
    pool_pre_ping=True
)

# Create one of each helper to reuse for every request
range_service = RangeService()
unit_converter = UnitConverter()
duplicate_detector = DuplicateDetector(engine)


class ValidationService:

    def validate_vital(self, field, value, age, sex, unit=None, patient_id=None):
        """
        Validates one vital sign reading.
        unit and patient_id are optional:
          - no unit       -> the value is assumed to already be in the standard unit
          - no patient_id -> the duplicate check is skipped
        This keeps the old 4-argument calls (and the 8 existing tests) working.
        Returns a dictionary with valid, severity, message, the unit fields,
        and a "duplicate" section.
        """

        # STEP 1: convert the value to the standard unit.
        if unit is None:
            # No unit given: skip conversion and keep the value as it is.
            unit_info = {
                "submitted_value": value,
                "submitted_unit": None,
                "normalized_value": value,
                "normalized_unit": None
            }
        else:
            # Unit given: UnitConverter returns the original and converted values.
            unit_info = unit_converter.convert(field, value, unit)

        # From here on, every check uses the NORMALIZED value, not the submitted one.
        normalized = unit_info["normalized_value"]

        # If a conversion happened, this note is added to the message so the
        # user can see what the system did. Otherwise the note stays empty.
        note = ""
        if unit_info["submitted_unit"] != unit_info["normalized_unit"]:
            note = (
                f" (converted from {unit_info['submitted_value']} "
                f"{unit_info['submitted_unit']} to {normalized} {unit_info['normalized_unit']})"
            )

        # STEP 2: duplicate check.
        # This must run BEFORE the new reading is saved. Otherwise the new reading
        # would find itself in the table and always look like a duplicate.
        # try/except: if the duplicate check fails for any reason, the main
        # validation still runs. An optional part should not break the core feature.
        try:
            duplicate = duplicate_detector.check(patient_id, field, normalized)
        except Exception:
            duplicate = {
                "duplicate_status": "not_checked",
                "matched_event_id": None,
                "reasons": ["the duplicate check was not available"],
                "note": "Nothing was blocked. A person should review before deciding."
            }

        # Bundle the details that every branch below needs, so they are passed
        # around as one "context" dictionary instead of six separate arguments.
        context = {
            "field": field,
            "age": age,
            "sex": sex,
            "patient_id": patient_id,
            "unit_info": unit_info,
            "duplicate": duplicate
        }

        # STEP 3: look up the reference range for this field, age, and sex.
        range_row = range_service.get_range(field, age, sex)

        # No range found: the system cannot judge this value, so return "unknown".
        if not range_row:
            return self._finish(
                context,
                valid=False,
                severity="unknown",
                message=f"No reference range found for {field} at age {age}."
            )

        # Unpack the four numbers from the database row.
        low_value, high_value, critical_low, critical_high = range_row

        # STEP 4: compare the normalized value to the range.
        # Critical checks come first because they are the most urgent.
        # Each branch ends with return, so only one result is ever produced.

        # Far below the safe range
        if normalized < critical_low:
            return self._finish(
                context,
                valid=False,
                severity="critical",
                message=f"{field} value of {normalized} is critically low. Normal range is {low_value}–{high_value}. Please verify the value and unit.{note}"
            )

        # Far above the safe range
        if normalized > critical_high:
            return self._finish(
                context,
                valid=False,
                severity="critical",
                message=f"{field} value of {normalized} is critically high. Normal range is {low_value}–{high_value}. Please verify the value and unit.{note}"
            )

        # Below normal but not critical
        if normalized < low_value:
            return self._finish(
                context,
                valid=False,
                severity="warning",
                message=f"{field} value of {normalized} is below the normal range of {low_value}–{high_value}. Please review.{note}"
            )

        # Above normal but not critical
        if normalized > high_value:
            return self._finish(
                context,
                valid=False,
                severity="warning",
                message=f"{field} value of {normalized} is above the normal range of {low_value}–{high_value}. Please review.{note}"
            )

        # If the code reaches this line, no check above caught a problem: the value is ok.
        return self._finish(
            context,
            valid=True,
            severity="ok",
            message=f"{field} value of {normalized} is within the normal range of {low_value}–{high_value}.{note}"
        )

    def _finish(self, context, valid, severity, message):
        """
        Builds the final result dictionary, saves it to the database, and returns it.
        Every branch in validate_vital calls this, so the result-building and
        logging code lives in one place.
        """
        # Start with the three main result fields.
        result = {
            "valid": valid,
            "severity": severity,
            "message": message
        }

        # Add submitted_value, submitted_unit, normalized_value, normalized_unit.
        result.update(context["unit_info"])

        # Add the duplicate check answer as its own section.
        # It is kept separate from severity on purpose: "is the value plausible?"
        # and "was this entered twice?" are two different questions.
        result["duplicate"] = context["duplicate"]

        # STEP 5: save the event to the validation_events table.
        self._log_event(context, result)

        # STEP 6: hand the result back to the caller.
        return result

    def _log_event(self, context, result):
        """
        Inserts one row into validation_events every time a validation runs.
        The "value" column holds the NORMALIZED value (the one the rules checked).
        submitted_value holds exactly what the user typed in.
        patient_id is the fake ID used for duplicate detection.
        """
        with engine.connect() as conn:
            conn.execute(text("""
                INSERT INTO validation_events
                (field_name, value, submitted_value, submitted_unit, normalized_unit,
                 age, sex, rule_severity, message,
                 patient_id, duplicate_status, matched_event_id)
                VALUES
                (:field, :value, :submitted_value, :submitted_unit, :normalized_unit,
                 :age, :sex, :severity, :message,
                 :patient_id, :duplicate_status, :matched_event_id)
            """), {
                # Each key matches a :placeholder in the SQL above.
                "field": context["field"],
                "value": result["normalized_value"],
                "submitted_value": result["submitted_value"],
                "submitted_unit": result["submitted_unit"],
                "normalized_unit": result["normalized_unit"],
                "age": context["age"],
                "sex": context["sex"],
                "severity": result["severity"],
                "message": result["message"],
                "patient_id": context["patient_id"],
                "duplicate_status": result["duplicate"]["duplicate_status"],
                "matched_event_id": result["duplicate"]["matched_event_id"]
            })
            # commit() saves the insert permanently to the database.
            conn.commit()