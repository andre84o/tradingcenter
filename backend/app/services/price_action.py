from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from app.services.market_structure import extract_confirmed_pivots


def _finite(value: Any, default: float = 0.0) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if np.isfinite(parsed) else default


def _direction(open_price: float, close_price: float) -> str:
    if close_price > open_price:
        return "bullish"
    if close_price < open_price:
        return "bearish"
    return "neutral"


def _latest_run(directions: list[str]) -> int:
    if not directions:
        return 0
    latest = directions[-1]
    count = 0
    for value in reversed(directions):
        if value != latest:
            break
        count += 1
    return count


def _body_sequence_state(values: list[float]) -> str:
    if len(values) < 3:
        return "unknown"
    tail = values[-3:]
    if tail[0] < tail[1] < tail[2]:
        return "growing"
    if tail[0] > tail[1] > tail[2]:
        return "shrinking"
    if tail[0] == tail[1] == tail[2]:
        return "flat"
    return "mixed"


def _compare_pivots(
    pivots: list[dict[str, Any]],
    *,
    kind: str,
    tolerance: float,
) -> dict[str, Any]:
    values = [
        item
        for item in pivots
        if item.get("kind") == kind
    ]
    if not values:
        return {
            "latest": None,
            "previous": None,
            "higher": None,
            "lower": None,
            "equal": None,
        }

    latest = values[-1]
    if len(values) < 2:
        return {
            "latest": float(latest["price"]),
            "previous": None,
            "higher": None,
            "lower": None,
            "equal": None,
        }

    previous = values[-2]
    latest_price = float(latest["price"])
    previous_price = float(previous["price"])
    delta = latest_price - previous_price
    equal = abs(delta) <= tolerance

    return {
        "latest": latest_price,
        "previous": previous_price,
        "higher": bool(delta > tolerance),
        "lower": bool(delta < -tolerance),
        "equal": bool(equal),
    }


def compute_price_action_features(
    *,
    frame: pd.DataFrame,
    atr_14: float,
    atr_series: pd.Series,
    pivot_radius: int = 2,
    confirmed_pivots: list[dict[str, Any]] | None = None,
    pivot_tolerance: float | None = None,
) -> dict[str, Any]:
    """Compute deterministic closed-candle price-action features.

    Pivot relationships reuse the exact confirmed-pivot detector used by
    pivot-cluster-v1 market structure. No second swing algorithm exists here.
    """

    if frame.empty:
        raise ValueError("frame cannot be empty")

    work = frame.copy().reset_index(drop=True)
    for column in ("open", "high", "low", "close"):
        if column not in work:
            raise ValueError(
                f"price-action frame is missing {column}"
            )
        work[column] = pd.to_numeric(
            work[column],
            errors="coerce",
        )
    if work[["open", "high", "low", "close"]].isna().any().any():
        raise ValueError(
            "price-action frame contains invalid OHLC values"
        )

    latest = work.iloc[-1]
    open_price = float(latest["open"])
    high_price = float(latest["high"])
    low_price = float(latest["low"])
    close_price = float(latest["close"])
    candle_range = max(0.0, high_price - low_price)
    candle_body = abs(close_price - open_price)
    price_base = open_price if open_price > 0 else close_price

    body_pct = (
        candle_body / price_base * 100.0
        if price_base > 0
        else 0.0
    )
    range_pct = (
        candle_range / price_base * 100.0
        if price_base > 0
        else 0.0
    )
    body_to_range = (
        candle_body / candle_range
        if candle_range > 0
        else 0.0
    )

    opens = work["open"].to_numpy(dtype=float)
    closes = work["close"].to_numpy(dtype=float)
    directions = np.where(
        closes > opens,
        "bullish",
        np.where(
            closes < opens,
            "bearish",
            "neutral",
        ),
    ).tolist()
    body_sizes = np.abs(
        closes - opens
    ).tolist()

    if confirmed_pivots is None:
        pivots, tolerance = extract_confirmed_pivots(
            frame=work,
            atr_14=atr_14,
            pivot_radius=pivot_radius,
        )
    else:
        pivots = confirmed_pivots
        tolerance = (
            float(pivot_tolerance)
            if pivot_tolerance is not None
            else max(
                max(_finite(atr_14), 0.0) * 0.35,
                close_price * 0.0005,
            )
        )
    high_state = _compare_pivots(
        pivots,
        kind="high",
        tolerance=tolerance,
    )
    low_state = _compare_pivots(
        pivots,
        kind="low",
        tolerance=tolerance,
    )

    higher_high = high_state["higher"]
    lower_high = high_state["lower"]
    higher_low = low_state["higher"]
    lower_low = low_state["lower"]
    equal_highs = high_state["equal"]
    equal_lows = low_state["equal"]

    if higher_high is True and higher_low is True:
        structure_direction = "uptrend"
    elif lower_high is True and lower_low is True:
        structure_direction = "downtrend"
    elif equal_highs is True and equal_lows is True:
        structure_direction = "range"
    elif (
        high_state["previous"] is None
        or low_state["previous"] is None
    ):
        structure_direction = "unknown"
    else:
        structure_direction = "mixed"

    atr_values = pd.to_numeric(
        atr_series,
        errors="coerce",
    ).dropna()
    current_atr = _finite(atr_14)
    prior_atr = atr_values.iloc[-6:-1]
    prior_atr_mean = (
        float(prior_atr.mean())
        if len(prior_atr) > 0
        else None
    )
    atr_ratio = (
        current_atr / prior_atr_mean
        if (
            prior_atr_mean is not None
            and prior_atr_mean > 0
        )
        else None
    )
    atr_contraction = (
        current_atr < prior_atr_mean
        if prior_atr_mean is not None
        else None
    )
    atr_expansion = (
        current_atr > prior_atr_mean
        if prior_atr_mean is not None
        else None
    )

    return {
        "candle_open": open_price,
        "candle_high": high_price,
        "candle_low": low_price,
        "candle_close": close_price,
        "candle_body_size": candle_body,
        "candle_body_pct": body_pct,
        "candle_range": candle_range,
        "candle_range_pct": range_pct,
        "body_to_range_ratio": body_to_range,
        "doji_ratio": body_to_range,
        "candle_color": directions[-1],
        "candle_direction": directions[-1],
        "consecutive_color_count": _latest_run(directions),
        "consecutive_direction_count": _latest_run(directions),
        "consecutive_candle_size": _body_sequence_state(
            body_sizes
        ),
        "swing_high": high_state["latest"],
        "previous_swing_high": high_state["previous"],
        "swing_low": low_state["latest"],
        "previous_swing_low": low_state["previous"],
        "higher_high": higher_high,
        "higher_low": higher_low,
        "lower_high": lower_high,
        "lower_low": lower_low,
        "equal_highs": equal_highs,
        "equal_lows": equal_lows,
        "structure_direction": structure_direction,
        "trend_direction": structure_direction,
        "market_structure": structure_direction,
        "pivot_tolerance": float(tolerance),
        "atr_contraction": atr_contraction,
        "atr_expansion": atr_expansion,
        "atr_contraction_ratio": atr_ratio,
    }
