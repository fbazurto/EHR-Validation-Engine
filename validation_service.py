# Import os to access environment variables
import os

# load_dotenv reads the .env file
from dotenv import load_dotenv

# SQLAlchemy tools for connecting and running SQL
from sqlalchemy import create_engine, text

# Import RangeService to look up reference ranges
from range_service import RangeService

# Import UnitConverter to convert submitted values into the standard unit
from unit_converter import UnitConverter

# Load environment variables
load_dotenv()

# Build the database engine
engine = create_engine(f"mysql+pymysql://{os.getenv('DB_USER')}:{os.getenv('DB_PASSWORD')}@{os.getenv('DB_HOST')}/{os.getenv('DB_NAME')}")

# Create one instance of RangeService to reuse across all calls
range_service = RangeService()

# Create one instance of UnitConverter to reuse across all calls
unit_converter = UnitConverter()

class ValidationService:
    def validate_vital(self, field, value, age, sex, unit=None):
        """
        Validates a vital sign value against reference ranges.
        If a unit is given, the value is converted to the standard unit first.
        Returns a dictionary with valid (bool), severity (str), message (str),
        and the submitted and normalized values/units.
        Severity levels: 'ok', 'warning', 'critical', 'unknown'
        """

        # Convert the value into the standard unit before checking any rules.
        # If no unit was given, skip conversion and check the value as-is.
        if unit:
            conversion = unit_converter.convert(field, value, unit)
        else:
            conversion = {
                "submitted_value": value,
                "submitted_unit": None,
                "normalized_value": value,
                "normalized_unit": None
            }

        # From here on, every rule checks the normalized value
        value = conversion["normalized_value"]

        # Look up the reference range for this field, age, and sex
        range_row = range_service.get_range(field, age, sex)

        # If no range found in database, we can't validate — return unknown and log it
        if not range_row:
            return self._finish(field, age, sex, conversion, False, "unknown",
                f"No reference range found for {field} at age {age}.")

        # Unpack the range values from the database row
        low_value, high_value, critical_low, critical_high = range_row

        # Check critical low threshold first — most urgent
        if value < critical_low:
            return self._finish(field, age, sex, conversion, False, "critical",
                f"{field} value of {value} is critically low. Normal range is {low_value}–{high_value}. Please confirm immediately.")

        # Check critical high threshold
        if value > critical_high:
            return self._finish(field, age, sex, conversion, False, "critical",
                f"{field} value of {value} is critically high. Normal range is {low_value}–{high_value}. Please confirm immediately.")

        # Check warning low — outside normal but not critical
        if value < low_value:
            return self._finish(field, age, sex, conversion, False, "warning",
                f"{field} value of {value} is below the normal range of {low_value}–{high_value}. Please review.")

        # Check warning high — outside normal but not critical
        if value > high_value:
            return self._finish(field, age, sex, conversion, False, "warning",
                f"{field} value of {value} is above the normal range of {low_value}–{high_value}. Please review.")

        # Value is within normal range
        return self._finish(field, age, sex, conversion, True, "ok",
            f"{field} value of {value} is within the normal range of {low_value}–{high_value}.")

    def _finish(self, field, age, sex, conversion, valid, severity, message):
        """
        Builds the result dictionary, logs it, and returns it.
        Every branch of validate_vital ends here so the result shape is always the same.
        """
        # If the value was converted, say so in the message
        if conversion["submitted_unit"] != conversion["normalized_unit"]:
            message += (f" (converted from {conversion['submitted_value']} {conversion['submitted_unit']}"
                        f" to {conversion['normalized_value']} {conversion['normalized_unit']})")

        result = {
            "valid": valid,
            "severity": severity,
            "message": message,
            "submitted_value": conversion["submitted_value"],
            "submitted_unit": conversion["submitted_unit"],
            "normalized_value": conversion["normalized_value"],
            "normalized_unit": conversion["normalized_unit"]
        }
        self._log_event(field, age, sex, result)
        return result

    def _log_event(self, field, age, sex, result):
        """
        Inserts a row into validation_events table every time a validation runs.
        This data feeds the Feature 5 dashboard later.
        The value column holds the normalized value (the one the rules checked).
        """
        with engine.connect() as conn:
            conn.execute(text("""
                INSERT INTO validation_events 
                (field_name, value, submitted_value, submitted_unit, normalized_unit,
                 age, sex, rule_severity, message)
                VALUES (:field, :value, :submitted_value, :submitted_unit, :normalized_unit,
                        :age, :sex, :severity, :message)
            """), {
                # Map each column to the corresponding value
                "field": field,
                "value": result["normalized_value"],
                "submitted_value": result["submitted_value"],
                "submitted_unit": result["submitted_unit"],
                "normalized_unit": result["normalized_unit"],
                "age": age,
                "sex": sex,
                "severity": result["severity"],
                "message": result["message"]
            })
            # Commit the insert so it actually saves to the database
            conn.commit()
