from __future__ import annotations

from decimal import Decimal
from typing import Any


CHAMPION_HEALTH_VERSION = "champion-health-trading-only-v2"
DEFAULT_MIN_SAMPLE_SIZE = 10
DEFAULT_RECENT_WINDOW = 20


def _d(value: Any) -> Decimal | None:
    try:
        if value is None:
            return None
        return Decimal(str(value))
    except Exception:
        return None


def _mean(values: list[Decimal]) -> Decimal | None:
    if not values:
        return None
    return sum(values, Decimal("0")) / Decimal(len(values))


def _metric(value: Decimal | None) -> str | None:
    return None if value is None else str(value.quantize(Decimal("0.00000001")))


def _max_consecutive_losses(rows: list[dict[str, Any]]) -> int:
    longest = 0
    current = 0
    for row in rows:
        if str(row.get("outcome") or "").lower() == "loss":
            current += 1
            longest = max(longest, current)
        else:
            current = 0
    return longest


def evaluate_champion_health(
    *,
    strategy_version_id: str | None,
    outcomes: list[dict[str, Any]],
    min_sample_size: int = DEFAULT_MIN_SAMPLE_SIZE,
    recent_window: int = DEFAULT_RECENT_WINDOW,
) -> dict[str, Any]:
    rows = [dict(row) for row in outcomes if isinstance(row, dict)]
    recent = rows[-max(1, recent_window):]
    prior = rows[:-max(1, recent_window)]

    net_returns = [
        value for row in recent
        if (value := _d(row.get("net_return_pct"))) is not None
    ]
    excess_returns = [
        value for row in recent
        if (value := _d(row.get("excess_return_pct"))) is not None
    ]
    trade_pnl = [
        value for row in recent
        if (value := _d(row.get("net_trade_pnl_usd"))) is not None
    ]
    # Preserve AI-inclusive accounting as an informational system metric.
    platform_economic_pnl = [
        value for row in recent
        if (value := _d(row.get("economic_pnl_after_entry_ai_cost_usd")))
        is not None
    ]
    prior_returns = [
        value for row in prior
        if (value := _d(row.get("net_return_pct"))) is not None
    ]

    recent_mean = _mean(net_returns)
    prior_mean = _mean(prior_returns)
    excess_mean = _mean(excess_returns)
    trade_total = (
        sum(trade_pnl, Decimal("0")) if trade_pnl else None
    )
    platform_economic_total = (
        sum(platform_economic_pnl, Decimal("0"))
        if platform_economic_pnl else None
    )
    positive_rate = (
        Decimal(sum(1 for value in net_returns if value > 0))
        / Decimal(len(net_returns))
        if net_returns else None
    )
    deterioration = (
        recent_mean - prior_mean
        if recent_mean is not None and prior_mean is not None
        else None
    )
    max_losses = _max_consecutive_losses(recent)

    reasons: list[str] = []
    if len(rows) < min_sample_size:
        status = "INSUFFICIENT_EVIDENCE"
        reasons.append("minimum_forward_sample_not_reached")
    else:
        negative_return = recent_mean is not None and recent_mean <= 0
        negative_trade_pnl = (
            trade_total is not None and trade_total < 0
        )
        negative_excess = excess_mean is not None and excess_mean <= 0
        clear_deterioration = (
            deterioration is not None and deterioration < 0
        )
        severe_loss_run = max_losses >= 5

        if negative_return:
            reasons.append("recent_mean_net_return_non_positive")
        if negative_trade_pnl:
            reasons.append("recent_trade_pnl_negative")
        if negative_excess:
            reasons.append("recent_mean_excess_return_non_positive")
        if clear_deterioration:
            reasons.append("recent_return_below_prior_window")
        if severe_loss_run:
            reasons.append("five_or_more_consecutive_losses")

        severe_votes = sum(
            int(flag)
            for flag in (
                negative_return,
                negative_trade_pnl,
                negative_excess,
                severe_loss_run,
            )
        )
        warning_votes = severe_votes + int(clear_deterioration)
        if severe_votes >= 2 or severe_loss_run:
            status = "DEGRADED"
        elif warning_votes >= 1:
            status = "WATCH"
        else:
            status = "HEALTHY"
            reasons.append("forward_metrics_stable")

    return {
        "version": CHAMPION_HEALTH_VERSION,
        "strategy_version_id": strategy_version_id,
        "status": status,
        "sample_size": len(rows),
        "recent_sample_size": len(recent),
        "prior_sample_size": len(prior),
        "min_sample_size": min_sample_size,
        "recent_window": recent_window,
        "metrics": {
            "recent_mean_net_return_pct": _metric(recent_mean),
            "prior_mean_net_return_pct": _metric(prior_mean),
            "recent_vs_prior_return_delta_pct": _metric(deterioration),
            "recent_mean_excess_return_pct": _metric(excess_mean),
            "recent_trade_pnl_usd": _metric(trade_total),
            "recent_economic_pnl_after_ai_cost_usd": _metric(
                platform_economic_total
            ),
            "recent_positive_return_rate": _metric(positive_rate),
            "max_consecutive_losses": max_losses,
        },
        "reasons": reasons,
        "authority": {
            "observational_only": True,
            "automatic_rollback": False,
            "execution_halt": False,
            "risk_guard_mutation": False,
            "paper_mutation": False,
            "promotion": False,
            "live_execution": False,
        },
    }


__all__ = [
    "CHAMPION_HEALTH_VERSION",
    "DEFAULT_MIN_SAMPLE_SIZE",
    "DEFAULT_RECENT_WINDOW",
    "evaluate_champion_health",
]
