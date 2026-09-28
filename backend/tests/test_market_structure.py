from datetime import datetime, timedelta, timezone

import pandas as pd

from app.services.market_structure import (
    compute_market_structure,
)


def _oscillating_frame(repeats: int = 7) -> pd.DataFrame:
    prices = [100, 97, 95, 98, 102, 105, 102, 98]
    rows = []
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)

    for index in range(repeats * len(prices)):
        price = float(prices[index % len(prices)])
        extreme = price in (95.0, 105.0)
        rows.append(
            {
                "open_time": (
                    start + timedelta(minutes=index)
                ).isoformat(),
                "open": price,
                "high": price + 0.2,
                "low": price - 0.2,
                "close": price,
                "vwap": price,
                "volume_base": 30 if extreme else 10,
            }
        )

    rows.append(
        {
            "open_time": (
                start + timedelta(minutes=len(rows))
            ).isoformat(),
            "open": 100.0,
            "high": 100.2,
            "low": 99.8,
            "close": 100.0,
            "vwap": 100.0,
            "volume_base": 10,
        }
    )
    return pd.DataFrame(rows)


def test_market_structure_scores_repeated_levels() -> None:
    result = compute_market_structure(
        frame=_oscillating_frame(),
        atr_14=2.0,
        interval_minutes=1,
    )

    support = min(
        result["support_levels"],
        key=lambda item: abs(item["price"] - 94.8),
    )
    resistance = min(
        result["resistance_levels"],
        key=lambda item: abs(item["price"] - 105.2),
    )

    assert support["touches"] >= 5
    assert resistance["touches"] >= 5
    assert support["strength"] >= 70
    assert resistance["strength"] >= 70
    assert support["strength_label"] == "strong"
    assert resistance["strength_label"] == "strong"


def test_market_structure_exposes_nearest_distances() -> None:
    result = compute_market_structure(
        frame=_oscillating_frame(),
        atr_14=2.0,
        interval_minutes=15,
    )

    assert result["nearest_support"] < 100
    assert result["nearest_resistance"] > 100
    assert result["nearest_support_distance_pct"] > 0
    assert result["nearest_resistance_distance_pct"] > 0


def test_market_structure_uses_weak_fallback_extreme() -> None:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    frame = pd.DataFrame(
        [
            {
                "open_time": (
                    start + timedelta(minutes=index)
                ).isoformat(),
                "open": 100 + index,
                "high": 101 + index,
                "low": 99 + index,
                "close": 100.5 + index,
                "vwap": 100.5 + index,
                "volume_base": 10,
            }
            for index in range(12)
        ]
    )

    result = compute_market_structure(
        frame=frame,
        atr_14=1.5,
        interval_minutes=1,
    )

    assert result["support_levels"]
    assert result["support_levels"][-1][
        "strength_label"
    ] in {"weak", "moderate", "strong"}
    assert result["market_structure_version"] == (
        "pivot-cluster-v1"
    )
