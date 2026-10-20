from datetime import datetime, timedelta, timezone

import pytest

from app.services.quant import (
    QuantComputationError,
    compute_quant_snapshot,
    compute_quant_snapshot_from_prepared_frame,
    prepare_quant_frame,
)


def make_candles(
    *,
    count: int,
    start_price: float = 100.0,
    step: float = 0.4,
) -> list[dict[str, str | int]]:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles: list[dict[str, str | int]] = []

    for index in range(count):
        open_price = start_price + (index * step)
        close_price = open_price + (step * 0.6)
        high = max(open_price, close_price) + 0.5
        low = min(open_price, close_price) - 0.5

        candles.append(
            {
                "open_time": (start + timedelta(minutes=index)).isoformat(),
                "open": str(open_price),
                "high": str(high),
                "low": str(low),
                "close": str(close_price),
                "vwap": str((open_price + close_price) / 2),
                "volume_base": str(10 + index),
                "trade_count": 10 + index,
            }
        )

    return candles


def test_quant_snapshot_contains_all_core_indicators() -> None:
    candles = make_candles(count=60)

    snapshot = compute_quant_snapshot(
        candles=candles,
        order_book_imbalance=0.25,
        exchange="kraken",
        symbol="BTC/USD",
        interval_minutes=1,
        as_of=datetime(2026, 1, 1, 2, 0, tzinfo=timezone.utc),
    )

    assert snapshot["input_candle_count"] == 60
    assert snapshot["rsi_14"] > 50
    assert snapshot["atr_14"] > 0
    assert snapshot["support_20"] < snapshot["close_price"]
    assert snapshot["resistance_20"] > snapshot["close_price"]
    assert snapshot["market_structure_version"] == "pivot-cluster-v1"
    assert isinstance(snapshot["support_levels"], list)
    assert isinstance(snapshot["resistance_levels"], list)
    assert snapshot["nearest_support"] is not None
    assert snapshot["nearest_support_strength"] is not None
    assert snapshot["candle_open"] > 0
    assert snapshot["candle_close"] > 0
    assert snapshot["candle_body_size"] >= 0
    assert snapshot["candle_range"] >= 0
    assert snapshot["candle_color"] in {
        "bullish", "bearish", "neutral"
    }
    assert snapshot["structure_direction"] in {
        "uptrend", "downtrend", "range", "mixed", "unknown"
    }
    assert snapshot["range_high"] == snapshot["resistance_20"]
    assert snapshot["range_low"] == snapshot["support_20"]
    assert snapshot["support_resistance"] in {
        "both", "support_only", "resistance_only", "none"
    }
    assert -1 <= snapshot["score"] <= 1
    assert snapshot["bias"] in {"bullish", "neutral", "bearish"}


def test_quant_snapshot_exposes_research_indicators() -> None:
    candles = make_candles(count=240)

    snapshot = compute_quant_snapshot(
        candles=candles,
        order_book_imbalance=0,
        exchange="kraken",
        symbol="BTC/USD",
        interval_minutes=1,
        as_of=datetime(2026, 1, 2, 0, 0, tzinfo=timezone.utc),
    )

    assert snapshot["ema_200"] > 0
    assert snapshot["ema_200_distance_pct"] > 0
    assert snapshot["ema_200_warmup_complete"] is True
    assert snapshot["bollinger_upper_20"] > snapshot["bollinger_middle_20"]
    assert snapshot["bollinger_middle_20"] > snapshot["bollinger_lower_20"]
    assert snapshot["bollinger_bandwidth_pct"] >= 0
    assert isinstance(snapshot["bollinger_breakout_up"], bool)
    assert isinstance(snapshot["bollinger_breakout_down"], bool)
    assert snapshot["volume_ratio_20"] > 0


def test_prepared_frame_snapshot_matches_standard_path() -> None:
    candles = make_candles(count=60)
    as_of = datetime(
        2026,
        1,
        1,
        2,
        0,
        tzinfo=timezone.utc,
    )

    standard = compute_quant_snapshot(
        candles=candles,
        order_book_imbalance=0.25,
        exchange="backtest",
        symbol="BTC/USD",
        interval_minutes=1,
        as_of=as_of,
    )
    prepared = prepare_quant_frame(candles)
    reused = compute_quant_snapshot_from_prepared_frame(
        frame=prepared,
        order_book_imbalance=0.25,
        exchange="backtest",
        symbol="BTC/USD",
        interval_minutes=1,
    )

    standard.pop("calculated_at")
    reused.pop("calculated_at")
    assert reused == standard


