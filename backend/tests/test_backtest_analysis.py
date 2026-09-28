from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.domain.models import BacktestMode
from app.services.backtest import (
    PreparedMultitimeframeBacktest,
    prepare_multitimeframe_backtest,
)
from app.services.backtest_analysis import (
    analyze_candidate_first_hits,
    analyze_entry_indicator_profiles,
    analyze_entry_quality,
    analyze_pre_entry_trajectory,
    analyze_signal_exit_delays,
    build_price_runup_gate,
    build_resistance_room_entry_gate,
    build_room_bounce_entry_gate,
    collect_entry_structure_snapshots,
    evaluate_directional_hypotheses,
    run_entry_gate_experiments,
    run_execution_cost_scenarios,
    run_runup_parameter_sweep,
    summarize_candidate_first_hits,
    trade_audit_entry_candidates,
    summarize_entry_indicator_samples,
    summarize_frozen_room_oos,
    summarize_runup_sweep,
)


def _candles(
    *,
    count: int,
    interval_minutes: int = 1,
    start_price: Decimal = Decimal("100"),
    step: Decimal = Decimal("1"),
) -> list[dict[str, str | int]]:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows: list[dict[str, str | int]] = []

    for index in range(count):
        price = start_price + Decimal(index) * step
        rows.append(
            {
                "open_time": (
                    start
                    + timedelta(
                        minutes=interval_minutes * index
                    )
                ).isoformat(),
                "open": str(price),
                "high": str(price + Decimal("1")),
                "low": str(price - Decimal("1")),
                "close": str(price),
                "vwap": str(price),
                "volume_base": "10",
                "trade_count": 1,
            }
        )

    return rows


def _genome() -> dict:
    return {
        "trading_style": "day",
        "weights": {
            "quant": 1.0,
            "news": 0.0,
            "macro": 0.0,
            "chief": 0.0,
        },
        "timeframe_weights": {"1": 1.0},
        "entry_threshold": 0.05,
        "exit_threshold": 0.05,
        "min_confidence": 0.05,
        "risk_per_trade_pct": 0.01,
        "max_position_pct": 0.25,
        "stop_loss_pct": 0.02,
        "take_profit_rr": 2.0,
        "max_drawdown_pct": 0.50,
        "cooldown_minutes": 1,
    }


def test_signal_exit_delay_analysis_measures_later_price() -> None:
    candles = _candles(count=200)
    exit_time = datetime(
        2026,
        1,
        1,
        1,
        0,
        tzinfo=timezone.utc,
    )
    trades = [
        {
            "exit_reason": "signal_exit",
            "exit_time": exit_time.isoformat(),
            "exit_market_price_usd": "159",
            "quantity": "1",
        }
    ]

    result = analyze_signal_exit_delays(
        trade_audit=trades,
        base_candles=candles,
        base_interval_minutes=1,
        horizons_minutes=(15,),
    )

    horizon = result["horizons_minutes"]["15"]
    assert result["signal_exit_count"] == 1
    assert horizon["samples"] == 1
    assert horizon["improved_count"] == 1
    assert Decimal(
        horizon["total_gross_pnl_delta_usd"]
    ) > 0


def test_entry_quality_reports_forward_direction() -> None:
    candles = _candles(count=200)
    entry_time = datetime(
        2026,
        1,
        1,
        1,
        0,
        tzinfo=timezone.utc,
    )
    trades = [
        {
            "entry_time": entry_time.isoformat(),
            "entry_market_price_usd": "159",
            "entry_score": "0.30",
            "entry_quant_score": "0.60",
            "entry_timeframe_scores": {
                "1": 0.6,
                "5": 0.5,
            },
            "net_pnl_usd": "1",
        }
    ]

    result = analyze_entry_quality(
        trade_audit=trades,
        base_candles=candles,
        base_interval_minutes=1,
        horizons_minutes=(15,),
    )

    horizon = result["horizons_minutes"]["15"]
    assert horizon["samples"] == 1
    assert horizon["positive_count"] == 1
    assert Decimal(
        horizon["mean_forward_return_pct"]
    ) > 0
    assert (
        result["entry_timeframe_score_comparison"]
        ["1"]["winner_samples"]
        == 1
    )


