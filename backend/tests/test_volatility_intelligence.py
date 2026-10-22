"""Volatility Intelligence v1: point-in-time realized volatility, warm-up,
timeframe normalization, trade labels and per-state results."""

from __future__ import annotations

import math
import random
from datetime import datetime, timedelta, timezone

import pytest

from app.services.market_regime import classify_point_in_time_regime
from app.services.quant import (
    QUANT_VOLATILITY_WARMUPS,
    compute_quant_snapshot_from_prepared_frame,
    prepare_quant_frame,
    quant_research_feature_series,
    quant_volatility_series,
)
from app.services.research_trade_sample import extract_trade_sample
from app.services.volatility_intelligence import (
    AUTHORITY,
    MAX_PERCENTILE_LOOKBACK_BARS,
    MIN_PERCENTILE_OBSERVATIONS,
    build_volatility_profile,
    build_volatility_series,
    classify_trade,
    group_metrics,
    lookback_bars,
    rolling_percentile,
    warmup_bars,
)

START = datetime(2024, 1, 1, tzinfo=timezone.utc)


def candles(count: int, *, interval: int = 60, seed: int = 7, start: datetime = START, calm_then_wild: bool = False):
    rnd = random.Random(seed)
    price = 100.0
    rows = []
    for index in range(count):
        sigma = 0.002 if calm_then_wild and index < count // 2 else 0.01
        open_price = price
        price = price * math.exp(rnd.gauss(0, sigma))
        high = max(open_price, price) * (1 + abs(rnd.gauss(0, sigma / 3)))
        low = min(open_price, price) * (1 - abs(rnd.gauss(0, sigma / 3)))
        rows.append({
            "open_time": (start + timedelta(minutes=interval * index)).isoformat(),
            "open": str(open_price), "high": str(high), "low": str(low), "close": str(price),
            "vwap": str((high + low + price) / 3), "volume_base": "100", "trade_count": 1,
        })
    return rows


def window_row(index, test_start, test_end, trades, capital=100.0):
    net = sum(t["net_pnl_usd"] for t in trades)
    audit = []
    for t in trades:
        audit.append({
            "entry_time": t["entry_time"].isoformat(), "exit_time": t["exit_time"].isoformat(),
            "net_pnl_usd": str(t["net_pnl_usd"]), "gross_pnl_usd": str(t["net_pnl_usd"] + t.get("costs", 0.1)),
            "exchange_fee_usd": str(t.get("costs", 0.1) * 0.8), "slippage_cost_usd": str(t.get("costs", 0.1) * 0.2),
            "quantity": "0.1", "entry_fill_price_usd": "100", "exit_fill_price_usd": "101",
            "exit_reason": "stop_loss_exit", "path_metrics": {"mae_pct": "1.0"},
            "entry_market_regime": t.get("regime"),
        })
    return {
        "window_index": index, "test_start": test_start, "test_end": test_end,
        "result": {
            "window": {"index": index},
            "strategy": {
                "initial_capital_usd": str(capital), "return_pct": str(net / capital * 100),
                "max_drawdown_pct": "1.0", "trade_count": len(audit), "trade_audit": audit,
            },
        },
    }


# ---- Quant parity, warm-up and point in time -------------------------------


def test_series_values_equal_the_quant_snapshot_at_every_point():
    rows = candles(260)
    series = quant_volatility_series(rows)
    for n in (40, 57, 120, 260):
        snapshot = compute_quant_snapshot_from_prepared_frame(
            frame=prepare_quant_frame(rows[:n]), order_book_imbalance=0, exchange="x",
            symbol="BTC/USD", interval_minutes=60,
        )
        assert series["volatility_20_pct"][n - 1] == pytest.approx(snapshot["volatility_20_pct"], rel=1e-12)
        assert series["bollinger_bandwidth_pct"][n - 1] == pytest.approx(snapshot["bollinger_bandwidth_pct"], rel=1e-12)
        if n >= QUANT_VOLATILITY_WARMUPS["atr_14"]:
            assert series["atr_14"][n - 1] == pytest.approx(snapshot["atr_14"], rel=1e-12)


def test_bandwidth_reuses_the_research_feature_series():
    rows = candles(80)
    assert quant_volatility_series(rows)["bollinger_bandwidth_pct"] == quant_research_feature_series(
        rows, "bollinger_bandwidth_pct"
    )


def test_warm_up_leaves_early_values_empty():
    series = quant_volatility_series(candles(80))
    vol, atr, band = series["volatility_20_pct"], series["atr_14"], series["bollinger_bandwidth_pct"]
    assert all(v is None for v in vol[:20]) and vol[20] is not None
    assert all(v is None for v in band[:19]) and band[19] is not None
    assert all(v is None for v in atr[:55]) and atr[55] is not None


