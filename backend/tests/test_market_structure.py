from datetime import datetime, timedelta, timezone

import pandas as pd

from app.services.market_structure import (
    compute_market_structure,
    extract_confirmed_pivots,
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


def test_market_structure_reused_pivots_match_direct_result() -> None:
    frame = _oscillating_frame()
    pivots, tolerance = extract_confirmed_pivots(
        frame=frame,
        atr_14=2.0,
    )

    direct = compute_market_structure(
        frame=frame,
        atr_14=2.0,
        interval_minutes=15,
    )
    reused = compute_market_structure(
        frame=frame,
        atr_14=2.0,
        interval_minutes=15,
        confirmed_pivots=pivots,
        pivot_tolerance=tolerance,
    )

    assert reused == direct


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

def test_compact_levels_drop_distance_and_rebase_to_decision_price() -> None:
    from app.services.market_structure import (
        compact_market_structure_levels,
        rebase_market_structure_levels,
    )

    compact = compact_market_structure_levels(
        {
            "support_levels": [
                {
                    "price": 99.0,
                    "strength": 80.0,
                    "distance_pct": 1.0,
                    "touches": 3,
                }
            ],
            "resistance_levels": [
                {
                    "price": 101.0,
                    "strength": 75.0,
                    "distance_pct": 1.0,
                    "touches": 2,
                }
            ],
        }
    )

    assert all(
        "distance_pct" not in level
        for level in compact
    )
    assert {
        level["role_at_reference"]
        for level in compact
    } == {"support", "resistance"}

    rebased = rebase_market_structure_levels(
        levels=compact,
        current_price=100.5,
    )

    assert rebased["nearest_support"] == 99.0
    assert rebased["nearest_resistance"] == 101.0
    assert abs(
        rebased["nearest_resistance_distance_pct"]
        - ((101.0 - 100.5) / 100.5 * 100.0)
    ) < 1e-9


def test_rebase_reclassifies_old_resistance_below_current_price() -> None:
    from app.services.market_structure import (
        rebase_market_structure_levels,
    )

    rebased = rebase_market_structure_levels(
        levels=[
            {
                "price": 100.0,
                "strength": 90.0,
                "role_at_reference": "resistance",
            }
        ],
        current_price=101.0,
    )

    assert rebased["nearest_resistance"] is None
    assert rebased["nearest_support"] == 100.0

