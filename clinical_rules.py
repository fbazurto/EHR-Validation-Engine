# Two jobs that sit on top of the reference ranges:
#
#   1. Plausibility limits: values a living patient's measurement could not
#      realistically produce (for example a systolic blood pressure of 1200, or
#      oxygen saturation of 105%). A value outside these limits is almost always
#      a typing or unit mistake, so it is reported as "implausible" (check the
#      entry) instead of "critical" (check the patient).
#
#   2. Next steps: what the person entering the reading should do about each
#      kind of alert. Critical readings get escalation steps (notify the
#      provider, rapid response, emergency department). Implausible readings get
#      entry-checking steps.

# Plausibility limits, in the standard unit for each field (after unit conversion).
# (lowest plausible, highest plausible, unit label)
# Values strictly below the low limit or strictly above the high limit are flagged.
PLAUSIBLE_LIMITS = {
    "systolic_bp":       (30, 300, "mmHg"),
    "diastolic_bp":      (10, 200, "mmHg"),
    "heart_rate":        (20, 300, "beats/min"),
    "respiratory_rate":  (2, 100, "breaths/min"),
    "oxygen_saturation": (50, 100, "%"),
    "temperature_f":     (77, 113, "°F"),   # 25 °C to 45 °C
}

# Short, readable names used in alert titles
FIELD_NAMES = {
    "systolic_bp": "Systolic blood pressure",
    "diastolic_bp": "Diastolic blood pressure",
    "heart_rate": "Heart rate",
    "respiratory_rate": "Respiratory rate",
    "oxygen_saturation": "Oxygen saturation",
    "temperature_f": "Temperature",
}


def check_plausibility(field, value, submitted_unit=None):
    """
    Returns None when the value is physically plausible (or the field has no limits).
    Otherwise returns a dictionary with:
      direction : "low" or "high"
      limits    : (low, high, unit label)
      hint      : an extra sentence about the most likely mistake, or ""
    """
    limits = PLAUSIBLE_LIMITS.get(field)
    if limits is None:
        return None

    low, high, unit_label = limits
    if low <= value <= high:
        return None

    direction = "low" if value < low else "high"
    hint = _likely_mistake(field, value, direction, submitted_unit)
    return {"direction": direction, "limits": limits, "hint": hint}


def _likely_mistake(field, value, direction, submitted_unit):
    """Guesses the most common cause of an impossible value, to make the fix obvious."""
    if value < 0:
        return "Vital signs cannot be negative. Check for a stray minus sign."

    # A temperature between 30 and 45 checked as Fahrenheit is almost certainly Celsius.
    if field == "temperature_f" and 30 <= value <= 45 and (submitted_unit or "F").upper() != "C":
        return "This looks like a Celsius temperature. Choose Celsius as the unit and check it again."

    if field == "oxygen_saturation" and value > 100:
        return "Oxygen saturation cannot be above 100%."

    # Ten times too big usually means an extra digit (1200 instead of 120).
    if direction == "high":
        return "The number may have an extra digit or a misplaced decimal point."

    # Ten times too small usually means a missing digit (12 instead of 120).
    return "The number may be missing a digit or have a misplaced decimal point."



# Next steps


