"""Market type, position side and order side, kept apart.

``TradeAction`` (BUY/SELL/HOLD/CLOSE) stays the spot decision vocabulary and
is unchanged. Futures orders are described by what they do to a position
(``PositionSide`` + ``PositionEffect``); the order side is always derived from
that pair by ``order_side_for`` and is never chosen freely, so "open SHORT"
cannot be confused with "close LONG" even though both are SELL orders.

docs/okx-futures-long-short.md, "Domain model".
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

ZERO = Decimal("0")


class MarketType(StrEnum):
    SPOT = "SPOT"
    FUTURES = "FUTURES"


class PositionSide(StrEnum):
    LONG = "LONG"
    SHORT = "SHORT"


class OrderSide(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class PositionEffect(StrEnum):
    OPEN = "OPEN"
    INCREASE = "INCREASE"
    REDUCE = "REDUCE"
    CLOSE = "CLOSE"


REDUCING_EFFECTS = frozenset({PositionEffect.REDUCE, PositionEffect.CLOSE})
ADDING_EFFECTS = frozenset({PositionEffect.OPEN, PositionEffect.INCREASE})


class TradingModelError(ValueError):
    """An order/position combination the model does not allow."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def order_side_for(
    side: PositionSide,
    effect: PositionEffect,
) -> OrderSide:
    """The only mapping from position intent to order side.

    | position | OPEN/INCREASE | REDUCE/CLOSE |
    | LONG     | BUY           | SELL         |
    | SHORT    | SELL          | BUY          |
    """
    adds = effect in ADDING_EFFECTS
    if side is PositionSide.LONG:
        return OrderSide.BUY if adds else OrderSide.SELL
    return OrderSide.SELL if adds else OrderSide.BUY


def is_reduce_only(effect: PositionEffect) -> bool:
    return effect in REDUCING_EFFECTS


@dataclass(frozen=True)
class PositionState:
    """An agent's virtual position in one instrument.

    ``quantity`` is the absolute size (never negative); the direction is
    ``side``. A flat position has quantity 0 and ``side`` None.
    """

    market_type: MarketType
    side: PositionSide | None
    quantity: Decimal

    def __post_init__(self) -> None:
        if self.quantity < ZERO:
            raise TradingModelError(
                "negative_quantity",
                "Position quantity is absolute and cannot be negative",
            )
        if self.quantity == ZERO and self.side is not None:
            raise TradingModelError(
                "flat_position_with_side",
                "A flat position has no side",
            )
        if self.quantity > ZERO and self.side is None:
            raise TradingModelError(
                "open_position_without_side",
                "An open position needs a side",
            )
        if (
            self.market_type is MarketType.SPOT
            and self.side is PositionSide.SHORT
        ):
            raise TradingModelError(
                "spot_short_not_supported",
                "SPOT positions are long-only",
            )

    @property
    def is_flat(self) -> bool:
        return self.quantity == ZERO


@dataclass(frozen=True)
class OrderIntent:
    market_type: MarketType
    side: PositionSide
    effect: PositionEffect
    quantity: Decimal

    @property
    def order_side(self) -> OrderSide:
        return order_side_for(self.side, self.effect)

    @property
    def reduce_only(self) -> bool:
        return is_reduce_only(self.effect)


def validate_intent(
    position: PositionState,
    intent: OrderIntent,
) -> PositionState:
    """Check an intent against the current position; return the result.

    Fails closed on everything the model does not allow: SPOT shorts,
    adding to the opposite side (no implicit reversal), reducing more than
    the open quantity, reducing a flat position, a CLOSE that is not the
    full quantity, and mixing market types.
    """
    if intent.market_type is not position.market_type:
        raise TradingModelError(
            "market_type_mismatch",
            "Order market type differs from the position market type",
        )
    if intent.quantity <= ZERO:
        raise TradingModelError(
            "non_positive_quantity", "Order quantity must be positive",
        )
    if (
        intent.market_type is MarketType.SPOT
        and intent.side is PositionSide.SHORT
    ):
        raise TradingModelError(
            "spot_short_not_supported", "SPOT orders are long-only",
        )

    if intent.effect is PositionEffect.OPEN:
        if not position.is_flat:
            raise TradingModelError(
                "open_requires_flat_position",
                "OPEN requires a flat position (no implicit reversal)",
            )
        return PositionState(
            intent.market_type, intent.side, intent.quantity,
        )

    if position.is_flat:
        raise TradingModelError(
            "no_open_position",
            f"{intent.effect.value} requires an open position",
        )
    if position.side is not intent.side:
        raise TradingModelError(
            "position_side_mismatch",
            "Order side does not match the open position side; reversal "
            "requires an explicit CLOSE first",
        )

    if intent.effect is PositionEffect.INCREASE:
        return PositionState(
            intent.market_type,
            intent.side,
            position.quantity + intent.quantity,
        )
    if intent.quantity > position.quantity:
        raise TradingModelError(
            "reduce_exceeds_position",
            "Reduce-only order exceeds the open position",
        )
    if intent.effect is PositionEffect.CLOSE:
        if intent.quantity != position.quantity:
            raise TradingModelError(
                "close_must_be_full",
                "CLOSE must cover the full open quantity",
            )
        return PositionState(intent.market_type, None, ZERO)
    remaining = position.quantity - intent.quantity
    if remaining == ZERO:
        return PositionState(intent.market_type, None, ZERO)
    return PositionState(intent.market_type, intent.side, remaining)


def signed_quantity(side: PositionSide | None, quantity: Decimal) -> Decimal:
    """+quantity for LONG, -quantity for SHORT; used for net exposure."""
    if side is None or quantity == ZERO:
        return ZERO
    return quantity if side is PositionSide.LONG else -quantity


__all__ = [
    "ADDING_EFFECTS",
    "MarketType",
    "OrderIntent",
    "OrderSide",
    "PositionEffect",
    "PositionSide",
    "PositionState",
    "REDUCING_EFFECTS",
    "TradingModelError",
    "is_reduce_only",
    "order_side_for",
    "signed_quantity",
    "validate_intent",
]