def test_quant_snapshot_can_skip_optional_enrichment() -> None:
    candles = make_candles(count=60)

    full = compute_quant_snapshot(
        candles=candles,
        order_book_imbalance=0,
        exchange="kraken",
        symbol="BTC/USD",
        interval_minutes=1,
        as_of=datetime(2026, 1, 1, 2, 0, tzinfo=timezone.utc),
    )
    lean = compute_quant_snapshot(
        candles=candles,
        order_book_imbalance=0,
        exchange="kraken",
        symbol="BTC/USD",
        interval_minutes=1,
        as_of=datetime(2026, 1, 1, 2, 0, tzinfo=timezone.utc),
        include_market_structure=False,
        include_price_action=False,
    )

    assert lean["score"] == full["score"]
    assert lean["bias"] == full["bias"]
    assert lean["atr_14"] == full["atr_14"]
    assert "market_structure_version" not in lean
    assert "support_levels" not in lean
    assert "candle_direction" not in lean
    assert "structure_direction" not in lean


def test_quant_snapshot_excludes_open_candle() -> None:
    candles = make_candles(count=41)

    snapshot = compute_quant_snapshot(
        candles=candles,
        order_book_imbalance=0,
        exchange="kraken",
        symbol="ETH/USD",
        interval_minutes=1,
        min_candles=40,
        as_of=datetime(2026, 1, 1, 0, 41, tzinfo=timezone.utc),
    )

    assert snapshot["input_candle_count"] == 41


def test_quant_snapshot_rejects_insufficient_history() -> None:
    with pytest.raises(QuantComputationError):
        compute_quant_snapshot(
            candles=make_candles(count=20),
            order_book_imbalance=0,
            exchange="kraken",
            symbol="BTC/USD",
            interval_minutes=1,
            as_of=datetime(2026, 1, 1, 2, 0, tzinfo=timezone.utc),
        )


@pytest.mark.parametrize("interval", [1, 5, 15, 60, 240, 1440])
def test_research_adx_and_ema50_available_on_all_native_timeframes(
    interval: int,
) -> None:
    from app.services.research_rules import SUPPORTED_FEATURES

    assert {"adx_14", "ema_50_distance_pct"} <= SUPPORTED_FEATURES
    candles = make_candles(count=80)
    snapshot = compute_quant_snapshot(
        candles=candles,
        order_book_imbalance=0,
        exchange="kraken",
        symbol="XRP/USD",
        interval_minutes=interval,
        as_of=datetime(2026, 2, 1, tzinfo=timezone.utc),
        include_market_structure=False,
        include_price_action=False,
    )

    assert snapshot["adx_14"] == pytest.approx(100.0)
    expected_close = float(candles[-1]["close"])
    closes = [float(candle["close"]) for candle in candles]
    import pandas as pd
    ema_50 = float(pd.Series(closes).ewm(span=50, adjust=False).mean().iloc[-1])
    expected_distance = (expected_close - ema_50) / ema_50 * 100
    assert snapshot["ema_50_distance_pct"] == pytest.approx(expected_distance)
    assert -1.0 <= snapshot["score"] <= 1.0


def test_quant_adx_and_ema50_return_none_before_warmup() -> None:
    from app.services.quant import quant_research_feature_series

    candles = make_candles(count=49)
    snapshot = compute_quant_snapshot(
        candles=candles,
        order_book_imbalance=0,
        exchange="kraken",
        symbol="DOGE/USD",
        interval_minutes=240,
        as_of=datetime(2026, 2, 1, tzinfo=timezone.utc),
        include_market_structure=False,
        include_price_action=False,
    )
    assert snapshot["ema_50_distance_pct"] is None
    assert snapshot["adx_14"] == pytest.approx(100.0)

    assert quant_research_feature_series(
        candles[:27], "adx_14"
    )[-1] is None
    assert quant_research_feature_series(
        candles[:28], "adx_14"
    )[-1] == pytest.approx(100.0)
    assert quant_research_feature_series(
        candles[:49], "ema_50_distance_pct"
    )[-1] is None
    assert quant_research_feature_series(
        make_candles(count=50), "ema_50_distance_pct"
    )[-1] is not None


def test_new_research_indicators_do_not_modify_existing_quant_score() -> None:
    candles = make_candles(count=80)
    snapshot = compute_quant_snapshot(
        candles=candles,
        order_book_imbalance=0.25,
        exchange="kraken",
        symbol="BTC/USD",
        interval_minutes=15,
        as_of=datetime(2026, 2, 1, tzinfo=timezone.utc),
        include_market_structure=False,
        include_price_action=False,
    )
    # The existing score still uses exactly RSI, MACD, momentum,
    # VWAP distance and order-book imbalance, not the new features.
    from app.services.quant import _clip
    atr = snapshot["atr_14"]
    price = snapshot["close_price"]
    atr_pct = atr / price * 100
    expected = _clip((
        _clip((snapshot["rsi_14"] - 50) / 20)
        + _clip(snapshot["macd_histogram"] / atr if atr > 0 else 0)
        + _clip(snapshot["momentum_10_pct"] / max(atr_pct * 2, 0.01))
        + _clip((price - snapshot["vwap_20"]) / atr if atr > 0 else 0)
        + 0.25
    ) / 5)
    assert snapshot["score"] == pytest.approx(expected)
