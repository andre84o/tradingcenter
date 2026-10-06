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


def test_price_action_detects_bullish_fair_value_gap() -> None:
    frame = _wave_frame().tail(3).reset_index(drop=True)
    frame.loc[0, "high"] = 100.0
    frame.loc[0, "low"] = 98.0
    frame.loc[1, "high"] = 104.0
    frame.loc[1, "low"] = 101.0
    frame.loc[2, "open"] = 103.0
    frame.loc[2, "high"] = 105.0
    frame.loc[2, "low"] = 102.0
    frame.loc[2, "close"] = 104.0

    result = compute_price_action_features(
        frame=frame,
        atr_14=2.0,
        atr_series=pd.Series([2.0, 2.0, 2.0]),
        confirmed_pivots=[],
        pivot_tolerance=0.5,
    )

    assert result["fair_value_gap"] == "bullish"


def test_price_action_detects_liquidity_sweep_reclaim() -> None:
    frame = _wave_frame()
    last = len(frame) - 1
    frame.loc[last, "low"] = 97.5
    frame.loc[last, "close"] = 99.5
    pivots = [
        {
            "kind": "low",
            "price": 98.0,
            "index": 5,
        }
    ]

    result = compute_price_action_features(
        frame=frame,
        atr_14=2.0,
        atr_series=pd.Series([2.0] * len(frame)),
        confirmed_pivots=pivots,
        pivot_tolerance=0.5,
    )

    assert result["liquidity_sweep_reclaim"] is True
    assert result["liquidity_sweep_low"] == 97.5


def test_price_action_detects_breakout_retest_confirmation() -> None:
    frame = _wave_frame()
    prior = len(frame) - 2
    last = len(frame) - 1
    frame.loc[prior, "close"] = 101.0
    frame.loc[last, "low"] = 99.8
    frame.loc[last, "close"] = 101.5
    pivots = [
        {
            "kind": "high",
            "price": 100.0,
            "index": 5,
        }
    ]

    result = compute_price_action_features(
        frame=frame,
        atr_14=2.0,
        atr_series=pd.Series([2.0] * len(frame)),
        confirmed_pivots=pivots,
        pivot_tolerance=0.5,
    )

    assert result["breakout_retest_confirmation"] is True
    assert result["breakout_retest_level"] == 100.0


def test_price_action_detects_bullish_rsi_divergence() -> None:
    frame = _wave_frame()
    pivots = [
        {
            "kind": "low",
            "price": 100.0,
            "index": 2,
        },
        {
            "kind": "low",
            "price": 98.0,
            "index": 7,
        },
    ]
    rsi_series = pd.Series(
        [50.0] * len(frame)
    )
    rsi_series.iloc[2] = 30.0
    rsi_series.iloc[7] = 40.0

    result = compute_price_action_features(
        frame=frame,
        atr_14=2.0,
        atr_series=pd.Series([2.0] * len(frame)),
        rsi_series=rsi_series,
        confirmed_pivots=pivots,
        pivot_tolerance=0.5,
    )

    assert result["rsi_divergence"] == "bullish"


def test_price_action_detects_bullish_market_structure_shift_sequence() -> None:
    frame = _wave_frame()
    frame.loc[6, "close"] = 106.0
    frame.loc[len(frame) - 1, "close"] = 108.0
    pivots = [
        {
            "kind": "high",
            "price": 110.0,
            "index": 2,
        },
        {
            "kind": "low",
            "price": 95.0,
            "index": 4,
        },
        {
            "kind": "high",
            "price": 105.0,
            "index": 5,
        },
        {
            "kind": "low",
            "price": 99.0,
            "index": 8,
        },
    ]

    result = compute_price_action_features(
        frame=frame,
        atr_14=2.0,
        atr_series=pd.Series([2.0] * len(frame)),
        confirmed_pivots=pivots,
        pivot_tolerance=0.5,
    )

    assert result["market_structure_shift_bullish"] is True
    assert result["market_structure_shift_break_level"] == 105.0
    assert result["market_structure_shift_higher_low"] == 99.0


def test_price_action_detects_bearish_liquidity_sweep_rejection() -> None:
    frame = _wave_frame()
    last = len(frame) - 1
    frame.loc[last, "high"] = 102.5
    frame.loc[last, "close"] = 99.0
    pivots = [
        {
            "kind": "high",
            "price": 100.0,
            "index": 5,
        }
    ]

    result = compute_price_action_features(
        frame=frame,
        atr_14=2.0,
        atr_series=pd.Series([2.0] * len(frame)),
        confirmed_pivots=pivots,
        pivot_tolerance=0.5,
    )

    assert result["liquidity_sweep_rejection"] is True
    assert result["liquidity_sweep_high"] == 102.5


def test_price_action_detects_bearish_market_structure_shift_sequence() -> None:
    frame = _wave_frame()
    frame.loc[6, "close"] = 94.0
    frame.loc[len(frame) - 1, "close"] = 92.0
    pivots = [
        {
            "kind": "low",
            "price": 90.0,
            "index": 2,
        },
        {
            "kind": "high",
            "price": 110.0,
            "index": 4,
        },
        {
            "kind": "low",
            "price": 95.0,
            "index": 5,
        },
        {
            "kind": "high",
            "price": 105.0,
            "index": 8,
        },
    ]

    result = compute_price_action_features(
        frame=frame,
        atr_14=2.0,
        atr_series=pd.Series([2.0] * len(frame)),
        confirmed_pivots=pivots,
        pivot_tolerance=0.5,
    )

    assert result["market_structure_shift_bearish"] is True
    assert result["market_structure_shift_bearish_break_level"] == 95.0
    assert result["market_structure_shift_lower_high"] == 105.0
