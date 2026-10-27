"""SMA 200 in Quant (owner decision 2026-10-27).

New strategy versions use SMA 200 instead of EMA 200; EMA 200 stays in the
snapshot so every existing, frozen strategy and its evidence are unchanged.
The snapshot and the research fast path compute it with the same code.
"""
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from app.services.quant import (
    QUANT_RESEARCH_FEATURE_WARMUPS,
    compute_quant_snapshot,
    quant_research_feature_series,
)
from app.services.research_rules import SUPPORTED_FEATURES

START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def candles(count):
    rows = []
    for index in range(count):
        close = 100.0 + index * 0.5 + (index % 5)
        rows.append({
            "open_time": START + timedelta(days=index), "open": close - 1,
            "high": close + 2, "low": close - 2, "close": close, "vwap": close,
            "volume_base": 10.0, "trade_count": 5,
        })
    return rows


def snapshot(rows):
    return compute_quant_snapshot(
        exchange="kraken", symbol="BTC/USD", interval_minutes=1440,
        candles=rows, order_book_imbalance=0.0, min_candles=40,
        as_of=rows[-1]["open_time"] + timedelta(days=2),
    )


def test_snapshot_has_sma_200_next_to_an_unchanged_ema_200():
    rows = candles(260)
    result = snapshot(rows)
    closes = pd.Series([row["close"] for row in rows], dtype=float)
    expected = float(closes.rolling(window=200, min_periods=200).mean().iloc[-1])
    assert result["sma_200"] == expected
    assert result["sma_200"] == pytest.approx(float(closes.tail(200).mean()))
    assert result["sma_200_distance_pct"] == (closes.iloc[-1] - expected) / expected * 100.0
    assert result["sma_200_warmup_complete"] is True
    assert result["ema_200"] == float(closes.ewm(span=200, adjust=False).mean().iloc[-1])


def test_before_200_bars_sma_200_is_missing_not_guessed():
    result = snapshot(candles(150))
    assert result["sma_200"] is None
    assert result["sma_200_distance_pct"] is None
    assert result["sma_200_warmup_complete"] is False


def test_fast_path_equals_the_snapshot_at_every_point():
    rows = candles(230)
    series = quant_research_feature_series(rows, "sma_200_distance_pct")
    assert series[:199] == [None] * 199
    for end in (200, 215, 230):
        assert series[end - 1] == snapshot(rows[:end])["sma_200_distance_pct"]
    assert QUANT_RESEARCH_FEATURE_WARMUPS["sma_200"] == 200


def test_rules_accept_the_sma_200_features():
    assert {"sma_200", "sma_200_distance_pct", "sma_200_warmup_complete"} <= SUPPORTED_FEATURES
    assert {"ema_200", "ema_200_distance_pct", "ema_200_warmup_complete"} <= SUPPORTED_FEATURES