def test_cost_scenarios_reuse_prepared_quant_data() -> None:
    candles = _candles(
        count=180,
        step=Decimal("0.5"),
    )
    candle_sets = {1: candles}
    prepared = prepare_multitimeframe_backtest(
        candle_sets=candle_sets,
        symbol="BTC/USD",
        base_interval_minutes=1,
        evaluation_interval_minutes=15,
        min_candles=40,
    )

    outputs = run_execution_cost_scenarios(
        candle_sets=candle_sets,
        genome=_genome(),
        symbol="BTC/USD",
        base_interval_minutes=1,
        initial_capital_usd=Decimal("100"),
        evaluation_interval_minutes=15,
        history_candles=120,
        min_candles=40,
        prepared=prepared,
        mode=BacktestMode.FAITHFUL,
        scenarios=[
            (
                "frictionless",
                Decimal("0"),
                Decimal("0"),
            ),
            (
                "costly",
                Decimal("40"),
                Decimal("5"),
            ),
        ],
    )

    assert len(outputs) == 2
    assert (
        outputs[0]["result"]["evaluated_steps"]
        == outputs[1]["result"]["evaluated_steps"]
    )
    assert (
        outputs[0]["result"][
            "quant_snapshot_computations"
        ]
        == prepared.quant_snapshot_computations
    )
    assert Decimal(
        outputs[0]["result"]["ending_net_equity_usd"]
    ) >= Decimal(
        outputs[1]["result"]["ending_net_equity_usd"]
    )



def test_pre_entry_trajectory_reports_offsets() -> None:
    candles = _candles(
        count=240,
        step=Decimal("0.5"),
    )
    prepared = prepare_multitimeframe_backtest(
        candle_sets={1: candles},
        symbol="BTC/USD",
        base_interval_minutes=1,
        evaluation_interval_minutes=15,
        min_candles=40,
    )
    entry_time = prepared.evaluation_points[6][1]
    trades = [
        {
            "entry_time": entry_time.isoformat(),
            "net_pnl_usd": "-1",
        }
    ]

    result = analyze_pre_entry_trajectory(
        prepared=prepared,
        genome=_genome(),
        mode=BacktestMode.FAITHFUL,
        trade_audit=trades,
        offsets_minutes=(30, 15, 0),
    )

    assert result["loser"]["trades"] == 1
    assert result["loser"]["offsets"]["0"]["samples"] == 1
    assert (
        result["samples"][0]["points"]["0"][
            "strategy_score"
        ]
    )


def test_entry_gate_experiments_keep_baseline() -> None:
    candles = _candles(
        count=240,
        step=Decimal("0.5"),
    )
    candle_sets = {1: candles}
    prepared = prepare_multitimeframe_backtest(
        candle_sets=candle_sets,
        symbol="BTC/USD",
        base_interval_minutes=1,
        evaluation_interval_minutes=15,
        min_candles=40,
    )

    outputs = run_entry_gate_experiments(
        candle_sets=candle_sets,
        genome=_genome(),
        symbol="BTC/USD",
        base_interval_minutes=1,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("40"),
        slippage_bps=Decimal("5"),
        evaluation_interval_minutes=15,
        history_candles=120,
        min_candles=40,
        prepared=prepared,
        mode=BacktestMode.FAITHFUL,
    )

    assert [item["name"] for item in outputs] == [
        "A_baseline",
        "B_score_rising",
        "C_fresh_signal_30m",
        "D_15m_confirmation",
        "E_60m_runup_max_1pct",
    ]
    assert outputs[0]["result"]["entry_gate_enabled"] is False
    assert all(
        item["result"]["evaluated_steps"]
        == outputs[0]["result"]["evaluated_steps"]
        for item in outputs
    )



