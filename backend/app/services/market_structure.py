from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

MARKET_STRUCTURE_VERSION = "pivot-cluster-v1"


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if np.isfinite(number) else default


def _strength_label(value: float) -> str:
    if value >= 70.0:
        return "strong"
    if value >= 45.0:
        return "moderate"
    return "weak"


def _reaction_atr(
    frame: pd.DataFrame,
    *,
    index: int,
    price: float,
    kind: str,
    atr: float,
    reaction_bars: int,
) -> float:
    if atr <= 0:
        return 0.0

    future = frame.iloc[
        index + 1 : min(
            len(frame),
            index + 1 + reaction_bars,
        )
    ]
    if future.empty:
        return 0.0

    if kind == "low":
        excursion = (
            float(future["high"].max()) - price
        )
    else:
        excursion = (
            price - float(future["low"].min())
        )

    return max(0.0, excursion / atr)

def extract_confirmed_pivots(
    *,
    frame: pd.DataFrame,
    atr_14: float,
    pivot_radius: int = 2,
    reaction_bars: int = 3,
) -> tuple[list[dict[str, Any]], float]:
    """Return confirmed local pivots used by pivot-cluster-v1.

    The symmetric pivot window only emits a pivot after the configured number
    of later candles exist, so callers never need a second swing detector.
    """

    if pivot_radius < 1:
        raise ValueError("pivot_radius must be positive")
    if reaction_bars < 1:
        raise ValueError("reaction_bars must be positive")
    if frame.empty:
        raise ValueError("frame cannot be empty")

    work = frame.copy().reset_index(drop=True)
    current_price = _safe_float(
        work["close"].iloc[-1]
    )
    if current_price <= 0:
        raise ValueError(
            "current close price must be positive"
        )

    atr = max(_safe_float(atr_14), 0.0)
    tolerance = max(
        atr * 0.35,
        current_price * 0.0005,
    )
    volume_values = (
        work["volume_base"].astype(float)
    )
    median_volume = float(
        volume_values.median()
    )
    if median_volume <= 0:
        median_volume = 1.0

    candidates: list[dict[str, Any]] = []
    last_pivot_index = len(work) - pivot_radius

    for index in range(
        pivot_radius,
        max(pivot_radius, last_pivot_index),
    ):
        start = index - pivot_radius
        end = index + pivot_radius + 1
        window = work.iloc[start:end]
        row = work.iloc[index]

        high = _safe_float(row["high"])
        low = _safe_float(row["low"])
        volume_ratio = max(
            0.0,
            _safe_float(row["volume_base"])
            / median_volume,
        )
        open_time = row["open_time"]

        if high >= float(window["high"].max()):
            candidates.append(
                {
                    "price": high,
                    "kind": "high",
                    "index": index,
                    "open_time": open_time,
                    "volume_ratio": volume_ratio,
                    "reaction_atr": _reaction_atr(
                        work,
                        index=index,
                        price=high,
                        kind="high",
                        atr=atr,
                        reaction_bars=reaction_bars,
                    ),
                }
            )

        if low <= float(window["low"].min()):
            candidates.append(
                {
                    "price": low,
                    "kind": "low",
                    "index": index,
                    "open_time": open_time,
                    "volume_ratio": volume_ratio,
                    "reaction_atr": _reaction_atr(
                        work,
                        index=index,
                        price=low,
                        kind="low",
                        atr=atr,
                        reaction_bars=reaction_bars,
                    ),
                }
            )

    return candidates, tolerance



def _cluster_candidates(
    candidates: list[dict[str, Any]],
    *,
    tolerance: float,
) -> list[list[dict[str, Any]]]:
    clusters: list[list[dict[str, Any]]] = []

    for candidate in sorted(
        candidates,
        key=lambda item: item["price"],
    ):
        matched = None
        for cluster in clusters:
            center = sum(
                item["price"]
                for item in cluster
            ) / len(cluster)
            if abs(candidate["price"] - center) <= tolerance:
                matched = cluster
                break

        if matched is None:
            clusters.append([candidate])
        else:
            matched.append(candidate)

    return clusters


