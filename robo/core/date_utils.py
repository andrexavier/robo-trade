from datetime import UTC, datetime


def timezone_now() -> datetime:
    return datetime.now(UTC)
