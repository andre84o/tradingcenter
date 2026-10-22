from decimal import Decimal

import pytest

from app.domain.models import TradeAction
from app.domain.trading import (
    MarketType,
    OrderIntent,
    OrderSide,
    PositionEffect,
    PositionSide,
    PositionState,
    TradingModelError,
    is_reduce_only,
    order_side_for,
    signed_quantity,
    validate_intent,
)

FLAT_FUT = PositionState(MarketType.FUTURES, None, Decimal("0"))
FLAT_SPOT = PositionState(MarketType.SPOT, None, Decimal("0"))


@pytest.mark.parametrize(
    ("side", "effect", "expected"),
    [
        (PositionSide.LONG, PositionEffect.OPEN, OrderSide.BUY),
        (PositionSide.LONG, PositionEffect.INCREASE, OrderSide.BUY),
        (PositionSide.LONG, PositionEffect.REDUCE, OrderSide.SELL),
        (PositionSide.LONG, PositionEffect.CLOSE, OrderSide.SELL),
        (PositionSide.SHORT, PositionEffect.OPEN, OrderSide.SELL),
        (PositionSide.SHORT, PositionEffect.INCREASE, OrderSide.SELL),
        (PositionSide.SHORT, PositionEffect.REDUCE, OrderSide.BUY),
        (PositionSide.SHORT, PositionEffect.CLOSE, OrderSide.BUY),
    ],
)
def test_order_side_is_derived_from_position_side_and_effect(side, effect, expected):
    assert order_side_for(side, effect) is expected
    assert OrderIntent(MarketType.FUTURES, side, effect, Decimal("1")).order_side is expected


def test_reduce_only_follows_effect():
    assert is_reduce_only(PositionEffect.CLOSE)
    assert is_reduce_only(PositionEffect.REDUCE)
    assert not is_reduce_only(PositionEffect.OPEN)
    assert not is_reduce_only(PositionEffect.INCREASE)


def test_spot_trade_action_vocabulary_is_unchanged():
    assert [item.value for item in TradeAction] == ["buy", "sell", "hold", "close"]


def test_futures_long_and_short_open_increase_reduce_close():
    for side in PositionSide:
        opened = validate_intent(
            FLAT_FUT, OrderIntent(MarketType.FUTURES, side, PositionEffect.OPEN, Decimal("3")),
        )
        assert opened == PositionState(MarketType.FUTURES, side, Decimal("3"))
        increased = validate_intent(
            opened, OrderIntent(MarketType.FUTURES, side, PositionEffect.INCREASE, Decimal("2")),
        )
        assert increased.quantity == Decimal("5")
        reduced = validate_intent(
            increased, OrderIntent(MarketType.FUTURES, side, PositionEffect.REDUCE, Decimal("4")),
        )
        assert reduced == PositionState(MarketType.FUTURES, side, Decimal("1"))
        closed = validate_intent(
            reduced, OrderIntent(MarketType.FUTURES, side, PositionEffect.CLOSE, Decimal("1")),
        )
        assert closed.is_flat and closed.side is None


def test_reduce_to_zero_is_flat():
    short = PositionState(MarketType.FUTURES, PositionSide.SHORT, Decimal("2"))
    result = validate_intent(
        short, OrderIntent(MarketType.FUTURES, PositionSide.SHORT, PositionEffect.REDUCE, Decimal("2")),
    )
    assert result.is_flat


@pytest.mark.parametrize(
    ("position", "intent", "code"),
    [
        # No implicit reversal: a SHORT open on a LONG position is refused.
        (
            PositionState(MarketType.FUTURES, PositionSide.LONG, Decimal("1")),
            OrderIntent(MarketType.FUTURES, PositionSide.SHORT, PositionEffect.OPEN, Decimal("1")),
            "open_requires_flat_position",
        ),
        (
            PositionState(MarketType.FUTURES, PositionSide.LONG, Decimal("1")),
            OrderIntent(MarketType.FUTURES, PositionSide.SHORT, PositionEffect.INCREASE, Decimal("1")),
            "position_side_mismatch",
        ),
        (
            PositionState(MarketType.FUTURES, PositionSide.LONG, Decimal("1")),
            OrderIntent(MarketType.FUTURES, PositionSide.LONG, PositionEffect.REDUCE, Decimal("2")),
            "reduce_exceeds_position",
        ),
        (
            PositionState(MarketType.FUTURES, PositionSide.SHORT, Decimal("2")),
            OrderIntent(MarketType.FUTURES, PositionSide.SHORT, PositionEffect.CLOSE, Decimal("1")),
            "close_must_be_full",
        ),
        (
            FLAT_FUT,
            OrderIntent(MarketType.FUTURES, PositionSide.LONG, PositionEffect.CLOSE, Decimal("1")),
            "no_open_position",
        ),
        (
            FLAT_SPOT,
            OrderIntent(MarketType.SPOT, PositionSide.SHORT, PositionEffect.OPEN, Decimal("1")),
            "spot_short_not_supported",
        ),
        (
            FLAT_SPOT,
            OrderIntent(MarketType.FUTURES, PositionSide.LONG, PositionEffect.OPEN, Decimal("1")),
            "market_type_mismatch",
        ),
        (
            FLAT_FUT,
            OrderIntent(MarketType.FUTURES, PositionSide.LONG, PositionEffect.OPEN, Decimal("0")),
            "non_positive_quantity",
        ),
    ],
)
def test_disallowed_combinations_fail_closed(position, intent, code):
    with pytest.raises(TradingModelError) as exc:
        validate_intent(position, intent)
    assert exc.value.code == code


def test_position_state_invariants():
    with pytest.raises(TradingModelError):
        PositionState(MarketType.FUTURES, PositionSide.LONG, Decimal("-1"))
    with pytest.raises(TradingModelError):
        PositionState(MarketType.FUTURES, PositionSide.LONG, Decimal("0"))
    with pytest.raises(TradingModelError):
        PositionState(MarketType.FUTURES, None, Decimal("1"))
    with pytest.raises(TradingModelError):
        PositionState(MarketType.SPOT, PositionSide.SHORT, Decimal("1"))


def test_signed_quantity_for_net_exposure():
    assert signed_quantity(PositionSide.LONG, Decimal("2")) == Decimal("2")
    assert signed_quantity(PositionSide.SHORT, Decimal("2")) == Decimal("-2")
    assert signed_quantity(None, Decimal("0")) == Decimal("0")
