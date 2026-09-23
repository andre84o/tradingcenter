from decimal import Decimal
from uuid import uuid4

import pytest

from app.domain.models import PaperOrderRequest, TradeAction
from app.services.paper import PaperTradeError, execute_paper_order


def test_hold_does_not_change_account() -> None:
    result = execute_paper_order(
        PaperOrderRequest(
            agent_id=uuid4(),
            symbol="BTC-USD",
            action=TradeAction.HOLD,
            market_price_usd=Decimal("60000"),
            cash_balance_usd=Decimal("100"),
        )
    )

    assert result.filled is False
    assert result.cash_balance_after_usd == Decimal("100")
    assert result.position_quantity_after == Decimal("0")


def test_buy_applies_fee_and_slippage() -> None:
    result = execute_paper_order(
        PaperOrderRequest(
            agent_id=uuid4(),
            symbol="BTC-USD",
            action=TradeAction.BUY,
            market_price_usd=Decimal("100"),
            notional_usd=Decimal("50"),
            cash_balance_usd=Decimal("100"),
            fee_bps=Decimal("100"),
            slippage_bps=Decimal("100"),
        )
    )

    assert result.fill_price_usd == Decimal("101")
    assert result.exchange_fee_usd == Decimal("0.5")
    assert result.cash_balance_after_usd == Decimal("49.5")
    assert result.position_quantity_after > Decimal("0")
    assert result.slippage_cost_usd > Decimal("0")


def test_sell_cannot_exceed_long_position() -> None:
    with pytest.raises(PaperTradeError):
        execute_paper_order(
            PaperOrderRequest(
                agent_id=uuid4(),
                symbol="BTC-USD",
                action=TradeAction.SELL,
                market_price_usd=Decimal("100"),
                notional_usd=Decimal("100"),
                cash_balance_usd=Decimal("0"),
                position_quantity=Decimal("0.5"),
                average_entry_price_usd=Decimal("90"),
            )
        )


def test_close_realizes_profit_after_fee() -> None:
    result = execute_paper_order(
        PaperOrderRequest(
            agent_id=uuid4(),
            symbol="BTC-USD",
            action=TradeAction.CLOSE,
            market_price_usd=Decimal("110"),
            cash_balance_usd=Decimal("0"),
            position_quantity=Decimal("1"),
            average_entry_price_usd=Decimal("100"),
            fee_bps=Decimal("100"),
        )
    )

    assert result.position_quantity_after == Decimal("0")
    assert result.exchange_fee_usd == Decimal("1.10")
    assert result.realized_pnl_usd == Decimal("8.90")
    assert result.cash_balance_after_usd == Decimal("108.90")
