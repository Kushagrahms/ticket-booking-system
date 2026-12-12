"""Single source of 'now' so time-dependent rules use one clock (always UTC)."""
from datetime import datetime, timezone


def utcnow() -> datetime:
    return datetime.now(timezone.utc)