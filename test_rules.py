# Tests for the parts that do not need the database:
#   time_format      -> "how long ago" wording
#   clinical_rules   -> physically impossible values and next steps
#   DuplicateDetector.classify -> duplicate reason text
# Run with: venv\Scripts\python.exe -m pytest test_rules.py -v

from time_format import format_time_ago
from clinical_rules import check_plausibility, next_steps
from duplicate_detector import DuplicateDetector


# time_format

def test_time_ago_seconds_and_just_now():
    assert format_time_ago(0) == "just now"
    assert format_time_ago(None) == "just now"
    assert format_time_ago(1) == "just now"
    assert format_time_ago(45) == "45 seconds ago"

def test_time_ago_minutes_and_hours():
    assert format_time_ago(60) == "1 minute ago"
    assert format_time_ago(119) == "1 minute ago"
    assert format_time_ago(600) == "10 minutes ago"
    assert format_time_ago(3600) == "1 hour ago"
    assert format_time_ago(5 * 3600 + 59) == "5 hours ago"

def test_time_ago_days_weeks_months_years():
    day = 24 * 3600
    assert format_time_ago(day) == "1 day ago"
    assert format_time_ago(3 * day) == "3 days ago"
    assert format_time_ago(7 * day) == "1 week ago"
    assert format_time_ago(20 * day) == "2 weeks ago"
    assert format_time_ago(45 * day) == "1 month ago"
    assert format_time_ago(800 * day) == "2 years ago"


# plausibility

def test_plausible_values_pass():
# A dangerous but real blood pressure is not implausible: it is a medical critical
    assert check_plausibility("systolic_bp", 225) is None
    assert check_plausibility("heart_rate", 35) is None
    assert check_plausibility("oxygen_saturation", 100) is None

def test_extra_digit_is_implausible():
    result = check_plausibility("systolic_bp", 1200)
    assert result["direction"] == "high"
    assert "extra digit" in result["hint"]

def test_oxygen_over_100_is_implausible():
    result = check_plausibility("oxygen_saturation", 101)
    assert result["direction"] == "high"
    assert "100%" in result["hint"]

def test_celsius_typed_as_fahrenheit_gets_hint():
    result = check_plausibility("temperature_f", 37, None)
    assert result["direction"] == "low"
    assert "Celsius" in result["hint"]

def test_negative_value_is_implausible():
    result = check_plausibility("heart_rate", -70)
    assert "negative" in result["hint"]

def test_unknown_field_has_no_limits():
    assert check_plausibility("glucose", 99999) is None


# next steps

def test_critical_high_bp_sends_to_emergency():
    steps = next_steps("systolic_bp", "critical", "high")
    assert steps["urgency"] == "emergency"
    assert "hypertensive" in steps["title"].lower()
    assert any("emergency department" in s for s in steps["steps"])

def test_implausible_says_check_entry():
    steps = next_steps("systolic_bp", "implausible", "high")
    assert steps["urgency"] == "check_entry"
    assert "entry error" in steps["title"]

def test_warning_is_routine_and_ok_has_none():
    assert next_steps("heart_rate", "warning", "high")["urgency"] == "routine"
    assert next_steps("heart_rate", "ok", None) is None
    assert next_steps("heart_rate", "unknown", None) is None


# duplicate wording

def test_duplicate_reason_uses_minutes():
    detector = DuplicateDetector(engine=None)   # classify() never touches the database
    result = detector.classify([(7, 120.0, 185)], 120.0)
    assert result["duplicate_status"] == "probable_duplicate"
    assert "submitted 3 minutes ago" in result["reasons"]

def test_duplicate_reason_seconds():
    detector = DuplicateDetector(engine=None)
    result = detector.classify([(7, 120.0, 30)], 120.0)
    assert result["duplicate_status"] == "exact_duplicate"
    assert "submitted 30 seconds ago" in result["reasons"]
