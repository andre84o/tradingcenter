from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.domain.models import BacktestMode
from app.services.walk_forward import (
    build_walk_forward_windows,
    buy_and_hold_benchmark,
    classify_test_window_regime,
    evaluate_walk_forward_window,
    sma_trend_benchmark,
    summarize_walk_forward,
)


def _candles(
    *,
    start: datetime,
    count: int,
    interval_minutes: int,
    start_price: Decimal = Decimal("100"),
    step: Decimal = Decimal("0.10"),
) -> list[dict]:
    rows = []
    for index in range(count):
        open_price = start_price + step * Decimal(index)
        close_price = open_price + step / Decimal("2")
        rows.append(
            {
                "open_time": (
                    start
                    + timedelta(
                        minutes=interval_minutes * index
                    )
                ).isoformat(),
                "open": str(open_price),
                "high": str(close_price + Decimal("0.20")),
                "low": str(open_price - Decimal("0.20")),
                "close": str(close_price),
                "vwap": str(
                    (open_price + close_price)
                    / Decimal("2")
                ),
                "volume_base": str(100 + index),
                "trade_count": 100 + index,
            }
        )
    return rows


def test_walk_forward_windows_keep_purge_and_non_overlapping_tests() -> None:
    start = datetime(
        2020,
        1,
        1,
        tzinfo=timezone.utc,
    )
    end = datetime(
        2022,
        1,
        1,
        tzinfo=timezone.utc,
    )

    windows = build_walk_forward_windows(
        evaluation_start=start,
        evaluation_end=end,
        train_days=180,
        test_days=60,
        purge_minutes=1440,
        embargo_minutes=7 * 24 * 60,
    )

    assert len(windows) >= 3
    first = windows[0]
    assert (
        first.test_start - first.train_end
        == timedelta(days=1)
    )
    assert (
        first.embargo_end - first.test_end
        == timedelta(days=7)
    )

    for previous, current in zip(
        windows,
        windows[1:],
    ):
        assert current.test_start > previous.test_end
        assert current.train_end < current.test_start
        assert current.train_start < current.train_end


def test_walk_forward_windows_reject_invalid_ranges() -> None:
    now = datetime(
        2026,
        1,
        1,
        tzinfo=timezone.utc,
    )

    with pytest.raises(ValueError):
        build_walk_forward_windows(
            evaluation_start=now,
            evaluation_end=now,
            train_days=30,
            test_days=10,
        )

    with pytest.raises(ValueError):
        build_walk_forward_windows(
            evaluation_start=now,
            evaluation_end=now + timedelta(days=100),
            train_days=0,
            test_days=10,
        )


def test_buy_and_hold_benchmark_applies_round_trip_costs() -> None:
    start = datetime(
        2026,
        1,
        1,
        tzinfo=timezone.utc,
    )
    candles = _candles(
        start=start,
        count=20,
        interval_minutes=60,
        start_price=Decimal("100"),
        step=Decimal("1"),
    )

    frictionless = buy_and_hold_benchmark(
        candles=candles,
        interval_minutes=60,
        start=start,
        end=start + timedelta(hours=20),
        initial_capital_usd=Decimal("100"),
    )
    with_costs = buy_and_hold_benchmark(
        candles=candles,
        interval_minutes=60,
        start=start,
        end=start + timedelta(hours=20),
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("20"),
        slippage_bps=Decimal("10"),
    )

    assert Decimal(frictionless["return_pct"]) > 0
    assert (
        Decimal(with_costs["return_pct"])
        < Decimal(frictionless["return_pct"])
    )
    assert with_costs["trade_count"] == 1
    assert with_costs["lookahead_free"] is True


def test_sma_baseline_uses_previous_bars_before_entry() -> None:
    start = datetime(
        2026,
        1,
        1,
        tzinfo=timezone.utc,
    )
    rows = []
    for index in range(5):
        rows.append(
            {
                "open_time": (
                    start + timedelta(hours=index)
                ).isoformat(),
                "open": "100",
                "high": "100",
                "low": "100",
                "close": "100",
            }
        )

    rows.extend(
        [
            {
                "open_time": (
                    start + timedelta(hours=5)
                ).isoformat(),
                "open": "200",
                "high": "200",
                "low": "200",
                "close": "200",
            },
            {
                "open_time": (
                    start + timedelta(hours=6)
                ).isoformat(),
                "open": "201",
                "high": "201",
                "low": "201",
                "close": "201",
            },
        ]
    )

    result = sma_trend_benchmark(
        candles=rows,
        interval_minutes=60,
        start=start + timedelta(hours=5),
        end=start + timedelta(hours=7),
        initial_capital_usd=Decimal("100"),
        lookback=5,
    )

    assert result["trade_count"] == 1
    assert result["first_entry_time"] == (
        start + timedelta(hours=6)
    ).isoformat()
    assert result["signal_rule"] == (
        "previous_close_above_previous_sma"
    )
    assert result["execution_rule"] == "next_bar_open"


