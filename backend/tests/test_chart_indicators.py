"""The dashboard chart's strategy indicators come from Quant's own code.

``quant.chart_indicator_series`` and ``agent_replay.chart_indicators``: the
"Marknad & utförda affärer" chart shows EMA 20/50, SMA 200 (the owner's
choice over EMA 200, 2026-10-27), RSI 14, ADX 14 and ATR 14 exactly as the
rules read them, warm-up hidden.
"""
from datetime import datetime, timedelta, timezone

import pandas as pd

from app.services.agent_replay import build_live_replay, candles_from, chart_indicators
from app.services.quant import (
    CHART_INDICATOR_WARMUPS,
    _adx_14_series,
    _atr_14_series,
    _rsi_14_series,
    chart_indicator_series,
)

START = datetime(2026, 10, 1, tzinfo=timezone.utc)


def candles(count=300):
    rows = []
    price = 100.0
    for index in range(count):
        price *= 1.002 if index % 7 else 0.99
        rows.append({
            "open_time": START + timedelta(hours=index),
            "open": price * 0.999, "high": price * 1.004, "low": price * 0.995,
            "close": price, "volume_base": 10, "trade_count": 3, "source_kind": "test",
        })
    return rows


def test_values_equal_the_quant_snapshot_code_and_warmups_are_hidden():
    rows = candles()
    series = chart_indicator_series([{**row, "vwap": row["close"]} for row in rows])
    close = pd.Series([row["close"] for row in rows], dtype=float)
    high = pd.Series([row["high"] for row in rows], dtype=float)
    low = pd.Series([row["low"] for row in rows], dtype=float)
    assert series["sma_200"][-1] == close.rolling(window=200, min_periods=200).mean().iloc[-1]
    assert "ema_200" not in series
    assert series["ema_20"][-1] == close.ewm(span=20, adjust=False).mean().iloc[-1]
    assert series["rsi_14"][-1] == _rsi_14_series(close).iloc[-1]
    assert series["adx_14"][-1] == _adx_14_series(high, low, close).iloc[-1]
    assert series["atr_14"][-1] == _atr_14_series(high, low, close).iloc[-1]
    for key, warmup in CHART_INDICATOR_WARMUPS.items():
        assert all(value is None for value in series[key][: warmup - 1]), key
        assert series[key][warmup - 1] is not None, key


def test_only_the_visible_window_is_returned_and_warmup_candles_dropped():
    rows = candles()
    visible_from = START + timedelta(hours=250)
    payload = chart_indicators(rows, visible_from=visible_from)
    assert payload["version"] == "chart-indicators-v1"
    sma_200 = payload["series"]["sma_200"]
    assert len(sma_200) == 50
    assert sma_200[0]["time"] == visible_from.isoformat()
    assert set(payload["series"]) == {"ema_20", "ema_50", "sma_200", "rsi_14", "adx_14", "atr_14"}
    assert len(candles_from(rows, visible_from)) == 50


def test_too_few_candles_give_no_sma_200_and_no_candles_give_nothing():
    payload = chart_indicators(candles(120), visible_from=START)
    assert payload["series"]["sma_200"] == []
    assert len(payload["series"]["ema_20"]) == 120 - 19
    assert chart_indicators([], visible_from=START)["series"] == {}


def test_live_replay_carries_indicators_only_when_asked():
    common = dict(symbol="BTC/USD", interval_minutes=60, candles=candles(5),
                  decisions=[], positions=[], executions=[])
    assert "indicators" not in build_live_replay(**common)
    payload = chart_indicators(candles(), visible_from=START)
    assert build_live_replay(**common, indicators=payload)["indicators"] == payload