# What to do when a value is outside the critical range (plausible, but dangerous).
# Keyed by (field, direction). Each entry has a title and an ordered list of steps.
# "urgency" tells the page how to style it: "emergency" is the strongest.
CRITICAL_STEPS = {
    ("systolic_bp", "high"): {
        "title": "Possible hypertensive crisis",
        "steps": [
            "Recheck the blood pressure after the patient rests quietly for 5 minutes, using the correct cuff size.",
            "Ask about chest pain, shortness of breath, severe headache, vision changes, weakness, numbness, or confusion.",
            "Notify the provider now.",
            "If any of those symptoms are present, treat it as an emergency: call a rapid response (inpatient) or send the patient to the emergency department / call 911 (clinic).",
        ],
    },
    ("diastolic_bp", "high"): {
        "title": "Possible hypertensive crisis",
        "steps": [
            "Recheck the blood pressure after the patient rests quietly for 5 minutes, using the correct cuff size.",
            "Ask about chest pain, shortness of breath, severe headache, vision changes, weakness, numbness, or confusion.",
            "Notify the provider now.",
            "If any of those symptoms are present, treat it as an emergency: call a rapid response (inpatient) or send the patient to the emergency department / call 911 (clinic).",
        ],
    },
    ("systolic_bp", "low"): {
        "title": "Severe low blood pressure (possible shock)",
        "steps": [
            "Go to the patient now: check responsiveness, dizziness, skin color, and whether skin is cold or clammy.",
            "Recheck the blood pressure manually.",
            "Notify the provider immediately.",
            "If the patient is confused, fainting, unresponsive, or pale and clammy, call a rapid response (inpatient) or 911 (clinic).",
        ],
    },
    ("diastolic_bp", "low"): {
        "title": "Severe low blood pressure",
        "steps": [
            "Go to the patient now: check responsiveness, dizziness, and skin color.",
            "Recheck the blood pressure manually.",
            "Notify the provider immediately.",
            "If the patient is confused, fainting, or unresponsive, call a rapid response (inpatient) or 911 (clinic).",
        ],
    },
    ("heart_rate", "high"): {
        "title": "Very fast heart rate",
        "steps": [
            "Check a manual pulse for a full 60 seconds and note whether it is regular.",
            "Ask about chest pain, palpitations, shortness of breath, or lightheadedness.",
            "Notify the provider now; obtain a 12-lead ECG if your setting has one and it is ordered.",
            "If the patient has chest pain, fainted, is short of breath, or is confused, call a rapid response (inpatient) or send to the emergency department / call 911 (clinic).",
        ],
    },
    ("heart_rate", "low"): {
        "title": "Very slow heart rate",
        "steps": [
            "Check a manual pulse for a full 60 seconds.",
            "Ask about dizziness, fainting, chest pain, or confusion, and check blood pressure.",
            "Notify the provider now.",
            "If the patient is dizzy, fainting, confused, or has low blood pressure, call a rapid response (inpatient) or 911 (clinic).",
        ],
    },
    ("respiratory_rate", "high"): {
        "title": "Possible respiratory distress",
        "steps": [
            "Count breaths for a full 60 seconds and check oxygen saturation.",
            "Sit the patient upright and look for labored breathing, blue lips, or inability to speak in full sentences.",
            "Notify the provider now.",
            "If the patient is struggling to breathe, has blue lips, or is confused, call a rapid response (inpatient) or 911 (clinic).",
        ],
    },
    ("respiratory_rate", "low"): {
        "title": "Dangerously slow breathing",
        "steps": [
            "Go to the patient now: check responsiveness and oxygen saturation.",
            "Review recent opioid or sedative medications.",
            "Notify the provider immediately.",
            "If the patient is hard to wake or oxygen is low, call a rapid response (inpatient) or 911 (clinic).",
        ],
    },
    ("oxygen_saturation", "low"): {
        "title": "Low oxygen level",
        "steps": [
            "Check the sensor: correct finger placement, warm hands, no nail polish, and a steady waveform.",
            "If the reading is confirmed, give oxygen per your facility's protocol and sit the patient upright.",
            "Notify the provider now.",
            "If the patient is short of breath, has blue lips, or is confused, call a rapid response (inpatient) or send to the emergency department / call 911 (clinic).",
        ],
    },
    ("temperature_f", "high"): {
        "title": "Very high fever",
        "steps": [
            "Recheck the temperature with a second method if possible.",
            "Check for signs of sepsis: fast heart rate, fast breathing, low blood pressure, or confusion.",
            "Notify the provider now.",
            "If the patient is confused, has a stiff neck, a new rash, or low blood pressure, send to the emergency department / call 911 (clinic) or call a rapid response (inpatient).",
        ],
    },
    ("temperature_f", "low"): {
        "title": "Low body temperature (possible hypothermia)",
        "steps": [
            "Recheck the temperature with a core method if possible (oral or rectal).",
            "Begin warming: remove wet clothing and add blankets.",
            "Notify the provider now.",
            "If the patient is confused, very drowsy, or shivering has stopped, call a rapid response (inpatient) or 911 (clinic).",
        ],
    },
}

# Used when a critical field/direction has no specific entry above
GENERIC_CRITICAL = {
    "title": "Critical reading",
    "steps": [
        "Recheck the reading to confirm it.",
        "Assess the patient now.",
        "Notify the provider immediately.",
        "If the patient appears unstable, call a rapid response (inpatient) or 911 (clinic).",
    ],
}

# Warnings: outside normal, but not dangerous on their own.
WARNING_STEPS = {
    "steps": [
        "Recheck the reading to confirm it.",
        "Compare with the patient's previous readings.",
        "Document it and let the provider know during routine follow-up, or sooner if the patient has symptoms.",
    ],
}

