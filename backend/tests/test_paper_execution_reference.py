from decimal import Decimal

from app.domain.models import TradeAction
from app.workers.colony import _execution_reference_price


def test_buy_uses_realtime_ask_as_execution_reference() -> None:
    price = _execution_reference_price(
        action=TradeAction.BUY,
        fallback_price=Decimal("100"),
        market_reference={
            "bid_price_usd": "99.90",
            "ask_price_usd": "100.10",
        },
    )

    assert price == Decimal("100.10")


def test_sell_and_close_use_realtime_bid_as_execution_reference() -> None:
    reference = {
        "bid_price_usd": "99.90",
        "ask_price_usd": "100.10",
    }

    assert _execution_reference_price(
        action=TradeAction.SELL,
        fallback_price=Decimal("100"),
        market_reference=reference,
    ) == Decimal("99.90")
    assert _execution_reference_price(
        action=TradeAction.CLOSE,
        fallback_price=Decimal("100"),
        market_reference=reference,
    ) == Decimal("99.90")


def test_execution_reference_falls_back_when_bid_ask_is_missing() -> None:
    assert _execution_reference_price(
        action=TradeAction.BUY,
        fallback_price=Decimal("100"),
        market_reference={"ask_price_usd": None},
    ) == Decimal("100")
