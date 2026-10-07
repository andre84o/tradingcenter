from decimal import Decimal

from app.domain.models import TradeAction
from app.services.historical_liquidity import (
    limit_fill_to_candle_liquidity,
)


def test_buy_is_capped_by_candle_volume_participation() -> None:
    result = limit_fill_to_candle_liquidity(
        action=TradeAction.BUY,
        quantity_price_usd=Decimal("100"),
        requested_notional_usd=Decimal("1000"),
        position_quantity=Decimal("0"),
        candle_volume_base=Decimal("20"),
        max_volume_participation_pct=Decimal("0.10"),
    )

    assert result.requested_quantity == Decimal("10")
    assert result.capacity_quantity == Decimal("2.0")
    assert result.filled_quantity == Decimal("2.0")
    assert result.remaining_quantity == Decimal("8.0")
    assert result.filled_notional_usd == Decimal("200.0")
    assert result.partial_fill is True
    assert result.execution_action == TradeAction.BUY


def test_partial_close_becomes_sell_for_existing_paper_engine() -> None:
    result = limit_fill_to_candle_liquidity(
        action=TradeAction.CLOSE,
        quantity_price_usd=Decimal("100"),
        requested_notional_usd=Decimal("0"),
        position_quantity=Decimal("5"),
        candle_volume_base=Decimal("10"),
        max_volume_participation_pct=Decimal("0.10"),
    )

    assert result.filled_quantity == Decimal("1.0")
    assert result.remaining_quantity == Decimal("4.0")
    assert result.execution_action == TradeAction.SELL
    assert result.partial_fill is True


def test_full_close_keeps_close_action() -> None:
    result = limit_fill_to_candle_liquidity(
        action=TradeAction.CLOSE,
        quantity_price_usd=Decimal("100"),
        requested_notional_usd=Decimal("0"),
        position_quantity=Decimal("1"),
        candle_volume_base=Decimal("20"),
        max_volume_participation_pct=Decimal("0.10"),
    )

    assert result.filled_quantity == Decimal("1")
    assert result.remaining_quantity == Decimal("0")
    assert result.execution_action == TradeAction.CLOSE
    assert result.partial_fill is False
