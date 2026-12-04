# Timestamps are written with the database's clock (NOW()), and the hosted MySQL server
# runs on UTC. A bare "2026-11-22 01:55:00" would be read by the browser as local time and
# show up 8 hours off in California. So every timestamp sent to a page goes through iso(),
# which adds the database's UTC offset ("2026-11-22T01:55:00+00:00"); the browser then
# shows it in the viewer's own time zone.

from sqlalchemy import text

from validation_service import engine

_offset_minutes = None


def offset_minutes():
    """The database clock's offset from UTC, in minutes (0 for a UTC server). Asked once."""
    global _offset_minutes
    if _offset_minutes is None:
        with engine.connect() as conn:
            _offset_minutes = int(conn.execute(text("SELECT TIMESTAMPDIFF(MINUTE, UTC_TIMESTAMP(), NOW())")).scalar())
    return _offset_minutes


def iso(value):
    """A database DATETIME as ISO 8601 text with its UTC offset, or None."""
    if value is None:
        return None
    minutes = offset_minutes()
    sign = "+" if minutes >= 0 else "-"
    hours, mins = divmod(abs(minutes), 60)
    return value.isoformat() + f"{sign}{hours:02d}:{mins:02d}"