def _level_from_cluster(
    cluster: list[dict[str, Any]],
    *,
    frame_length: int,
    tolerance: float,
    current_price: float,
    interval_minutes: int,
) -> dict[str, Any]:
    price = sum(
        item["price"]
        for item in cluster
    ) / len(cluster)
    indexes = {
        int(item["index"])
        for item in cluster
    }
    touches = len(indexes)
    high_touches = sum(
        1
        for item in cluster
        if item["kind"] == "high"
    )
    low_touches = sum(
        1
        for item in cluster
        if item["kind"] == "low"
    )
    reactions = [
        float(item["reaction_atr"])
        for item in cluster
    ]
    volume_ratios = [
        float(item["volume_ratio"])
        for item in cluster
    ]
    latest = max(
        cluster,
        key=lambda item: int(item["index"]),
    )

    avg_reaction_atr = (
        sum(reactions) / len(reactions)
        if reactions
        else 0.0
    )
    avg_volume_ratio = (
        sum(volume_ratios) / len(volume_ratios)
        if volume_ratios
        else 0.0
    )

    touch_score = min(touches / 4.0, 1.0) * 40.0
    reaction_score = (
        min(avg_reaction_atr / 2.0, 1.0)
        * 25.0
    )
    volume_score = (
        min(
            max(
                (avg_volume_ratio - 0.5) / 1.5,
                0.0,
            ),
            1.0,
        )
        * 15.0
    )
    recency_score = (
        (
            int(latest["index"])
            / max(1, frame_length - 1)
        )
        * 10.0
    )
    role_reversal_score = (
        10.0
        if high_touches > 0 and low_touches > 0
        else 0.0
    )
    strength = min(
        100.0,
        touch_score
        + reaction_score
        + volume_score
        + recency_score
        + role_reversal_score,
    )
    distance_pct = (
        abs(current_price - price)
        / current_price
        * 100.0
        if current_price > 0
        else 0.0
    )

    return {
        "price": float(price),
        "zone_low": float(
            max(0.0, price - tolerance)
        ),
        "zone_high": float(price + tolerance),
        "strength": float(strength),
        "strength_label": _strength_label(strength),
        "touches": int(touches),
        "pivot_high_touches": int(high_touches),
        "pivot_low_touches": int(low_touches),
        "role_reversal": bool(
            high_touches > 0 and low_touches > 0
        ),
        "avg_reaction_atr": float(
            avg_reaction_atr
        ),
        "avg_volume_ratio": float(
            avg_volume_ratio
        ),
        "last_touch_open_time": str(
            latest["open_time"]
        ),
        "distance_pct": float(distance_pct),
        "interval_minutes": int(
            interval_minutes
        ),
        "source": "pivot_cluster",
    }


def _fallback_extreme(
    frame: pd.DataFrame,
    *,
    kind: str,
    tolerance: float,
    current_price: float,
    interval_minutes: int,
) -> dict[str, Any] | None:
    if frame.empty or current_price <= 0:
        return None

    column = "low" if kind == "support" else "high"
    index = (
        frame[column].astype(float).idxmin()
        if kind == "support"
        else frame[column].astype(float).idxmax()
    )
    row = frame.loc[index]
    price = float(row[column])

    if kind == "support" and price > current_price:
        return None
    if kind == "resistance" and price < current_price:
        return None

    distance_pct = (
        abs(current_price - price)
        / current_price
        * 100.0
    )
    return {
        "price": price,
        "zone_low": max(0.0, price - tolerance),
        "zone_high": price + tolerance,
        "strength": 20.0,
        "strength_label": "weak",
        "touches": 1,
        "pivot_high_touches": (
            1 if kind == "resistance" else 0
        ),
        "pivot_low_touches": (
            1 if kind == "support" else 0
        ),
        "role_reversal": False,
        "avg_reaction_atr": 0.0,
        "avg_volume_ratio": 1.0,
        "last_touch_open_time": str(
            row["open_time"]
        ),
        "distance_pct": float(distance_pct),
        "interval_minutes": int(
            interval_minutes
        ),
        "source": "window_extreme",
    }