def test_rolling_percentile_uses_only_earlier_values():
    values = [float(v) for v in range(1, 41)]
    out = rolling_percentile(values, lookback=10, min_observations=5)
    assert out[:5] == [None] * 5
    assert out[5] == 100.0  # larger than every earlier value
    changed = values[:20] + [0.0] * 20
    assert rolling_percentile(changed, lookback=10, min_observations=5)[:20] == out[:20]
    ties = rolling_percentile([1.0] * 8, lookback=10, min_observations=3)
    assert ties[3:] == [50.0] * 5
    assert rolling_percentile([None, 1.0, None, 2.0], lookback=3, min_observations=1) == [None, None, None, 100.0]


def test_series_is_prefix_invariant_no_lookahead():
    rows = candles(2600, calm_then_wild=True)
    full = build_volatility_series(rows, symbol="BTC/USD", interval_minutes=60)
    cut = 2300
    prefix = build_volatility_series(rows[:cut], symbol="BTC/USD", interval_minutes=60)
    assert prefix.rows == full.rows[:cut]


def test_lookback_and_warmup_are_normalized_to_time():
    assert lookback_bars(60) == 90 * 24
    assert lookback_bars(1440) == 90
    assert lookback_bars(15) == 90 * 96
    assert lookback_bars(1) == MAX_PERCENTILE_LOOKBACK_BARS
    assert lookback_bars(1440, days=1) == MIN_PERCENTILE_OBSERVATIONS
    assert warmup_bars(60) > lookback_bars(60)
    with pytest.raises(ValueError):
        lookback_bars(0)


def test_units_scale_by_the_square_root_of_time():
    for interval in (15, 60, 1440):
        series = build_volatility_series(candles(400, interval=interval), symbol="BTC/USD", interval_minutes=interval)
        row = series.rows[-1]
        assert row["volatility_daily_pct"] == pytest.approx(
            row["volatility_20_pct"] * math.sqrt(1440 / interval), rel=1e-5
        )
        assert row["volatility_annualized_pct"] == pytest.approx(
            row["volatility_20_pct"] * math.sqrt(365 * 1440 / interval), rel=1e-5
        )