def test_regime_label_is_retrospective_and_directional() -> None:
    start = datetime(
        2026,
        1,
        1,
        tzinfo=timezone.utc,
    )
    bull = _candles(
        start=start,
        count=10,
        interval_minutes=1440,
        start_price=Decimal("100"),
        step=Decimal("2"),
    )

    result = classify_test_window_regime(
        candles=bull,
        interval_minutes=1440,
        start=start,
        end=start + timedelta(days=10),
        trend_threshold_pct=Decimal("10"),
    )

    assert result["trend_regime"] == "bull"
    assert result["retrospective_only"] is True
    assert Decimal(result["window_return_pct"]) > 10


def test_walk_forward_window_runs_strategy_and_benchmarks() -> None:
    start = datetime(
        2026,
        1,
        1,
        tzinfo=timezone.utc,
    )
    candles = _candles(
        start=start,
        count=240,
        interval_minutes=1,
        start_price=Decimal("100"),
        step=Decimal("0.02"),
    )
    window = build_walk_forward_windows(
        evaluation_start=start,
        evaluation_end=start + timedelta(minutes=220),
        train_days=1,
        test_days=1,
    )

    # The day-sized helper cannot fit into a few hours, so construct the
    # exact partition explicitly for this integration test.
    from app.services.walk_forward import WalkForwardWindow

    test_window = WalkForwardWindow(
        index=1,
        train_start=start,
        train_end=start + timedelta(minutes=100),
        purge_end=start + timedelta(minutes=100),
        test_start=start + timedelta(minutes=100),
        test_end=start + timedelta(minutes=220),
        embargo_end=start + timedelta(minutes=220),
    )

    genome = {
        "lineage": "test-momentum",
        "strategy_type": "weighted_signal_v1",
        "trading_style": "day",
        "timeframe_weights": {"1": 1.0},
        "weights": {
            "quant": 1.0,
            "news": 0.0,
            "macro": 0.0,
            "chief": 0.0,
        },
        "entry_threshold": 0.05,
        "exit_threshold": 0.05,
        "min_confidence": 0.05,
        "risk_per_trade_pct": 0.01,
        "max_position_pct": 0.25,
        "stop_loss_pct": 0.02,
        "take_profit_rr": 2.0,
        "max_drawdown_pct": 0.50,
        "cooldown_minutes": 0,
    }

    result = evaluate_walk_forward_window(
        window=test_window,
        candle_sets={1: candles},
        genome=genome,
        symbol="BTC/USD",
        base_interval_minutes=1,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        mode=BacktestMode.RESEARCH,
        evaluation_interval_minutes=15,
        history_candles=60,
        min_candles=40,
        benchmark_interval_minutes=1,
        benchmark_sma_lookback=20,
    )

    assert result["strategy"]["symbol"] == "BTC/USD"
    assert result["strategy"]["strategy_type"] == (
        "weighted_signal_v1"
    )
    assert result["benchmarks"]["buy_and_hold"]["name"] == (
        "buy_and_hold"
    )
    assert result["benchmarks"]["sma_trend"]["name"] == (
        "sma_trend_20"
    )
    assert result["lookahead_controls"][
        "strategy_test_window_is_out_of_sample_partition"
    ] is True