def test_price_runup_gate_uses_raw_candle_history() -> None:
    candles = _candles(
        count=240,
        step=Decimal("0.1"),
    )
    gate = build_price_runup_gate(
        base_candles=candles,
        base_interval_minutes=1,
        lookback_minutes=60,
        max_runup_pct=Decimal("4"),
    )
    now = datetime(
        2026,
        1,
        1,
        2,
        0,
        tzinfo=timezone.utc,
    )
    current_price = Decimal("111.9")

    assert gate(
        {
            "now": now,
            "price": current_price,
        }
    ) is False

    relaxed = build_price_runup_gate(
        base_candles=candles,
        base_interval_minutes=1,
        lookback_minutes=60,
        max_runup_pct=Decimal("6"),
    )
    assert relaxed(
        {
            "now": now,
            "price": current_price,
        }
    ) is True


def test_runup_parameter_sweep_crosses_parameters_and_costs() -> None:
    candles = _candles(
        count=240,
        step=Decimal("0.5"),
    )
    candle_sets = {1: candles}
    prepared = prepare_multitimeframe_backtest(
        candle_sets=candle_sets,
        symbol="BTC/USD",
        base_interval_minutes=1,
        evaluation_interval_minutes=15,
        min_candles=40,
    )

    rows = run_runup_parameter_sweep(
        candle_sets=candle_sets,
        genome=_genome(),
        symbol="BTC/USD",
        base_interval_minutes=1,
        initial_capital_usd=Decimal("100"),
        evaluation_interval_minutes=15,
        history_candles=120,
        min_candles=40,
        prepared=prepared,
        mode=BacktestMode.FAITHFUL,
        lookbacks_minutes=(30, 60),
        max_runups_pct=(
            Decimal("1"),
            Decimal("2"),
        ),
        cost_scenarios=(
            ("free", Decimal("0"), Decimal("0")),
            (
                "paper",
                Decimal("40"),
                Decimal("5"),
            ),
        ),
    )

    assert len(rows) == 8
    assert {
        row["lookback_minutes"]
        for row in rows
    } == {30, 60}
    assert {
        row["cost_scenario"]
        for row in rows
    } == {"free", "paper"}


def test_runup_sweep_summary_aggregates_windows() -> None:
    rows = [
        {
            "lookback_minutes": 60,
            "max_runup_pct": "1.00",
            "cost_scenario": "paper",
            "return_pct": "2",
            "max_drawdown_pct": "3",
            "trade_count": 4,
        },
        {
            "lookback_minutes": 60,
            "max_runup_pct": "1.00",
            "cost_scenario": "paper",
            "return_pct": "-1",
            "max_drawdown_pct": "5",
            "trade_count": 6,
        },
    ]

    summary = summarize_runup_sweep(rows)

    assert len(summary) == 1
    item = summary[0]
    assert item["windows"] == 2
    assert item["positive_windows"] == 1
    assert item["mean_return_pct"] == "0.50000000"
    assert item["worst_return_pct"] == "-1.00000000"
    assert item["total_trades"] == 10



def _profile_snapshot(
    *,
    score: str,
    rsi: str,
    momentum: str,
    close: str = "100",
) -> dict:
    return {
        "score": score,
        "rsi_14": rsi,
        "macd": "1",
        "macd_histogram": "0.5",
        "atr_14": "2",
        "vwap_20": "99",
        "momentum_10_pct": momentum,
        "volatility_20_pct": "0.8",
        "support_20": "95",
        "resistance_20": "105",
        "close_price": close,
    }


