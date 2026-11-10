# duplicate_detector.py
# Feature 4: duplicate detection for vital sign readings.
# Job: before a new reading is saved, look at recent readings for the SAME patient
# and the SAME vital sign, and say whether the new one looks like a repeat entry.
#
# Important safety rule: this file never blocks, deletes, or merges anything.
# A repeated reading can be legitimate (for example, taking blood pressure again
# after a high result). The detector only reports what it found so a person can decide.
#
# The four possible answers:
#   not_checked        -> no patient ID was given, so there is nothing to compare against
#   not_duplicate      -> no similar recent reading was found
#   possible_duplicate -> a recent reading has a value within 2% of the new one
#   probable_duplicate -> a recent reading has the same value (within the last 10 minutes)
#   exact_duplicate    -> a reading with the same value was submitted in the last 60 seconds

# text lets SQL be written as a string
from sqlalchemy import text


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
        # The database connection is passed in by ValidationService,
        # so this file does not need its own login details.
        self.engine = engine

    def check(self, patient_id, field, normalized_value):
        """
        Looks for recent readings that match the new one.
        patient_id: the fake patient ID typed on the page (for example "P001")
        field: the vital sign name (for example "systolic_bp")
        normalized_value: the value AFTER unit conversion
        Returns a dictionary describing what was found.
        """

        # Without a patient ID there is no way to know whose reading this is,
        # so duplicates cannot be checked.
        if not patient_id:
            return self._result(
                "not_checked", None,
                ["no patient ID was given, so duplicates could not be checked"]
            )

        # Ask the database for this patient's recent readings of the same vital sign.
        # TIMESTAMPDIFF(SECOND, timestamp, NOW()) = how many seconds ago the row was saved.
        # The database does the time math so the laptop clock does not matter.
        with self.engine.connect() as conn:
            rows = conn.execute(text("""
                SELECT id, value, TIMESTAMPDIFF(SECOND, timestamp, NOW()) AS seconds_ago
                FROM validation_events
                WHERE patient_id = :patient_id
                  AND field_name = :field
                  AND TIMESTAMPDIFF(SECOND, timestamp, NOW()) <= :window
                ORDER BY timestamp DESC, id DESC
                LIMIT 20
            """), {
                "patient_id": patient_id,
                "field": field,
                "window": self.WINDOW_SECONDS
            }).fetchall()

        # Decide which of the answers fits, based on the rows that came back.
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

            # Skip rows with a missing value. There is nothing to compare.
            if previous_value is None:
                continue

            # How far apart the two values are
            difference = abs(previous_value - new_value)

            # same = identical value (allowing for tiny decimal storage differences)
            same = difference <= self.SAME_TOLERANCE

            # close = within 2% of the new value
            close = difference <= abs(new_value) * self.CLOSE_PERCENT

            # Pick the status for THIS row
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
                # Not similar enough. Move on to the next row.
                continue

            # Keep this row only if it is a stronger match than anything seen so far
            if rank > best_rank:
                best_rank = rank
                best_result = self._result(status, event_id, [
                    "same patient",
                    "same vital sign",
                    value_reason,
                    f"submitted {seconds_ago} seconds ago"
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