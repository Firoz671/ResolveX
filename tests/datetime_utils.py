from datetime import datetime, timezone


def as_naive_utc(value: datetime | None) -> datetime | None:
    """Normalize a timestamp for assertions that hold on SQLite and PostgreSQL.

    SQLite returns naive datetimes while PostgreSQL returns timezone-aware UTC
    values for ``DateTime(timezone=True)`` columns.
    """
    if value is None or value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)