def test_entry_indicator_profiles_match_trade_entry_time() -> None:
    first = datetime(
        2026,
        1,
        1,
        1,
        0,
        tzinfo=timezone.utc,
    )
    second = first + timedelta(minutes=15)
    prepared = type(
        "Prepared",
        (),
        {
            "evaluation_points": [
                (
                    {"close": "100"},
                    first,
                    {
                        1: _profile_snapshot(
                            score="0.4",
                            rsi="65",
                            momentum="1.2",
                        )
                    },
                ),
                (
                    {"close": "100"},
                    second,
                    {
                        1: _profile_snapshot(
                            score="0.2",
                            rsi="52",
                            momentum="0.1",
                        )
                    },
                ),
            ]
        },
    )()
    trades = [
        {
            "entry_time": first.isoformat(),
            "net_pnl_usd": "2",
        },
        {
            "entry_time": second.isoformat(),
            "net_pnl_usd": "-1",
        },
    ]

    result = analyze_entry_indicator_profiles(
        prepared=prepared,
        trade_audit=trades,
    )

    assert result["summary"]["trade_count"] == 2
    assert result["summary"]["winner_count"] == 1
    assert result["summary"]["loser_count"] == 1
    assert (
        result["summary"]["feature_summary"][
            "1m.rsi_14"
        ]["winner_mean"]
        == "65.00000000"
    )


def test_entry_indicator_summary_ranks_standardized_gap() -> None:
    samples = []
    for outcome, rsi, momentum in (
        ("winner", "70", "1.5"),
        ("winner", "72", "1.6"),
        ("loser", "50", "1.0"),
        ("loser", "52", "1.1"),
    ):
        samples.append(
            {
                "outcome": outcome,
                "timeframes": {
                    "15": {
                        "quant_score": "0.3",
                        "rsi_14": rsi,
                        "macd_pct": "0.1",
                        "macd_histogram_atr": "0.2",
                        "atr_pct": "1",
                        "momentum_10_pct": momentum,
                        "vwap_distance_pct": "0.5",
                        "volatility_20_pct": "1",
                        "support_distance_pct": "2",
                        "resistance_distance_pct": "3",
                        "range_position_pct": "40",
                    }
                },
            }
        )

    summary = summarize_entry_indicator_samples(
        samples
    )

    assert summary["winner_count"] == 2
    assert summary["loser_count"] == 2
    assert summary["top_separators"]
    assert (
        summary["feature_summary"][
            "15m.rsi_14"
        ]["mean_difference"]
        == "20.00000000"
    )


def test_entry_indicator_summary_marks_effect_unavailable() -> None:
    samples = [
        {
            "outcome": "winner",
            "timeframes": {
                "60": {
                    "quant_score": "0.4",
                    "rsi_14": "60",
                    "macd_pct": "0.1",
                    "macd_histogram_atr": "0.2",
                    "atr_pct": "1",
                    "momentum_10_pct": "0.5",
                    "vwap_distance_pct": "0.2",
                    "volatility_20_pct": "0.8",
                    "support_distance_pct": "2",
                    "resistance_distance_pct": "3",
                    "range_position_pct": "40",
                }
            },
        },
        {
            "outcome": "loser",
            "timeframes": {
                "60": {
                    "quant_score": "0.2",
                    "rsi_14": "50",
                    "macd_pct": "0.0",
                    "macd_histogram_atr": "0.1",
                    "atr_pct": "1",
                    "momentum_10_pct": "0.1",
                    "vwap_distance_pct": "0.0",
                    "volatility_20_pct": "0.8",
                    "support_distance_pct": "2",
                    "resistance_distance_pct": "3",
                    "range_position_pct": "40",
                }
            },
        },
    ]

    summary = summarize_entry_indicator_samples(
        samples
    )

    assert (
        summary["feature_summary"][
            "60m.rsi_14"
        ]["standardized_mean_difference"]
        is None
    )



