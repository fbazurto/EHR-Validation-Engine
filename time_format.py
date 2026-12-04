# Turns a number of seconds into a short phrase such as
# "just now", "45 seconds ago", "3 minutes ago", "2 hours ago", "4 days ago",
# "3 weeks ago", "5 months ago", or "2 years ago".
#
# Used by the duplicate check reasons and by the "Latest readings" table,
# so every "how long ago" in the app is worded the same way.

# Each unit and how many seconds it holds, from largest to smallest.
# A month is treated as 30 days and a year as 365 days. That is close enough
# for a "how long ago" label.
_UNITS = [
    ("year", 365 * 24 * 60 * 60),
    ("month", 30 * 24 * 60 * 60),
    ("week", 7 * 24 * 60 * 60),
    ("day", 24 * 60 * 60),
    ("hour", 60 * 60),
    ("minute", 60),
    ("second", 1),
]


def format_time_ago(seconds):
    """
    Returns a phrase like "3 minutes ago" for a number of seconds.
    Uses the largest unit that fits at least once, and rounds down,
    so 119 seconds is "1 minute ago" and 13 days is "1 week ago".
    """
    # Missing or negative values (for example a clock difference between
    # computers) are treated as "just now" instead of showing a strange number.
    if seconds is None or seconds < 5:
        return "just now"

    seconds = int(seconds)
    for name, size in _UNITS:
        if seconds >= size:
            count = seconds // size
            plural = "" if count == 1 else "s"
            return f"{count} {name}{plural} ago"

    # Not reachable (seconds >= 5 always matches "second"), kept as a safe default
    return "just now"
