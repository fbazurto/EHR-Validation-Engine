# Flags readings that look like a repeat of a recent entry for the same patient and
# vital sign. Results are advisory: nothing is blocked, merged, or deleted, since a
# repeated reading can be legitimate (rechecking a high blood pressure, for example).
#
# Statuses:
#   not_checked        -> no patient ID was given, so there is nothing to compare against
#   not_duplicate      -> no similar recent reading was found
#   possible_duplicate -> a recent reading has a value within 2% of the new one
#   probable_duplicate -> a recent reading has the same value (within the last 10 minutes)
#   exact_duplicate    -> a reading with the same value was submitted in the last 60 seconds

from sqlalchemy import text

from time_format import format_time_ago


class DuplicateDetector:

    # Only readings from the last 10 minutes are compared (600 seconds).
    WINDOW_SECONDS = 600

    # Same value submitted again within 60 seconds counts as an exact duplicate
    # (this is what a double click or a double submit looks like).
    EXACT_SECONDS = 60

    # Two values closer than this are treated as "the same value".
    # A small tolerance is needed because the database stores decimals approximately.
    SAME_TOLERANCE = 0.01

    # Two values within 2% of each other are treated as "nearly the same value".
    CLOSE_PERCENT = 0.02

    def __init__(self, engine):
        self.engine = engine

    def check(self, patient_id, field, normalized_value, exclude_id=None):
        """
        Looks for recent readings that match the new one.
        patient_id: the patient's MRN
        field: the vital sign name (for example "systolic_bp")
        normalized_value: the value AFTER unit conversion
        exclude_id: a reading to ignore (the one a correction replaces)
        Readings already replaced by a correction are ignored too: their value was wrong.
        Returns a dictionary describing what was found.
        """

        if not patient_id:
            return self._result(
                "not_checked", None,
                ["no patient ID was given, so duplicates could not be checked"]
            )

        # The database computes the time difference, so the client clock does not matter.
        with self.engine.connect() as conn:
            rows = conn.execute(text("""
                SELECT id, value, TIMESTAMPDIFF(SECOND, timestamp, NOW()) AS seconds_ago
                FROM validation_events
                WHERE patient_id = :patient_id
                  AND field_name = :field
                  AND TIMESTAMPDIFF(SECOND, timestamp, NOW()) <= :window
                  AND status <> 'corrected'
                  AND id <> :exclude_id
                ORDER BY timestamp DESC, id DESC
                LIMIT 20
            """), {
                "patient_id": patient_id,
                "field": field,
                "window": self.WINDOW_SECONDS,
                "exclude_id": exclude_id or 0
            }).fetchall()

        return self.classify(rows, normalized_value)

    def classify(self, rows, new_value):
        """
        Compares the new value to each recent row and keeps the strongest match.
        rows: a list of (event_id, previous_value, seconds_ago)
        This method does not touch the database, which makes it easy to test.
        """

        # best_rank tracks the strongest match so far:
        # 0 = nothing, 1 = possible, 2 = probable, 3 = exact
        best_rank = 0
        best_result = self._result(
            "not_duplicate", None,
            ["no similar reading for this patient in the last 10 minutes"]
        )

        for event_id, previous_value, seconds_ago in rows:

            if previous_value is None:
                continue

            difference = abs(previous_value - new_value)

            same = difference <= self.SAME_TOLERANCE

            close = difference <= abs(new_value) * self.CLOSE_PERCENT

            if same and seconds_ago <= self.EXACT_SECONDS:
                status, rank = "exact_duplicate", 3
                value_reason = "same value"
            elif same:
                status, rank = "probable_duplicate", 2
                value_reason = "same value"
            elif close:
                status, rank = "possible_duplicate", 1
                value_reason = f"value within 2% of the earlier reading ({previous_value})"
            else:
                continue

            # Keep this row only if it is a stronger match than anything seen so far
            if rank > best_rank:
                best_rank = rank
                best_result = self._result(status, event_id, [
                    "same patient",
                    "same vital sign",
                    value_reason,
                    f"submitted {format_time_ago(seconds_ago)}"
                ])

        return best_result

    def _result(self, status, matched_event_id, reasons):
        """
        Builds the dictionary that is sent back to the caller.
        Every answer has the same shape so the web page can always read it.
        """
        return {
            "duplicate_status": status,
            "matched_event_id": matched_event_id,
            "reasons": reasons,
            "note": "Nothing was blocked. A person should review before deciding."
        }