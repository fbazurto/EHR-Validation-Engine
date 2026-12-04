# Validates one vital sign reading: unit conversion, duplicate check, plausibility,
# reference range comparison, and event logging.
#
# The vitals page calls validate_vital(..., log=False) to preview alerts before
# anything is saved, then log=True to file.

import os

from dotenv import load_dotenv

from sqlalchemy import create_engine, text

from range_service import RangeService

from unit_converter import UnitConverter

from duplicate_detector import DuplicateDetector

import clinical_rules

load_dotenv()

# pool_pre_ping replaces connections that went stale while the app was idle.
engine = create_engine(
    f"mysql+pymysql://{os.getenv('DB_USER')}:{os.getenv('DB_PASSWORD')}@{os.getenv('DB_HOST')}/{os.getenv('DB_NAME')}",
    pool_pre_ping=True
)

range_service = RangeService()
unit_converter = UnitConverter()
duplicate_detector = DuplicateDetector(engine)


class ValidationService:

    def validate_vital(self, field, value, age, sex, unit=None, patient_id=None,
                       log=True, role=None, entered_by=None, correction=None):
        """
        Validates one vital sign reading.
        unit and patient_id are optional:
          - no unit       -> the value is assumed to already be in the standard unit
          - no patient_id -> the duplicate check is skipped
        This keeps the old 4-argument calls (and the 8 existing tests) working.
        log=False       -> check only: nothing is saved ("check first, then file")
        role            -> the logged-in user's role, so next steps fit what they can do
        entered_by      -> the logged-in user's id, saved with the reading
        correction      -> for a signed correction: {"corrects_event_id", "reason", "note", "signed_by", "measured_at"}.
                           The original reading is marked "corrected" and the new one is
                           saved, in one transaction.
        Returns a dictionary with valid, severity, message, the unit fields,
        and a "duplicate" section.
        """

        # Convert to the standard unit.
        if unit is None:
            unit_info = {
                "submitted_value": value,
                "submitted_unit": None,
                "normalized_value": value,
                "normalized_unit": None
            }
        else:
            unit_info = unit_converter.convert(field, value, unit)

        # All checks below use the normalized value.
        normalized = unit_info["normalized_value"]

        note = ""
        if unit_info["submitted_unit"] != unit_info["normalized_unit"]:
            note = (
                f" (converted from {unit_info['submitted_value']} "
                f"{unit_info['submitted_unit']} to {normalized} {unit_info['normalized_unit']})"
            )

        # Duplicate check. Runs before saving so the new reading cannot match itself.
        # A failure here should not block validation.
        try:
            # A correction should not be flagged as a repeat of the reading it replaces
            exclude_id = correction["corrects_event_id"] if correction else None
            duplicate = duplicate_detector.check(patient_id, field, normalized, exclude_id=exclude_id)
        except Exception:
            duplicate = {
                "duplicate_status": "not_checked",
                "matched_event_id": None,
                "reasons": ["the duplicate check was not available"],
                "note": "Nothing was blocked. A person should review before deciding."
            }

        context = {
            "field": field,
            "age": age,
            "sex": sex,
            "patient_id": patient_id,
            "unit_info": unit_info,
            "duplicate": duplicate,
            "log": log,
            "role": role,
            "entered_by": entered_by,
            "correction": correction
        }

        # Impossible values are likely entry errors, reported as implausible
        # rather than critical.
        impossible = clinical_rules.check_plausibility(field, normalized, unit_info["submitted_unit"])
        if impossible:
            low_limit, high_limit, unit_label = impossible["limits"]
            word = "below" if impossible["direction"] == "low" else "above"
            hint = f" {impossible['hint']}" if impossible["hint"] else ""
            return self._finish(
                context,
                valid=False,
                severity="implausible",
                direction=impossible["direction"],
                message=(
                    f"{field} value of {normalized} is {word} what is physically possible "
                    f"({low_limit}–{high_limit} {unit_label}). This is most likely an entry error."
                    f"{hint}{note}"
                )
            )

        # Reference range for this field, age, and sex.
        range_row = range_service.get_range(field, age, sex)

        # No matching range.
        if not range_row:
            return self._finish(
                context,
                valid=False,
                severity="unknown",
                message=f"No reference range found for {field} at age {age}."
            )

        low_value, high_value, critical_low, critical_high = range_row

        # Compare against the range, most severe first.

        # Far below the safe range
        if normalized < critical_low:
            return self._finish(
                context,
                valid=False,
                severity="critical",
                direction="low",
                message=f"{field} value of {normalized} is critically low. Normal range is {low_value}–{high_value}. This is a possible reading and may be a medical emergency.{note}"
            )

        # Far above the safe range
        if normalized > critical_high:
            return self._finish(
                context,
                valid=False,
                severity="critical",
                direction="high",
                message=f"{field} value of {normalized} is critically high. Normal range is {low_value}–{high_value}. This is a possible reading and may be a medical emergency.{note}"
            )

        # Below normal but not critical
        if normalized < low_value:
            return self._finish(
                context,
                valid=False,
                severity="warning",
                direction="low",
                message=f"{field} value of {normalized} is below the normal range of {low_value}–{high_value}. Please review.{note}"
            )

        # Above normal but not critical
        if normalized > high_value:
            return self._finish(
                context,
                valid=False,
                severity="warning",
                direction="high",
                message=f"{field} value of {normalized} is above the normal range of {low_value}–{high_value}. Please review.{note}"
            )

        return self._finish(
            context,
            valid=True,
            severity="ok",
            message=f"{field} value of {normalized} is within the normal range of {low_value}–{high_value}.{note}"
        )

    def _finish(self, context, valid, severity, message, direction=None):
        """
        Builds the final result dictionary, saves it to the database, and returns it.
        Every branch in validate_vital calls this, so the result-building and
        logging code lives in one place.
        """
        # direction is "low", "high", or None (for ok / unknown).
        result = {
            "valid": valid,
            "severity": severity,
            "direction": direction,
            "message": message
        }

        result.update(context["unit_info"])

        # Kept separate from severity: plausibility and duplication are independent.
        result["duplicate"] = context["duplicate"]

        # Next steps depend on the user's role.
        result["next_steps"] = clinical_rules.next_steps(context["field"], severity, direction, context["role"])

        # Log the event unless this is a check-only run.
        # event_id is None for a check, so the page can tell checked from filed.
        result["filed"] = bool(context["log"])
        result["event_id"] = self._log_event(context, result) if context["log"] else None

        return result

    def _log_event(self, context, result):
        """
        Inserts one row into validation_events and returns its id.
        The "value" column holds the NORMALIZED value (the one the rules checked).
        submitted_value holds exactly what the user typed in.
        patient_id is the patient's MRN, used for history and duplicate detection.
        For a correction, the original row is marked "corrected" in the same
        transaction, so there is never a moment with two current values or none.
        """
        correction = context["correction"] or {}
        with engine.begin() as conn:
            if correction:
                updated = conn.execute(text("""
                    UPDATE validation_events SET status = 'corrected'
                    WHERE id = :id AND status = 'filed'
                """), {"id": correction["corrects_event_id"]}).rowcount
                if updated != 1:
                    # Someone else corrected it a moment ago. Stop without saving anything.
                    raise ValueError("This reading was already corrected.")

            inserted = conn.execute(text("""
                INSERT INTO validation_events
                (field_name, value, submitted_value, submitted_unit, normalized_unit,
                 age, sex, rule_severity, message,
                 patient_id, duplicate_status, matched_event_id,
                 entered_by_user_id, status, corrects_event_id, correction_reason,
                 correction_note, signed_by_user_id, signed_at, measured_at)
                VALUES
                (:field, :value, :submitted_value, :submitted_unit, :normalized_unit,
                 :age, :sex, :severity, :message,
                 :patient_id, :duplicate_status, :matched_event_id,
                 :entered_by, 'filed', :corrects, :reason,
                 :note, :signed_by, IF(:signed_by IS NULL, NULL, NOW()), :measured_at)
            """), {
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
                "matched_event_id": result["duplicate"]["matched_event_id"],
                "entered_by": context["entered_by"],
                "corrects": correction.get("corrects_event_id"),
                "reason": correction.get("reason"),
                "note": correction.get("note"),
                # The signature time comes from the database clock, not the browser
                "signed_by": correction.get("signed_by"),
                # A correction keeps the time of the original measurement
                "measured_at": correction.get("measured_at"),
            })
            return inserted.lastrowid