def test_states_follow_the_percentile_and_change_ratio():
    rows = candles(2600, calm_then_wild=True)
    series = build_volatility_series(rows, symbol="BTC/USD", interval_minutes=60)
    early = [r for r in series.rows[:lookback_bars(60) // 2] if r["volatility_percentile"] is not None]
    assert early == []  # no percentile before half the lookback
    wild = series.rows[1310:1400]
    assert any(r["state"] == "expanded" for r in wild)
    assert any(r["trend"] == "rising" for r in wild)
    for r in series.rows:
        if r["volatility_percentile"] is None:
            assert r["state"] == "unknown"


# ---- trade labels -----------------------------------------------------------


def test_trade_label_reads_the_last_closed_candle_only():
    rows = candles(2600, calm_then_wild=True)
    series = build_volatility_series(rows, symbol="BTC/USD", interval_minutes=60)
    entry = START + timedelta(hours=2000, minutes=30)  # inside candle 2000
    sample = extract_trade_sample([
        window_row(1, START + timedelta(hours=1990), START + timedelta(hours=2100),
                   [{"entry_time": entry, "exit_time": entry + timedelta(hours=3), "net_pnl_usd": 1.0}]),
    ])
    label = classify_trade(sample.trades[0], series)
    # Candle 1999 closes at hour 2000; candle 2000 closes at 2001 (after entry).
    assert label["as_of_close_time"] == (START + timedelta(hours=2000)).isoformat()
    future = [dict(r) for r in rows]
    for row in future[2000:]:
        row["close"] = str(float(row["close"]) * 3)
        row["high"] = str(float(row["high"]) * 3)
    shifted = build_volatility_series(future, symbol="BTC/USD", interval_minutes=60)
    assert classify_trade(sample.trades[0], shifted) == label


def test_a_trade_in_a_data_gap_is_unknown():
    rows = candles(400)
    series = build_volatility_series(rows, symbol="BTC/USD", interval_minutes=60)
    late = START + timedelta(hours=420)
    sample = extract_trade_sample([
        window_row(1, START, START + timedelta(hours=500),
                   [{"entry_time": late, "exit_time": late + timedelta(hours=1), "net_pnl_usd": 1.0}]),
    ])
    assert series.at(late) is None
    assert classify_trade(sample.trades[0], series)["state"] == "unknown"


def test_market_regime_state_is_the_one_stored_at_the_decision():
    def snap(vol):
        return {"bias": "neutral", "volatility_20_pct": vol, "close_price": 100, "atr_14": 1}

    expanded = classify_point_in_time_regime({5: snap(2.0), 240: snap(1.0)})
    assert expanded["volatility_state"] == "expanded"
    rows = candles(400)
    series = build_volatility_series(rows, symbol="BTC/USD", interval_minutes=60)
    entry = START + timedelta(hours=300)
    sample = extract_trade_sample([
        window_row(1, START, START + timedelta(hours=390),
                   [{"entry_time": entry, "exit_time": entry + timedelta(hours=1), "net_pnl_usd": 1.0,
                     "regime": expanded}]),
    ])
    assert classify_trade(sample.trades[0], series)["market_regime_volatility_state"] == "expanded"


# ---- per-state results ------------------------------------------------------


def _profile_inputs(trade_count=40):
    rows = candles(2600, calm_then_wild=True)
    trades_by_window = {1: [], 2: []}
    for index in range(trade_count):
        hour = 1000 + index * 35
        window = 1 if hour < 1800 else 2
        # Calm half wins, wild half loses: the profile must separate them.
        pnl = 0.5 if hour < 1300 else -0.4
        entry = START + timedelta(hours=hour, minutes=5)
        trades_by_window[window].append({
            "entry_time": entry, "exit_time": entry + timedelta(hours=5), "net_pnl_usd": pnl, "costs": 0.2,
        })
    windows = [
        window_row(1, START + timedelta(hours=1000), START + timedelta(hours=1800), trades_by_window[1]),
        window_row(2, START + timedelta(hours=1800), START + timedelta(hours=2600), trades_by_window[2]),
    ]
    experiment = {"id": "e1", "symbol": "BTC/USD", "evaluation_start": START, "evaluation_end": START + timedelta(hours=2600)}
    return experiment, extract_trade_sample(windows), rows


def test_profile_compares_states_after_costs_and_is_traceable():
    experiment, sample, rows = _profile_inputs()
    profile = build_volatility_profile(experiment=experiment, sample=sample, candles=rows, interval_minutes=60)
    assert profile["status"] == "READY"
    assert profile["volatility_kind"] == "realized"
    assert profile["implied_volatility"]["included"] is False
    assert profile["authority"] == AUTHORITY and AUTHORITY["decision_effect"] == "none"
    assert len(profile["input_fingerprint"]) == 64
    states = profile["by_state"]
    total = sum(group["trades"] for group in states.values())
    assert total == 40
    assert sum(g["net_pnl_usd"] for g in states.values()) == pytest.approx(profile["overall"]["net_pnl_usd"])
    assert profile["overall"]["fees_and_slippage_usd"] == pytest.approx(40 * 0.2)
    assert "expanded" in profile["states_failed"]
    for group in states.values():
        if group["status"] != "READY":
            assert "win_rate_pct" not in group and "profit_factor" not in group
    again = build_volatility_profile(experiment=experiment, sample=sample, candles=rows, interval_minutes=60)
    assert again == profile


def test_profile_fails_closed_on_missing_inputs():
    experiment, sample, rows = _profile_inputs()
    assert build_volatility_profile(experiment=experiment, sample=sample, candles=[], interval_minutes=60)["reasons"] == ["no_candles"]
    empty = build_volatility_profile(experiment=experiment, sample=extract_trade_sample([]), candles=rows, interval_minutes=60)
    assert empty["status"] == "INSUFFICIENT_DATA" and empty["reasons"] == ["no_windows"]
    thin_experiment, thin, _ = _profile_inputs(trade_count=5)
    thin_profile = build_volatility_profile(experiment=thin_experiment, sample=thin, candles=rows, interval_minutes=60)
    assert thin_profile["status"] == "INSUFFICIENT_DATA"
    assert thin_profile["states_worked"] == [] and thin_profile["states_failed"] == []
    broken = build_volatility_profile(experiment=experiment, sample=sample, candles=[{"open_time": "x"}], interval_minutes=60)
    assert broken["status"] == "INSUFFICIENT_DATA" and broken["reasons"][0].startswith("invalid_candles")


def test_group_metrics_drawdown_and_window_stability():
    _, sample, _ = _profile_inputs(trade_count=12)
    metrics = group_metrics(sample.trades, min_trades=10)
    assert metrics["status"] == "READY"
    assert metrics["windows_with_trades"] == 1
    # Nine wins of 0.5, then three losses of 0.4: the realized drawdown is
    # the three losses after the peak.
    assert metrics["realized_drawdown_usd"] == pytest.approx(1.2)
    assert metrics["net_pnl_usd"] == pytest.approx(9 * 0.5 - 3 * 0.4)
    assert metrics["positive_window_share"] == 1.0
    assert group_metrics(sample.trades[:3], min_trades=10)["status"] == "INSUFFICIENT_DATA"