def test_walk_forward_requires_base_candles_even_when_unweighted() -> None:
    """Agent #1 regression: 1m fill series, 5m indicator strategy.

    Preserve execution price granularity without silently adding the base
    timeframe to the strategy's scoring weights.
    """
    from app.services.walk_forward import WalkForwardWindow

    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    window = WalkForwardWindow(
        index=1,
        train_start=start,
        train_end=start + timedelta(minutes=500),
        purge_end=start + timedelta(minutes=500),
        test_start=start + timedelta(minutes=500),
        test_end=start + timedelta(minutes=750),
        embargo_end=start + timedelta(minutes=750),
    )
    candles = {
        interval: _candles(
            start=start,
            count=800 // interval,
            interval_minutes=interval,
            step=Decimal("0.01") * interval,
        )
        for interval in (1, 5)
    }
    genome = {
        "strategy_type": "weighted_signal_v1",
        "lineage": "test-5m-only",
        "trading_style": "day",
        "timeframe_weights": {"5": 1.0},
        "weights": {"quant": 1.0, "news": 0.0, "macro": 0.0, "chief": 0.0},
        "entry_threshold": 0.5,
        "exit_threshold": 0.4,
        "min_confidence": 0.5,
        "risk_per_trade_pct": 0.005,
        "max_position_pct": 0.15,
        "stop_loss_pct": 0.015,
        "take_profit_rr": 2.0,
        "max_drawdown_pct": 0.10,
        "cooldown_minutes": 30,
    }
    result = evaluate_walk_forward_window(
        window=window,
        candle_sets=candles,
        genome=genome,
        symbol="BTC/USD",
        base_interval_minutes=1,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("10"),
        slippage_bps=Decimal("5"),
        mode=BacktestMode.FAITHFUL,
        evaluation_interval_minutes=15,
        history_candles=40,
        min_candles=35,
        benchmark_interval_minutes=5,
        benchmark_sma_lookback=20,
    )
    assert result["strategy"]["evaluated_steps"] > 0
    assert set(result["strategy"]["context_timeframes"]) == {1, 5}
    assert result["benchmarks"]["buy_and_hold"]["interval_minutes"] == 1


def test_walk_forward_base_is_not_an_entry_scoring_weight() -> None:
    from app.services.backtest import run_multitimeframe_backtest

    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = {
        interval: _candles(
            start=start,
            count=400 // interval,
            interval_minutes=interval,
            step=Decimal("0.01") * interval,
        )
        for interval in (1, 5)
    }
    genome = {
        "strategy_type": "weighted_signal_v1",
        "lineage": "test-5m-only",
        "trading_style": "day",
        "timeframe_weights": {"5": 1.0},
        "weights": {"quant": 1.0, "news": 0, "macro": 0, "chief": 0},
        "entry_threshold": 0.5,
        "exit_threshold": 0.4,
        "min_confidence": 0.5,
        "risk_per_trade_pct": 0.005,
        "max_position_pct": 0.15,
        "stop_loss_pct": 0.015,
        "take_profit_rr": 2.0,
        "max_drawdown_pct": 0.10,
        "cooldown_minutes": 30,
    }
    result = run_multitimeframe_backtest(
        candle_sets=candles,
        genome=genome,
        symbol="BTC/USD",
        base_interval_minutes=1,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("10"),
        slippage_bps=Decimal("5"),
        history_candles=40,
        min_candles=35,
    )
    assert set(result["context_timeframes"]) == {1, 5}
    assert result["timeframes"] == [5]


def test_walk_forward_summary_compounds_and_groups_regimes() -> None:
    rows = []
    for index, (
        strategy_return,
        buy_return,
        sma_return,
        trend,
        volatility,
    ) in enumerate(
        [
            ("5", "3", "2", "bull", "1"),
            ("-2", "-4", "-1", "bear", "2"),
            ("1", "0", "0.5", "range", "3"),
            ("4", "6", "2", "bull", "4"),
        ],
        start=1,
    ):
        rows.append(
            {
                "window": {"index": index},
                "strategy": {
                    "return_pct": strategy_return,
                    "max_drawdown_pct": "2",
                    "trade_count": 2,
                    "wins": 1,
                    "losses": 1,
                },
                "benchmarks": {
                    "buy_and_hold": {
                        "return_pct": buy_return,
                        "max_drawdown_pct": "3",
                        "trade_count": 1,
                        "wins": 1,
                        "losses": 0,
                    },
                    "sma_trend": {
                        "return_pct": sma_return,
                        "max_drawdown_pct": "2",
                        "trade_count": 1,
                        "wins": 1,
                        "losses": 0,
                    },
                },
                "regime": {
                    "trend_regime": trend,
                    "realized_bar_volatility_pct": volatility,
                },
            }
        )

    summary = summarize_walk_forward(rows)

    assert summary["window_count"] == 4
    assert summary["strategy"]["positive_windows"] == 3
    assert summary["paired_deltas"][
        "strategy_beats_buy_and_hold_windows"
    ] == 3
    assert summary["paired_deltas"][
        "strategy_beats_buy_and_hold_window_rate_pct"
    ] == "75.00000000"
    assert summary["volatility_labeling"][
        "high_volatility_threshold_pct"
    ] == "3.00000000"
    assert "bull:high" in summary["regime_breakdown"]
    assert summary["methodology"]["test_windows_overlap"] is False
    selection_bias = summary["selection_bias_evidence"]
    assert selection_bias["status"] == "READY"
    assert selection_bias["trial_count"] == 1
    assert selection_bias["authority"]["promotion_gate_effect"] is False

    searched = summarize_walk_forward(
        rows,
        selection_trial_count=12,
    )
    assert searched["selection_bias_evidence"]["trial_count"] == 12
    assert searched["selection_bias_evidence"][
        "multiple_comparisons_method"
    ] == "deflated_sharpe_trial_count_proxy_v1"
    assert float(
        searched["selection_bias_evidence"]["deflated_sharpe_ratio"]
    ) <= float(selection_bias["deflated_sharpe_ratio"])