def test_directional_hypotheses_report_replication() -> None:
    summary = {
        "feature_summary": {
            "5m.range_position_pct": {
                "winner_samples": 4,
                "loser_samples": 8,
                "winner_mean": "70",
                "loser_mean": "90",
                "mean_difference": "-20",
                "standardized_mean_difference": "-1.1",
            },
            "1m.rsi_14": {
                "winner_samples": 4,
                "loser_samples": 8,
                "winner_mean": "75",
                "loser_mean": "70",
                "mean_difference": "5",
                "standardized_mean_difference": "0.5",
            },
        }
    }

    result = evaluate_directional_hypotheses(
        summary=summary,
        hypotheses={
            "5m.range_position_pct": "winner_lower",
            "1m.rsi_14": "winner_higher",
        },
    )

    assert result["evaluated_count"] == 2
    assert result["replicated_count"] == 2
    assert result["replication_rate_pct"] == "100.00000000"


def test_directional_hypotheses_mark_small_groups() -> None:
    summary = {
        "feature_summary": {
            "60m.rsi_14": {
                "winner_samples": 1,
                "loser_samples": 10,
                "winner_mean": "50",
                "loser_mean": "60",
                "mean_difference": "-10",
                "standardized_mean_difference": None,
            }
        }
    }

    result = evaluate_directional_hypotheses(
        summary=summary,
        hypotheses={
            "60m.rsi_14": "winner_lower",
        },
    )

    assert result["evaluated_count"] == 0
    assert result["replicated_count"] == 0
    assert result["rows"][0]["status"] == (
        "insufficient_samples"
    )
    assert result["rows"][0]["replicated"] is None


def test_candidate_first_hit_profit_before_full_stop() -> None:
    start = datetime(
        2026,
        1,
        1,
        tzinfo=timezone.utc,
    )
    candles = [
        {
            "open_time": (
                start + timedelta(minutes=minute)
            ).isoformat(),
            "open": "100",
            "high": high,
            "low": low,
            "close": "100",
        }
        for minute, high, low in (
            (0, "101.2", "99.8"),
            (1, "101.4", "99.5"),
            (2, "101.1", "97.9"),
        )
    ]
    samples = analyze_candidate_first_hits(
        candidates=[
            {
                "time": start.isoformat(),
                "price": "100",
                "symbol": "BTC/USD",
                "regime": "mixed",
            }
        ],
        base_candles=candles,
        base_interval_minutes=1,
        initial_risk_pct=Decimal("0.02"),
        max_hold_minutes=10,
    )

    assert len(samples) == 1
    row = samples[0]
    assert (
        row["profit_before_full_stop"]["0.5R"]
        == "profit_first"
    )
    assert (
        row["profit_before_full_stop"]["1R"]
        == "stop_first"
    )
    assert row["profit_hit_minutes"]["0.5R"] == 1
    assert row["adverse_hit_minutes"]["1R"] == 3


def test_candidate_first_hit_same_candle_is_conservative() -> None:
    start = datetime(
        2026,
        1,
        1,
        tzinfo=timezone.utc,
    )
    candles = [
        {
            "open_time": start.isoformat(),
            "open": "100",
            "high": "102.1",
            "low": "97.9",
            "close": "100",
        }
    ]
    samples = analyze_candidate_first_hits(
        candidates=[
            {
                "time": start.isoformat(),
                "price": "100",
                "symbol": "BTC/USD",
                "regime": "ranging",
            }
        ],
        base_candles=candles,
        base_interval_minutes=1,
        initial_risk_pct=Decimal("0.02"),
        max_hold_minutes=10,
    )

    row = samples[0]
    assert (
        row["profit_before_full_stop"]["1R"]
        == "stop_first_same_candle"
    )
    assert (
        row["adverse_before_full_profit"]["1R"]
        == "adverse_first_same_candle"
    )


