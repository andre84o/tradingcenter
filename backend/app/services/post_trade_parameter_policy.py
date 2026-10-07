from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from app.services.strategy_parameter_registry import (
    parameter_sweep_policy as registry_parameter_sweep_policy,
)


FEATURE_PARAMETER_MAP: dict[str, str] = {
    "entry_strategy_score": "entry_threshold",
    "entry_confidence": "min_confidence",
    "trend_pullback_htf_240m": (
        "trend_pullback.min_higher_timeframe_score"
    ),
    "trend_pullback_htf_1440m": (
        "trend_pullback.min_higher_timeframe_score"
    ),
    "support_15m_strength": "trend_pullback.min_support_strength",
    "support_60m_strength": "trend_pullback.min_support_strength",
    "support_15m_distance_pct": (
        "trend_pullback.max_support_distance_pct"
    ),
    "support_60m_distance_pct": (
        "trend_pullback.max_support_distance_pct"
    ),
    "resistance_room_5m_pct": (
        "trend_pullback.min_room_to_resistance_pct"
    ),
    "resistance_room_15m_pct": (
        "trend_pullback.min_room_to_resistance_pct"
    ),
    "bounce_confirmation_count": (
        "trend_pullback.min_total_bounce_confirmations"
    ),
}


PARAMETER_SWEEP_POLICY: dict[str, dict[str, Any]] = {
    parameter: policy
    for parameter in (
        "entry_threshold",
        "min_confidence",
        "trend_pullback.min_support_strength",
    )
    if (policy := registry_parameter_sweep_policy(parameter)) is not None
}


def decimal_parameter_value(
    genome: dict[str, Any],
    parameter: str,
) -> Decimal | None:
    current: Any = genome
    for key in parameter.split("."):
        if not isinstance(current, dict) or key not in current:
            return None
        current = current[key]

    if current is None or isinstance(current, bool):
        return None
    try:
        value = Decimal(str(current))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return value if value.is_finite() else None


def mapped_parameter_for_feature(
    *,
    feature: str,
    genome: dict[str, Any],
) -> str | None:
    parameter = FEATURE_PARAMETER_MAP.get(feature)
    if parameter is None:
        return None
    if parameter not in PARAMETER_SWEEP_POLICY:
        return None
    if decimal_parameter_value(genome, parameter) is None:
        return None
    return parameter


def parameter_sweep_policy(
    parameter: str,
) -> dict[str, Any] | None:
    policy = registry_parameter_sweep_policy(parameter)
    return dict(policy) if policy is not None else None
