from datetime import datetime, timedelta, timezone

from app.services.clock import utc_now
from app.domain.models import TimeExitResult, TradingStyle


def evaluate_time_exit(
    *,
    opened_at: datetime,
    trading_style: TradingStyle,
    day_max_hold_minutes: int,
    swing_max_hold_minutes: int,
    now: datetime | None = None,
) -> TimeExitResult:
    if opened_at.tzinfo is None:
        opened_at = opened_at.replace(tzinfo=timezone.utc)

    current_time = now or utc_now()
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=timezone.utc)

    max_minutes = (
        day_max_hold_minutes
        if trading_style == TradingStyle.DAY
        else swing_max_hold_minutes
    )
    deadline = opened_at + timedelta(minutes=max_minutes)
    should_close = current_time >= deadline

    return TimeExitResult(
        trading_style=trading_style,
        opened_at=opened_at,
        deadline_at=deadline,
        should_close=should_close,
        reason=(
            "maximum_holding_time_reached"
            if should_close
            else "within_holding_window"
        ),
    )