def test_candidate_first_hit_summary_groups_symbol_and_regime() -> None:
    samples = [
        {
            "symbol": "BTC/USD",
            "regime": "mixed",
            "horizon_truncated": False,
            "profit_hit_minutes": {
                "0.25R": 1,
                "0.5R": 2,
                "0.75R": None,
                "1R": None,
            },
            "adverse_hit_minutes": {
                "0.25R": 3,
                "0.5R": None,
                "1R": 4,
            },
            "profit_before_full_stop": {
                "0.25R": "profit_first",
                "0.5R": "profit_first",
                "0.75R": "stop_first",
                "1R": "stop_first",
            },
            "adverse_before_full_profit": {
                "0.25R": "adverse_first",
                "0.5R": "adverse_first",
                "1R": "adverse_first",
            },
        }
    ]

    summary = summarize_candidate_first_hits(
        samples
    )

    assert len(summary) == 1
    assert summary[0]["candidates"] == 1
    assert (
        summary[0][
            "profit_before_full_stop"
        ]["0.5R"]["profit_first_rate_pct"]
        == "100.00000000"
    )


def test_resistance_room_gate_uses_closest_local_resistance() -> None:
    gate = build_resistance_room_entry_gate(
        base_gate=lambda context: True,
        timeframes=(5, 15),
        min_distance_pct=Decimal("0.10"),
    )
    context = {
        "snapshots": {
            5: {
                "nearest_resistance_distance_pct": "0.08",
            },
            15: {
                "nearest_resistance_distance_pct": "0.30",
            },
        }
    }

    assert gate(context) is False

    context["snapshots"][5][
        "nearest_resistance_distance_pct"
    ] = "0.12"
    assert gate(context) is True


def test_room_bounce_gate_requires_room_range_macd_and_momentum() -> None:
    gate = build_room_bounce_entry_gate(
        base_gate=lambda context: True,
    )
    context = {
        "snapshots": {
            1: {
                "close_price": "100",
                "macd": "0.06",
                "momentum_10_pct": "0.16",
            },
            5: {
                "nearest_resistance_distance_pct": "0.20",
            },
            15: {
                "nearest_resistance_distance_pct": "0.20",
                "support_20": "90",
                "resistance_20": "101.2",
                "close_price": "100",
            },
        }
    }

    assert gate(context) is True

    context["snapshots"][15][
        "close_price"
    ] = "101.1"
    assert gate(context) is False


def test_trade_audit_entry_candidates_preserve_exact_risk() -> None:
    rows = trade_audit_entry_candidates(
        trade_audit=[
            {
                "entry_time": (
                    "2026-01-01T12:00:00+00:00"
                ),
                "entry_market_price_usd": "100",
                "stop_loss_price_usd": "98",
                "net_pnl_usd": "1",
                "exit_reason": "take_profit_exit",
                "entry_market_regime": {
                    "regime": "mixed"
                },
            }
        ],
        symbol="BTC/USD",
        month="2026-01",
    )

    assert len(rows) == 1
    assert rows[0]["one_r_usd"] == "2.00000000"
    assert rows[0]["source"] == "actual_entry"
    assert rows[0]["month"] == "2026-01"


def test_candidate_first_hit_uses_per_entry_r_override() -> None:
    start = datetime(
        2026,
        1,
        1,
        tzinfo=timezone.utc,
    )
    candles = [
        {
            "open_time": start.isoformat(),
            "open": "100",
            "high": "100.6",
            "low": "99.5",
            "close": "100",
        }
    ]
    samples = analyze_candidate_first_hits(
        candidates=[
            {
                "time": start.isoformat(),
                "price": "100",
                "one_r_usd": "1",
                "symbol": "BTC/USD",
                "regime": "mixed",
            }
        ],
        base_candles=candles,
        base_interval_minutes=1,
        initial_risk_pct=Decimal("0.02"),
        max_hold_minutes=10,
    )

    assert samples[0]["one_r_usd"] == "1.00000000"
    assert (
        samples[0][
            "profit_before_full_stop"
        ]["0.5R"]
        == "profit_first"
    )


