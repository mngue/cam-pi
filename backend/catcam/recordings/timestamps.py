"""Convert between stored recording timestamps and offset-aware API timestamps.

Recording timestamps are stored as naive Pi-local wall time
("YYYY-MM-DD HH:MM:SS"), which orders correctly as text in SQLite. A browser in
another time zone cannot interpret that, so the API sends them as ISO 8601 with
the Pi's UTC offset for that date, and converts offset-aware query bounds back
to the stored form before comparing.
"""

from __future__ import annotations

from datetime import datetime

STORED_FORMAT = "%Y-%m-%d %H:%M:%S"


def to_api(stored: str | None) -> str | None:
    """Attach the Pi's UTC offset to a stored naive local timestamp."""
    if not stored:
        return stored
    try:
        naive = datetime.fromisoformat(stored)
    except ValueError:
        return stored
    if naive.tzinfo is not None:
        return naive.isoformat(timespec="seconds")
    # astimezone() on a naive datetime assumes system local time and picks the
    # offset in effect on that date, so DST boundaries come out right.
    return naive.astimezone().isoformat(timespec="seconds")


def to_stored(value: str | None) -> str | None:
    """Normalize a query bound to the stored naive local format.

    Offset-aware values (what the frontend sends) convert to Pi-local time.
    Naive values are taken as Pi-local already, which keeps old clients and
    scripts working.
    """
    if not value:
        return value
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone().replace(tzinfo=None)
    return parsed.strftime(STORED_FORMAT)