def compute_market_structure(
    *,
    frame: pd.DataFrame,
    atr_14: float,
    interval_minutes: int,
    pivot_radius: int = 2,
    reaction_bars: int = 3,
    max_levels: int = 5,
) -> dict[str, Any]:
    if pivot_radius < 1:
        raise ValueError("pivot_radius must be positive")
    if reaction_bars < 1:
        raise ValueError("reaction_bars must be positive")
    if max_levels < 1:
        raise ValueError("max_levels must be positive")
    if frame.empty:
        raise ValueError("frame cannot be empty")

    work = frame.copy().reset_index(drop=True)
    current_price = _safe_float(
        work["close"].iloc[-1]
    )
    if current_price <= 0:
        raise ValueError("current close price must be positive")

    atr = max(_safe_float(atr_14), 0.0)
    tolerance = max(
        atr * 0.35,
        current_price * 0.0005,
    )
    volume_values = (
        work["volume_base"].astype(float)
    )
    median_volume = float(
        volume_values.median()
    )
    if median_volume <= 0:
        median_volume = 1.0

    candidates: list[dict[str, Any]] = []
    last_pivot_index = len(work) - pivot_radius

    for index in range(
        pivot_radius,
        max(pivot_radius, last_pivot_index),
    ):
        start = index - pivot_radius
        end = index + pivot_radius + 1
        window = work.iloc[start:end]
        row = work.iloc[index]

        high = _safe_float(row["high"])
        low = _safe_float(row["low"])
        volume_ratio = max(
            0.0,
            _safe_float(row["volume_base"])
            / median_volume,
        )
        open_time = row["open_time"]

        if high >= float(window["high"].max()):
            candidates.append(
                {
                    "price": high,
                    "kind": "high",
                    "index": index,
                    "open_time": open_time,
                    "volume_ratio": volume_ratio,
                    "reaction_atr": _reaction_atr(
                        work,
                        index=index,
                        price=high,
                        kind="high",
                        atr=atr,
                        reaction_bars=reaction_bars,
                    ),
                }
            )

        if low <= float(window["low"].min()):
            candidates.append(
                {
                    "price": low,
                    "kind": "low",
                    "index": index,
                    "open_time": open_time,
                    "volume_ratio": volume_ratio,
                    "reaction_atr": _reaction_atr(
                        work,
                        index=index,
                        price=low,
                        kind="low",
                        atr=atr,
                        reaction_bars=reaction_bars,
                    ),
                }
            )

    clusters = _cluster_candidates(
        candidates,
        tolerance=tolerance,
    )
    levels = [
        _level_from_cluster(
            cluster,
            frame_length=len(work),
            tolerance=tolerance,
            current_price=current_price,
            interval_minutes=interval_minutes,
        )
        for cluster in clusters
    ]

    supports = [
        level
        for level in levels
        if level["price"] <= current_price
    ]
    resistances = [
        level
        for level in levels
        if level["price"] > current_price
    ]

    if not supports:
        fallback = _fallback_extreme(
            work,
            kind="support",
            tolerance=tolerance,
            current_price=current_price,
            interval_minutes=interval_minutes,
        )
        if fallback is not None:
            supports.append(fallback)

    if not resistances:
        fallback = _fallback_extreme(
            work,
            kind="resistance",
            tolerance=tolerance,
            current_price=current_price,
            interval_minutes=interval_minutes,
        )
        if fallback is not None:
            resistances.append(fallback)

    nearest_support = (
        min(
            supports,
            key=lambda item: item["distance_pct"],
        )
        if supports
        else None
    )
    nearest_resistance = (
        min(
            resistances,
            key=lambda item: item["distance_pct"],
        )
        if resistances
        else None
    )

    supports = sorted(
        supports,
        key=lambda item: (
            -float(item["strength"]),
            float(item["distance_pct"]),
        ),
    )[:max_levels]
    resistances = sorted(
        resistances,
        key=lambda item: (
            -float(item["strength"]),
            float(item["distance_pct"]),
        ),
    )[:max_levels]

    return {
        "market_structure_version": (
            MARKET_STRUCTURE_VERSION
        ),
        "support_levels": supports,
        "resistance_levels": resistances,
        "nearest_support": (
            float(nearest_support["price"])
            if nearest_support
            else None
        ),
        "nearest_support_strength": (
            float(nearest_support["strength"])
            if nearest_support
            else None
        ),
        "nearest_support_distance_pct": (
            float(nearest_support["distance_pct"])
            if nearest_support
            else None
        ),
        "nearest_resistance": (
            float(nearest_resistance["price"])
            if nearest_resistance
            else None
        ),
        "nearest_resistance_strength": (
            float(nearest_resistance["strength"])
            if nearest_resistance
            else None
        ),
        "nearest_resistance_distance_pct": (
            float(nearest_resistance["distance_pct"])
            if nearest_resistance
            else None
        ),
    }

