from datetime import datetime, timedelta, timezone

from app.domain.models import TradingStyle
from app.services.holding import evaluate_time_exit


def test_day_trade_is_closed_after_max_window() -> None:
    now = datetime(2026, 9, 23, 12, 0, tzinfo=timezone.utc)
    opened_at = now - timedelta(hours=19)

    result = evaluate_time_exit(
        opened_at=opened_at,
        trading_style=TradingStyle.DAY,
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
        now=now,
    )

    assert result.should_close is True
    assert result.reason == "maximum_holding_time_reached"


def test_swing_trade_can_remain_open_inside_window() -> None:
    now = datetime(2026, 9, 23, 12, 0, tzinfo=timezone.utc)
    opened_at = now - timedelta(hours=24)

    result = evaluate_time_exit(
        opened_at=opened_at,
        trading_style=TradingStyle.SWING,
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
        now=now,
    )

    assert result.should_close is False