# Implausible values: the patient is probably fine; the entry is probably wrong.
IMPLAUSIBLE_STEPS = {
    "steps": [
        "Do not act on this number yet. It is outside what a real measurement can be.",
        "Check what was typed against the device or paper record (extra or missing digit, decimal point, minus sign).",
        "Confirm the unit (for example Celsius versus Fahrenheit).",
        "If unsure, re-measure the patient and enter the new reading.",
    ],
}


# Next steps by role
# The steps above are written for a registered nurse. How severe a reading is does
# not change with who enters it (70/40 is critical for everyone); what changes is
# what that person should do next:
#   physician (also NP / PA) -> is the provider, so "notify the provider" becomes "decide"
#   lvn                      -> reports to the RN and the provider
#   cna                      -> tells the RN right away; does not give oxygen or review meds
#   rn, admin, or no role    -> the steps exactly as written above

# A step that starts with "Notify the provider" is replaced by this, per role
NOTIFY_STEP = {
    "physician": "You are the provider: evaluate the patient now and decide on treatment and orders.",
    "lvn": "Notify the RN and the provider now.",
    "cna": "Tell the RN right away and stay with the patient.",
}

# Exact steps replaced for one role. Anything not listed stays as written.
ROLE_STEP_CHANGES = {
    "physician": {
        "Notify the provider now; obtain a 12-lead ECG if your setting has one and it is ordered.":
            "You are the provider: evaluate the patient now and order a 12-lead ECG if indicated.",
        "Review recent opioid or sedative medications.":
            "Review recent opioid or sedative medications and consider reversal if indicated.",
        "Document it and let the provider know during routine follow-up, or sooner if the patient has symptoms.":
            "Document it and address it in the plan of care, sooner if the patient has symptoms.",
    },
    "lvn": {
        "Notify the provider now; obtain a 12-lead ECG if your setting has one and it is ordered.":
            "Notify the RN and the provider now; obtain a 12-lead ECG if it is ordered.",
        "Document it and let the provider know during routine follow-up, or sooner if the patient has symptoms.":
            "Document it and tell the RN or provider, sooner if the patient has symptoms.",
    },
    "cna": {
        "Notify the provider now; obtain a 12-lead ECG if your setting has one and it is ordered.":
            "Tell the RN right away and stay with the patient.",
        "If the reading is confirmed, give oxygen per your facility's protocol and sit the patient upright.":
            "If the reading is confirmed, sit the patient upright and tell the RN right away so oxygen can be started.",
        "Review recent opioid or sedative medications.":
            "Tell the RN about any pain or sleep medicine you know the patient received.",
        "Assess the patient now.":
            "Check on the patient now and note any symptoms for the RN.",
        "Document it and let the provider know during routine follow-up, or sooner if the patient has symptoms.":
            "Document it and tell the RN, right away if the patient has symptoms.",
    },
}


def _for_role(steps, role):
    """Rewrites a list of steps for the person entering the reading."""
    changes = ROLE_STEP_CHANGES.get(role, {})
    result = []
    for step in steps:
        if step in changes:
            result.append(changes[step])
        elif step.startswith("Notify the provider") and role in NOTIFY_STEP:
            result.append(NOTIFY_STEP[role])
        else:
            result.append(step)
    return result


def next_steps(field, severity, direction, role=None):
    """
    Returns {"title": str, "urgency": str, "steps": [str, ...], "for_role": role}
    for a result, or None for ok / unknown results.
    urgency is one of: "emergency", "check_entry", "routine".
    role is the logged-in user's role (physician, rn, lvn, cna, admin) or None.
    """
    name = FIELD_NAMES.get(field, field)

    if severity == "critical":
        entry = CRITICAL_STEPS.get((field, direction), GENERIC_CRITICAL)
        title, urgency, steps = entry["title"], "emergency", entry["steps"]
    elif severity == "implausible":
        title, urgency, steps = f"{name}: likely entry error", "check_entry", IMPLAUSIBLE_STEPS["steps"]
    elif severity == "warning":
        word = "low" if direction == "low" else "high"
        title, urgency, steps = f"{name} {word}", "routine", WARNING_STEPS["steps"]
    else:
        return None

    return {"title": title, "urgency": urgency, "steps": _for_role(steps, role), "for_role": role}
