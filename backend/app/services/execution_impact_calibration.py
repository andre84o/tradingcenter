from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from typing import Any, Iterable


BPS = Decimal("10000")
ONE_HUNDRED = Decimal("100")
ZERO = Decimal("0")


class ExecutionImpactCalibrationError(ValueError):
    pass


@dataclass(frozen=True)
class DepthImpactEstimate:
    source: str
    side: str
    requested_quantity: Decimal
    filled_quantity: Decimal
    fill_rate_pct: Decimal
    best_price: Decimal
    vwap_price: Decimal
    impact_bps: Decimal
    captured_depth_quote: Decimal
    full_fill_available: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "side": self.side,
            "requested_quantity": self.requested_quantity,
            "filled_quantity": self.filled_quantity,
            "fill_rate_pct": self.fill_rate_pct,
            "best_price": self.best_price,
            "vwap_price": self.vwap_price,
            "impact_bps": self.impact_bps,
            "captured_depth_quote": self.captured_depth_quote,
            "full_fill_available": self.full_fill_available,
            "descriptive_only": True,
            "execution_authority": False,
        }


def _d(value: Any, *, field: str) -> Decimal:
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ExecutionImpactCalibrationError(
            f"Invalid decimal for {field}"
        ) from exc
    if not parsed.is_finite():
        raise ExecutionImpactCalibrationError(
            f"Non-finite decimal for {field}"
        )
    return parsed


def _level(value: Any) -> tuple[Decimal, Decimal]:
    if isinstance(value, dict):
        price = value.get("price")
        size = (
            value.get("volume")
            if value.get("volume") is not None
            else value.get("size")
        )
        if size is None:
            size = value.get("quantity")
    elif isinstance(value, (list, tuple)) and len(value) >= 2:
        price = value[0]
        size = value[1]
    else:
        raise ExecutionImpactCalibrationError(
            "Depth level must be an object or [price, size]"
        )

    parsed_price = _d(price, field="level.price")
    parsed_size = _d(size, field="level.size")
    if parsed_price <= ZERO or parsed_size < ZERO:
        raise ExecutionImpactCalibrationError(
            "Depth level requires positive price and non-negative size"
        )
    return parsed_price, parsed_size


def estimate_depth_impact(
    *,
    side: str,
    quantity: Any,
    bids: Iterable[Any],
    asks: Iterable[Any],
    source: str,
) -> DepthImpactEstimate:
    normalized_side = side.strip().lower()
    if normalized_side not in {"buy", "sell"}:
        raise ExecutionImpactCalibrationError(
            "side must be buy or sell"
        )

    requested = _d(quantity, field="quantity")
    if requested <= ZERO:
        raise ExecutionImpactCalibrationError(
            "quantity must be positive"
        )

    raw_levels = list(
        asks if normalized_side == "buy" else bids
    )
    if not raw_levels:
        raise ExecutionImpactCalibrationError(
            "No executable depth levels available"
        )

    levels = [
        level
        for row in raw_levels
        if (level := _level(row))[1] > ZERO
    ]
    if not levels:
        raise ExecutionImpactCalibrationError(
            "Captured depth has no positive executable size"
        )
    levels.sort(
        key=lambda row: row[0],
        reverse=normalized_side == "sell",
    )

    best_price = levels[0][0]
    captured_depth_quote = sum(
        (price * size for price, size in levels),
        ZERO,
    )

    remaining = requested
    filled = ZERO
    quote_value = ZERO

    for price, available in levels:
        if remaining <= ZERO:
            break
        take = min(remaining, available)
        if take <= ZERO:
            continue
        filled += take
        quote_value += take * price
        remaining -= take

    if filled <= ZERO:
        raise ExecutionImpactCalibrationError(
            "Captured depth has no executable quantity"
        )

    vwap = quote_value / filled
    if normalized_side == "buy":
        impact_bps = (
            (vwap / best_price) - Decimal("1")
        ) * BPS
    else:
        impact_bps = (
            Decimal("1") - (vwap / best_price)
        ) * BPS

    fill_rate_pct = (
        filled / requested * ONE_HUNDRED
    )
    return DepthImpactEstimate(
        source=source,
        side=normalized_side,
        requested_quantity=requested,
        filled_quantity=filled,
        fill_rate_pct=fill_rate_pct,
        best_price=best_price,
        vwap_price=vwap,
        impact_bps=max(impact_bps, ZERO),
        captured_depth_quote=captured_depth_quote,
        full_fill_available=filled >= requested,
    )


def implied_slippage_bps(
    *,
    side: str,
    fill_price: Any,
    quantity: Any,
    slippage_cost: Any,
) -> Decimal:
    normalized_side = side.strip().lower()
    if normalized_side not in {"buy", "sell"}:
        raise ExecutionImpactCalibrationError(
            "side must be buy or sell"
        )

    price = _d(fill_price, field="fill_price")
    qty = _d(quantity, field="quantity")
    cost = _d(slippage_cost, field="slippage_cost")
    if price <= ZERO or qty <= ZERO or cost < ZERO:
        raise ExecutionImpactCalibrationError(
            "fill price and quantity must be positive; "
            "slippage cost cannot be negative"
        )

    per_unit = cost / qty
    reference = (
        price - per_unit
        if normalized_side == "buy"
        else price + per_unit
    )
    if reference <= ZERO:
        raise ExecutionImpactCalibrationError(
            "Reconstructed reference price must be positive"
        )
    return per_unit / reference * BPS


def _nearest_rank(
    values: list[Decimal],
    percentile: Decimal,
) -> Decimal | None:
    if not values:
        return None
    ordered = sorted(values)
    rank = (
        Decimal(len(ordered)) * percentile
    ).to_integral_value(rounding=ROUND_CEILING)
    index = max(
        0,
        min(len(ordered) - 1, int(rank) - 1),
    )
    return ordered[index]


def summarize_impact_estimates(
    estimates: Iterable[DepthImpactEstimate],
    *,
    configured_slippage_bps: Any,
) -> dict[str, Any]:
    rows = list(estimates)
    configured = _d(
        configured_slippage_bps,
        field="configured_slippage_bps",
    )
    if configured < ZERO:
        raise ExecutionImpactCalibrationError(
            "configured_slippage_bps cannot be negative"
        )

    impacts = [row.impact_bps for row in rows]
    full_fill_count = sum(
        1 for row in rows if row.full_fill_available
    )
    return {
        "sample_count": len(rows),
        "full_fill_count": full_fill_count,
        "partial_fill_count": len(rows) - full_fill_count,
        "impact_bps_p50": _nearest_rank(
            impacts,
            Decimal("0.50"),
        ),
        "impact_bps_p90": _nearest_rank(
            impacts,
            Decimal("0.90"),
        ),
        "impact_bps_max": (
            max(impacts) if impacts else None
        ),
        "configured_slippage_bps": configured,
        "descriptive_only": True,
        "execution_authority": False,
    }


__all__ = [
    "DepthImpactEstimate",
    "ExecutionImpactCalibrationError",
    "estimate_depth_impact",
    "implied_slippage_bps",
    "summarize_impact_estimates",
]
