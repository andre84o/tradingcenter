from datetime import datetime, timezone

from app.services.clock import FixedClock, SystemClock


def test_fixed_clock_normalizes_to_utc() -> None:
    value = datetime(2026, 10, 8, 12, 0)
    result = FixedClock(value).now()

    assert result == datetime(2026, 10, 8, 12, 0, tzinfo=timezone.utc)


def test_system_clock_is_timezone_aware_utc() -> None:
    result = SystemClock().now()

    assert result.tzinfo is not None
    assert result.utcoffset() is not None
    assert result.utcoffset().total_seconds() == 0
