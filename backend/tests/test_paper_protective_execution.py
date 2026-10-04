from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.services.paper_protective_execution import (
    protective_exit_reason,
)


NOW = datetime(2026, 10, 4, 12, 0, tzinfo=timezone.utc)


def _position(
    *,
    stop: str = "95",
    take: str = "110",
    max_exit_at: datetime | None = None,
) -> dict:
    return {
        "stop_loss_price_usd": stop,
        "take_profit_price_usd": take,
        "max_exit_at": (
            max_exit_at or NOW + timedelta(hours=1)
        ).isoformat(),
    }


def test_stop_loss_has_priority() -> None:
    assert protective_exit_reason(
        position=_position(stop="100", take="90"),
        trigger_price=Decimal("95"),
        now=NOW,
    ) == "stop_loss_exit"


def test_take_profit_exit() -> None:
    assert protective_exit_reason(
        position=_position(),
        trigger_price=Decimal("111"),
        now=NOW,
    ) == "take_profit_exit"


def test_maximum_holding_exit() -> None:
    assert protective_exit_reason(
        position=_position(
            max_exit_at=NOW - timedelta(seconds=1)
        ),
        trigger_price=Decimal("100"),
        now=NOW,
    ) == "maximum_holding_time_exit"


def test_no_protective_exit() -> None:
    assert protective_exit_reason(
        position=_position(),
        trigger_price=Decimal("100"),
        now=NOW,
    ) is None
