from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.domain.models import TradeAction


ZERO = Decimal("0")
ONE = Decimal("1")
DEFAULT_MAX_VOLUME_PARTICIPATION_PCT = Decimal("0.10")


class HistoricalLiquidityError(ValueError):
    pass


@dataclass(frozen=True)
class CandleLiquidityFill:
    requested_action: TradeAction
    execution_action: TradeAction
    requested_quantity: Decimal
    capacity_quantity: Decimal
    filled_quantity: Decimal
    remaining_quantity: Decimal
    filled_notional_usd: Decimal
    candle_volume_base: Decimal
    max_volume_participation_pct: Decimal

    @property
    def partial_fill(self) -> bool:
        return (
            self.filled_quantity > ZERO
            and self.remaining_quantity > ZERO
        )

    @property
    def fill_available(self) -> bool:
        return self.filled_quantity > ZERO

    def as_dict(self) -> dict[str, Any]:
        return {
            "model": "base-candle-volume-participation-v1",
            "requested_action": self.requested_action.value,
            "execution_action": self.execution_action.value,
            "requested_quantity": str(self.requested_quantity),
            "capacity_quantity": str(self.capacity_quantity),
            "filled_quantity": str(self.filled_quantity),
            "remaining_quantity": str(self.remaining_quantity),
            "filled_notional_usd": str(self.filled_notional_usd),
            "candle_volume_base": str(self.candle_volume_base),
            "max_volume_participation_pct": str(
                self.max_volume_participation_pct
            ),
            "partial_fill": self.partial_fill,
        }


def _d(value: Any, *, field: str) -> Decimal:
    try:
        parsed = Decimal(str(value))
    except Exception as exc:
        raise HistoricalLiquidityError(
            f"Invalid decimal for {field}"
        ) from exc
    if not parsed.is_finite():
        raise HistoricalLiquidityError(
            f"Non-finite decimal for {field}"
        )
    return parsed


def limit_fill_to_candle_liquidity(
    *,
    action: TradeAction,
    quantity_price_usd: Any,
    requested_notional_usd: Any,
    position_quantity: Any,
    candle_volume_base: Any,
    max_volume_participation_pct: Any = (
        DEFAULT_MAX_VOLUME_PARTICIPATION_PCT
    ),
) -> CandleLiquidityFill:
    if action not in {
        TradeAction.BUY,
        TradeAction.SELL,
        TradeAction.CLOSE,
    }:
        raise HistoricalLiquidityError(
            f"Unsupported liquidity action: {action.value}"
        )

    price = _d(quantity_price_usd, field="quantity_price_usd")
    notional = max(
        ZERO,
        _d(
            requested_notional_usd,
            field="requested_notional_usd",
        ),
    )
    position = max(
        ZERO,
        _d(position_quantity, field="position_quantity"),
    )
    volume = max(
        ZERO,
        _d(candle_volume_base, field="candle_volume_base"),
    )
    participation = _d(
        max_volume_participation_pct,
        field="max_volume_participation_pct",
    )

    if price <= ZERO:
        raise HistoricalLiquidityError(
            "quantity_price_usd must be positive"
        )
    if participation <= ZERO or participation > ONE:
        raise HistoricalLiquidityError(
            "max_volume_participation_pct must be > 0 and <= 1"
        )

    requested_quantity = (
        position
        if action == TradeAction.CLOSE
        else notional / price
    )
    capacity_quantity = volume * participation
    filled_quantity = min(
        requested_quantity,
        capacity_quantity,
    )
    remaining_quantity = max(
        ZERO,
        requested_quantity - filled_quantity,
    )

    execution_action = action
    if (
        action == TradeAction.CLOSE
        and remaining_quantity > ZERO
        and filled_quantity > ZERO
    ):
        execution_action = TradeAction.SELL

    return CandleLiquidityFill(
        requested_action=action,
        execution_action=execution_action,
        requested_quantity=requested_quantity,
        capacity_quantity=capacity_quantity,
        filled_quantity=filled_quantity,
        remaining_quantity=remaining_quantity,
        filled_notional_usd=filled_quantity * price,
        candle_volume_base=volume,
        max_volume_participation_pct=participation,
    )


__all__ = [
    "CandleLiquidityFill",
    "DEFAULT_MAX_VOLUME_PARTICIPATION_PCT",
    "HistoricalLiquidityError",
    "limit_fill_to_candle_liquidity",
]