def test_walk_forward_summary_reports_win_rate_and_profit_factor() -> None:
    rows = [
        {
            "window": {"index": 1},
            "strategy": {
                "return_pct": "2",
                "max_drawdown_pct": "1",
                "trade_count": 3,
                "wins": 2,
                "losses": 1,
                "exchange_fee_usd": "0.30",
                "slippage_cost_usd": "0.20",
                "trade_audit": [
                    {"net_pnl_usd": "2"},
                    {"net_pnl_usd": "1"},
                    {"net_pnl_usd": "-1"},
                ],
            },
            "benchmarks": {
                "buy_and_hold": {
                    "return_pct": "1",
                    "max_drawdown_pct": "1",
                    "trade_count": 1,
                    "wins": 1,
                    "losses": 0,
                    "trade_pnl_usd": ["1"],
                },
                "sma_trend": {
                    "return_pct": "0",
                    "max_drawdown_pct": "1",
                    "trade_count": 0,
                    "wins": 0,
                    "losses": 0,
                    "trade_pnl_usd": [],
                },
            },
            "regime": {
                "trend_regime": "range",
                "realized_bar_volatility_pct": "1",
            },
        }
    ]

    summary = summarize_walk_forward(rows)

    assert summary["strategy"]["win_rate_pct"] == "66.66666667"
    assert summary["strategy"]["gross_profit_usd"] == "3.00000000"
    assert summary["strategy"]["gross_loss_usd"] == "1.00000000"
    assert summary["strategy"]["net_pnl_usd"] == "2.00000000"
    assert summary["strategy"]["total_execution_cost_usd"] == "0.50000000"
    assert summary["strategy"]["positive_window_rate_pct"] == "100.00000000"
    assert summary["strategy"]["worst_window_return_pct"] == "2.00000000"
    assert summary["strategy"]["profit_factor"] == "3.00000000"



def test_walk_forward_summary_aggregates_structure_cache_coverage() -> None:
    rows = []
    for index, hits, misses in (
        (1, 8, 2),
        (2, 10, 0),
    ):
        rows.append(
            {
                "window": {"index": index},
                "strategy": {
                    "return_pct": "1",
                    "max_drawdown_pct": "1",
                    "trade_count": 1,
                    "wins": 1,
                    "losses": 0,
                },
                "benchmarks": {
                    "buy_and_hold": {
                        "return_pct": "0",
                        "max_drawdown_pct": "1",
                        "trade_count": 1,
                        "wins": 0,
                        "losses": 1,
                    },
                    "sma_trend": {
                        "return_pct": "0",
                        "max_drawdown_pct": "1",
                        "trade_count": 1,
                        "wins": 0,
                        "losses": 1,
                    },
                },
                "regime": {
                    "trend_regime": "range",
                    "realized_bar_volatility_pct": "1",
                },
                "historical_structure_cache": {
                    "mode": "prefer",
                    "eligible_snapshots": hits + misses,
                    "cache_hits": hits,
                    "cache_misses": misses,
                    "fallback_snapshots": misses,
                    "invalid_rows": 0,
                    "by_interval": {
                        "15": {
                            "eligible": hits + misses,
                            "hits": hits,
                            "misses": misses,
                            "fallbacks": misses,
                        }
                    },
                },
            }
        )

    summary = summarize_walk_forward(rows)
    cache = summary["historical_structure_cache"]

    assert cache["windows_with_cache_overlay"] == 2
    assert cache["eligible_snapshots"] == 20
    assert cache["cache_hits"] == 18
    assert cache["cache_misses"] == 2
    assert cache["fallback_snapshots"] == 2
    assert cache["hit_rate_pct"] == 90.0
    assert cache["by_interval"]["15"]["hits"] == 18