def test_frozen_room_oos_summary_reports_paired_deltas() -> None:
    rows = [
        {
            "variant": "BASELINE",
            "return_pct": "-1",
            "max_drawdown_pct": "2",
            "trade_count": 10,
            "wins": 2,
            "losses": 8,
            "net_trade_pnl_usd": "-1",
            "entry_gate_rejections": 0,
        },
        {
            "variant": "ROOM_0_05pct",
            "return_pct": "-0.4",
            "max_drawdown_pct": "1",
            "trade_count": 6,
            "wins": 2,
            "losses": 4,
            "net_trade_pnl_usd": "-0.4",
            "entry_gate_rejections": 4,
        },
    ]

    result = summarize_frozen_room_oos(rows)

    assert result["frozen_rule"][
        "minimum_distance_pct"
    ] == "0.05000000"
    assert result["comparison"][
        "mean_return_delta_pct"
    ] == "0.60000000"
    assert result["comparison"][
        "mean_drawdown_delta_pct"
    ] == "-1.00000000"
    assert result["comparison"][
        "trade_count_delta"
    ] == -4


def test_collect_entry_structure_snapshots_marks_support_gate() -> None:
    now = datetime(
        2026,
        1,
        1,
        12,
        0,
        tzinfo=timezone.utc,
    )
    current = {
        "open_time": (
            "2026-01-01T11:59:00+00:00"
        ),
        "close": "100",
    }
    snapshots = {
        15: {
            "close_price": "100",
            "nearest_support": "99.6",
            "nearest_support_strength": "82",
            "nearest_support_distance_pct": "0.4",
            "nearest_resistance": "101",
            "nearest_resistance_strength": "65",
            "nearest_resistance_distance_pct": "1",
            "support_levels": [
                {
                    "price": 99.6,
                    "zone_low": 99.5,
                    "zone_high": 99.7,
                    "strength": 82,
                    "strength_label": "strong",
                    "distance_pct": 0.4,
                    "touches": 3,
                    "role_reversal": True,
                    "source": "pivot_cluster",
                }
            ],
            "resistance_levels": [],
            "market_structure_version": (
                "pivot-cluster-v1"
            ),
        },
        60: {
            "close_price": "100",
            "nearest_support": "97",
            "nearest_support_strength": "75",
            "nearest_support_distance_pct": "3",
            "nearest_resistance": "103",
            "nearest_resistance_strength": "70",
            "nearest_resistance_distance_pct": "3",
            "support_levels": [],
            "resistance_levels": [],
        },
    }
    prepared = PreparedMultitimeframeBacktest(
        symbol="BTC/USD",
        base_interval_minutes=1,
        evaluation_interval_minutes=15,
        history_candles=120,
        min_candles=40,
        ordered_sets={1: [current]},
        evaluation_points=[
            (current, now, snapshots),
        ],
        quant_snapshot_computations=0,
        vwap_estimated=False,
        evaluation_start=None,
        evaluation_end=None,
    )
    rows = collect_entry_structure_snapshots(
        prepared=prepared,
        trade_audit=[
            {
                "entry_time": now.isoformat(),
                "entry_market_price_usd": "100",
                "net_pnl_usd": "1.25",
                "exit_reason": "signal_exit",
            }
        ],
    )

    assert len(rows) == 1
    assert rows[0][
        "qualifying_support_timeframes"
    ] == [15]
    fifteen = rows[0]["timeframes"]["15"]
    assert fifteen["nearest_support"][
        "price_usd"
    ] == "99.60000000"
    assert fifteen["nearest_support"][
        "entry_gate_qualified"
    ] is True
    assert fifteen["support_levels"][0][
        "touches"
    ] == 3
    assert rows[0]["timeframes"]["60"][
        "nearest_support"
    ]["entry_gate_qualified"] is False
