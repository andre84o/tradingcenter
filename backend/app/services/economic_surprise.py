from __future__ import annotations

from typing import Any


ECONOMIC_SURPRISE_VERSION = "economic-surprise-v1"
_EPSILON = 1e-12


def _metric(value: float | None) -> str | None:
    if value is None:
        return None
    return f"{value:.8f}"


def build_economic_surprise(
    *,
    actual: float | None,
    forecast: float | None,
    previous: float | None = None,
) -> dict[str, Any]:
    """Normalize actual-vs-consensus magnitude without inventing direction."""

    if actual is None or forecast is None:
        return {
            "version": ECONOMIC_SURPRISE_VERSION,
            "status": "UNAVAILABLE",
            "actual_value": _metric(actual),
            "forecast_value": _metric(forecast),
            "previous_value": _metric(previous),
            "signed_surprise": None,
            "surprise_magnitude": None,
            "normalization_scale": None,
            "directional_market_impact": "NOT_INFERRED",
        }

    scale_candidates = [abs(forecast)]
    if previous is not None:
        scale_candidates.append(abs(previous))
    scale = max(scale_candidates)

    if scale <= _EPSILON:
        return {
            "version": ECONOMIC_SURPRISE_VERSION,
            "status": "ZERO_BASELINE",
            "actual_value": _metric(actual),
            "forecast_value": _metric(forecast),
            "previous_value": _metric(previous),
            "signed_surprise": None,
            "surprise_magnitude": None,
            "normalization_scale": _metric(scale),
            "directional_market_impact": "NOT_INFERRED",
        }

    signed = (actual - forecast) / scale
    magnitude = min(1.0, abs(signed))
    return {
        "version": ECONOMIC_SURPRISE_VERSION,
        "status": "READY",
        "actual_value": _metric(actual),
        "forecast_value": _metric(forecast),
        "previous_value": _metric(previous),
        "signed_surprise": _metric(signed),
        "surprise_magnitude": _metric(magnitude),
        "normalization_scale": _metric(scale),
        "normalization_method": "relative_consensus_delta_v1",
        "directional_market_impact": "NOT_INFERRED",
    }


__all__ = [
    "ECONOMIC_SURPRISE_VERSION",
    "build_economic_surprise",
]
