from __future__ import annotations

from decimal import Decimal
from typing import Any


ZERO = Decimal("0")
ONE_HUNDRED = Decimal("100")


def _d(value: Any) -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return ZERO


def build_portfolio_heat(
    *,
    positions: list[dict[str, Any]],
    marks_by_symbol: dict[str, Decimal],
    net_equity_usd: Decimal,
) -> dict[str, Any]:
    stop_risk_usd = ZERO
    positions_with_stop = 0
    missing_stop_count = 0
    missing_price_count = 0

    for position in positions:
        quantity = max(ZERO, _d(position.get("quantity")))
        if quantity <= ZERO:
            continue

        symbol = str(position.get("symbol") or "")
        stop = _d(position.get("stop_loss_price_usd"))
        if stop <= ZERO:
            missing_stop_count += 1
            continue

        mark = max(ZERO, _d(marks_by_symbol.get(symbol)))
        if mark <= ZERO:
            missing_price_count += 1
            continue

        positions_with_stop += 1
        stop_risk_usd += max(ZERO, mark - stop) * quantity

    heat_pct = (
        ZERO
        if net_equity_usd <= ZERO
        else stop_risk_usd / net_equity_usd * ONE_HUNDRED
    )
    status = "READY"
    if not positions:
        status = "FLAT"
    elif positions_with_stop == 0:
        status = "INSUFFICIENT_STOP_DATA"
    elif missing_stop_count or missing_price_count:
        status = "PARTIAL"

    return {
        "version": "portfolio-heat-evidence-v1",
        "status": status,
        "stop_risk_usd": stop_risk_usd,
        "portfolio_heat_pct": heat_pct,
        "position_count": len(positions),
        "positions_with_stop": positions_with_stop,
        "missing_stop_count": missing_stop_count,
        "missing_price_count": missing_price_count,
        "authority": {
            "observational_only": True,
            "risk_guard_effect": False,
        },
    }


def project_portfolio_heat(
    *,
    current_stop_risk_usd: Decimal,
    approved_notional_usd: Decimal,
    stop_loss_pct: Decimal,
    net_equity_usd: Decimal,
    current_position_quantity: Decimal = ZERO,
    current_position_mark_usd: Decimal = ZERO,
    current_position_stop_loss_usd: Decimal = ZERO,
) -> dict[str, Decimal]:
    mark = max(ZERO, current_position_mark_usd)
    quantity = max(ZERO, current_position_quantity)
    old_stop = max(ZERO, current_position_stop_loss_usd)
    current_position_stop_risk = (
        max(ZERO, mark - old_stop) * quantity
        if mark > ZERO and old_stop > ZERO
        else ZERO
    )

    incremental_quantity = (
        max(ZERO, approved_notional_usd) / mark
        if mark > ZERO
        else ZERO
    )
    projected_stop_price = mark * (
        Decimal("1") - max(ZERO, stop_loss_pct)
    )
    projected_position_stop_risk = (
        max(ZERO, mark - projected_stop_price)
        * (quantity + incremental_quantity)
        if mark > ZERO
        else max(ZERO, approved_notional_usd)
        * max(ZERO, stop_loss_pct)
    )
    incremental_stop_risk = (
        projected_position_stop_risk - current_position_stop_risk
    )
    projected_stop_risk = (
        max(
            ZERO,
            max(ZERO, current_stop_risk_usd)
            - current_position_stop_risk,
        )
        + projected_position_stop_risk
    )
    projected_heat_pct = (
        ZERO
        if net_equity_usd <= ZERO
        else projected_stop_risk / net_equity_usd * ONE_HUNDRED
    )
    return {
        "current_position_stop_risk_usd": current_position_stop_risk,
        "projected_position_stop_risk_usd": projected_position_stop_risk,
        "incremental_stop_risk_usd": incremental_stop_risk,
        "projected_stop_risk_usd": projected_stop_risk,
        "projected_portfolio_heat_pct": projected_heat_pct,
    }


__all__ = ["build_portfolio_heat", "project_portfolio_heat"]
