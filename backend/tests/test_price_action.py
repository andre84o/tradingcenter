from datetime import datetime, timedelta, timezone

import pandas as pd

from app.services.market_structure import extract_confirmed_pivots
from app.services.price_action import (
    compute_price_action_features,
)


def _wave_frame() -> pd.DataFrame:
    bases = [
        100, 102, 106, 103, 99, 104,
        110, 106, 102, 105, 108, 106,
    ]
    start = datetime(
        2026, 1, 1, tzinfo=timezone.utc
    )
    rows = []
    for index, base in enumerate(bases):
        open_price = float(base) - 0.2
        close_price = float(base) + 0.2
        rows.append(
            {
                "open_time": (
                    start
                    + timedelta(minutes=index)
                ).isoformat(),
                "open": open_price,
                "high": float(base) + 1.0,
                "low": float(base) - 1.0,
                "close": close_price,
                "vwap": float(base),
                "volume_base": 100 + index,
            }
        )
    return pd.DataFrame(rows)


def test_price_action_reuses_confirmed_pivots_for_hh_hl() -> None:
    frame = _wave_frame()
    atr_series = pd.Series(
        [2.0] * len(frame)
    )

    result = compute_price_action_features(
        frame=frame,
        atr_14=2.0,
        atr_series=atr_series,
    )

    assert result["swing_high"] == 111.0
    assert result["previous_swing_high"] == 107.0
    assert result["higher_high"] is True
    assert result["swing_low"] == 101.0
    assert result["previous_swing_low"] == 98.0
    assert result["higher_low"] is True
    assert result["structure_direction"] == "uptrend"


def test_price_action_reused_pivots_match_direct_result() -> None:
    frame = _wave_frame()
    atr_series = pd.Series([2.0] * len(frame))
    pivots, tolerance = extract_confirmed_pivots(
        frame=frame,
        atr_14=2.0,
    )

    direct = compute_price_action_features(
        frame=frame,
        atr_14=2.0,
        atr_series=atr_series,
    )
    reused = compute_price_action_features(
        frame=frame,
        atr_14=2.0,
        atr_series=atr_series,
        confirmed_pivots=pivots,
        pivot_tolerance=tolerance,
    )

    assert reused == direct


def test_price_action_candle_geometry_and_direction_run() -> None:
    frame = _wave_frame()
    frame.loc[len(frame) - 3 :, "open"] = [
        105.0,
        106.0,
        107.0,
    ]
    frame.loc[len(frame) - 3 :, "close"] = [
        105.2,
        106.4,
        107.8,
    ]
    frame.loc[len(frame) - 3 :, "high"] = [
        106.0,
        107.0,
        109.0,
    ]
    frame.loc[len(frame) - 3 :, "low"] = [
        104.5,
        105.5,
        106.5,
    ]

    result = compute_price_action_features(
        frame=frame,
        atr_14=2.0,
        atr_series=pd.Series(
            [3.0] * 7
            + [2.8, 2.6, 2.4, 2.2, 2.0]
        ),
    )

    assert result["candle_color"] == "bullish"
    assert result["consecutive_color_count"] >= 3
    assert result["consecutive_candle_size"] == "growing"
    assert result["candle_body_size"] > 0
    assert 0 <= result["doji_ratio"] <= 1
    assert result["atr_contraction"] is True
    assert result["atr_contraction_ratio"] < 1
