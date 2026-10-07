from decimal import Decimal
from uuid import UUID

from app.domain.models import PaperOrderRequest, TradeAction
from app.services.historical_liquidity import (
    limit_fill_to_candle_liquidity,
)
from app.services.paper import execute_paper_order, paper_fill_price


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



def test_liquidity_cap_matches_paper_fill_quantity_with_slippage() -> None:
    market_price = Decimal("100")
    slippage_bps = Decimal("10")
    expected_fill_price = paper_fill_price(
        market_price,
        TradeAction.SELL,
        slippage_bps,
    )
    liquidity = limit_fill_to_candle_liquidity(
        action=TradeAction.SELL,
        quantity_price_usd=expected_fill_price,
        requested_notional_usd=expected_fill_price * Decimal("10"),
        position_quantity=Decimal("10"),
        candle_volume_base=Decimal("20"),
        max_volume_participation_pct=Decimal("0.10"),
    )

    fill = execute_paper_order(
        PaperOrderRequest(
            agent_id=UUID("00000000-0000-4000-8000-000000000001"),
            symbol="BTC/USD",
            action=liquidity.execution_action,
            market_price_usd=market_price,
            notional_usd=liquidity.filled_notional_usd,
            cash_balance_usd=Decimal("0"),
            position_quantity=Decimal("10"),
            average_entry_price_usd=Decimal("90"),
            fee_bps=Decimal("0"),
            slippage_bps=slippage_bps,
            trading_style="day",
        )
    )

    assert liquidity.capacity_quantity == Decimal("2.0")
    assert fill.quantity == liquidity.filled_quantity == Decimal("2.0")