def compact_market_structure_levels(
    structure: dict[str, Any],
) -> list[dict[str, Any]]:
    """Persist absolute zones without binding distance to one close price."""
    rows: list[dict[str, Any]] = []
    for key, role in (
        ("support_levels", "support"),
        ("resistance_levels", "resistance"),
    ):
        for raw in structure.get(key) or []:
            if not isinstance(raw, dict):
                continue
            level = {
                name: value
                for name, value in raw.items()
                if name != "distance_pct"
            }
            level["role_at_reference"] = role
            rows.append(level)

    return sorted(
        rows,
        key=lambda item: float(item.get("price") or 0.0),
    )


def rebase_market_structure_levels(
    *,
    levels: list[dict[str, Any]],
    current_price: float,
    max_levels: int = 5,
) -> dict[str, Any]:
    """Reclassify cached absolute zones against the actual decision price."""
    if current_price <= 0:
        raise ValueError("current_price must be positive")
    if max_levels < 1:
        raise ValueError("max_levels must be positive")

    supports: list[dict[str, Any]] = []
    resistances: list[dict[str, Any]] = []

    for raw in levels:
        if not isinstance(raw, dict):
            continue
        price = _safe_float(raw.get("price"))
        if price <= 0:
            continue

        distance_pct = (
            abs(current_price - price)
            / current_price
            * 100.0
        )
        level = {
            **raw,
            "distance_pct": float(distance_pct),
        }
        if price <= current_price:
            supports.append(level)
        else:
            resistances.append(level)

    nearest_support = (
        min(
            supports,
            key=lambda item: float(item["distance_pct"]),
        )
        if supports
        else None
    )
    nearest_resistance = (
        min(
            resistances,
            key=lambda item: float(item["distance_pct"]),
        )
        if resistances
        else None
    )

    supports = sorted(
        supports,
        key=lambda item: (
            -_safe_float(item.get("strength")),
            _safe_float(item.get("distance_pct")),
        ),
    )[:max_levels]
    resistances = sorted(
        resistances,
        key=lambda item: (
            -_safe_float(item.get("strength")),
            _safe_float(item.get("distance_pct")),
        ),
    )[:max_levels]

    return {
        "support_levels": supports,
        "resistance_levels": resistances,
        "nearest_support": (
            float(nearest_support["price"])
            if nearest_support
            else None
        ),
        "nearest_support_strength": (
            _safe_float(nearest_support.get("strength"))
            if nearest_support
            else None
        ),
        "nearest_support_distance_pct": (
            float(nearest_support["distance_pct"])
            if nearest_support
            else None
        ),
        "nearest_resistance": (
            float(nearest_resistance["price"])
            if nearest_resistance
            else None
        ),
        "nearest_resistance_strength": (
            _safe_float(nearest_resistance.get("strength"))
            if nearest_resistance
            else None
        ),
        "nearest_resistance_distance_pct": (
            float(nearest_resistance["distance_pct"])
            if nearest_resistance
            else None
        ),
    }

