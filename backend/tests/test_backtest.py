from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.domain.models import BacktestMode, TradeAction
from app.services.backtest import (
    _detect_intrabar_protective_exit,
    _post_exit_metrics,
    _trade_path_metrics,
    prepare_multitimeframe_backtest,
    quant_only_strategy_score,
    run_backtest,
    run_multitimeframe_backtest,
    slice_prepared_multitimeframe_backtest,
    weighted_timeframe_score,
)
from app.services.strategy_registry import (
    TREND_PULLBACK_RESEARCH_GENOME,
    StrategySignal,
)


def _candles(
    count: int = 120,
    *,
    interval_minutes: int = 15,
    end: datetime | None = None,
) -> list[dict[str, str | int]]:
    if end is None:
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    else:
        start = end - timedelta(minutes=interval_minutes * count)

    rows: list[dict[str, str | int]] = []
    for index in range(count):
        price = Decimal("100") + Decimal(index) * Decimal("0.5")
        rows.append(
            {
                "open_time": (
                    start + timedelta(minutes=interval_minutes * index)
                ).isoformat(),
                "open": str(price),
                "high": str(price + Decimal("0.8")),
                "low": str(price - Decimal("0.4")),
                "close": str(price + Decimal("0.4")),
                "vwap": str(price + Decimal("0.2")),
                "volume_base": str(100 + index),
                "trade_count": 100 + index,
            }
        )
    return rows


def _genome() -> dict:
    return {
        "trading_style": "day",
        "entry_threshold": 0.10,
        "exit_threshold": 0.10,
        "min_confidence": 0.10,
        "risk_per_trade_pct": 0.01,
        "max_position_pct": 0.25,
        "stop_loss_pct": 0.02,
        "take_profit_rr": 4.0,
        "max_drawdown_pct": 0.50,
        "cooldown_minutes": 5,
    }


def test_backtest_runs_same_risk_and_paper_execution() -> None:
    result = run_backtest(
        candles=_candles(),
        genome=_genome(),
        symbol="BTC/USD",
        interval_minutes=15,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        assumed_ai_cost_per_15m_usd=Decimal("0"),
    )

    assert result["signal_source"] == "historical_quant_only"
    assert result["trade_count"] >= 1
    assert Decimal(result["ending_net_equity_usd"]) > Decimal("100")


def test_backtest_separates_assumed_ai_cost_from_trade_returns() -> None:
    without_cost = run_backtest(
        candles=_candles(),
        genome=_genome(),
        symbol="BTC/USD",
        interval_minutes=15,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        assumed_ai_cost_per_15m_usd=Decimal("0"),
    )
    with_cost = run_backtest(
        candles=_candles(),
        genome=_genome(),
        symbol="BTC/USD",
        interval_minutes=15,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        assumed_ai_cost_per_15m_usd=Decimal("0.001"),
    )

    assert Decimal(with_cost["ai_cost_usd"]) > 0
    assert with_cost["ending_net_equity_usd"] == without_cost["ending_net_equity_usd"]
    assert with_cost["return_pct"] == without_cost["return_pct"]
    assert with_cost["max_drawdown_pct"] == without_cost["max_drawdown_pct"]
    assert with_cost["equity_metric_version"] == "trading-excluding-ai-v2"


def test_weighted_timeframe_score_uses_genome_weights() -> None:
    snapshots = {
        1: {"score": 1.0},
        5: {"score": 0.5},
        15: {"score": -0.5},
        60: {"score": -1.0},
    }
    short = weighted_timeframe_score(
        snapshots=snapshots,
        genome={
            "timeframe_weights": {
                "1": 0.6,
                "5": 0.3,
                "15": 0.1,
                "60": 0.0,
            }
        },
    )
    long = weighted_timeframe_score(
        snapshots=snapshots,
        genome={
            "timeframe_weights": {
                "1": 0.0,
                "5": 0.1,
                "15": 0.3,
                "60": 0.6,
            }
        },
    )

    assert short > 0
    assert long < 0


def test_multitimeframe_backtest_aligns_closed_candles() -> None:
    end = datetime(2026, 1, 10, tzinfo=timezone.utc)
    candle_sets = {
        1: _candles(180, interval_minutes=1, end=end),
        5: _candles(180, interval_minutes=5, end=end),
        15: _candles(180, interval_minutes=15, end=end),
        60: _candles(180, interval_minutes=60, end=end),
    }
    genome = {
        **_genome(),
        "timeframe_weights": {
            "1": 0.4,
            "5": 0.3,
            "15": 0.2,
            "60": 0.1,
        },
    }

    result = run_multitimeframe_backtest(
        candle_sets=candle_sets,
        genome=genome,
        symbol="BTC/USD",
        base_interval_minutes=1,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        assumed_ai_cost_per_15m_usd=Decimal("0"),
    )

    assert (
        result["signal_source"]
        == "historical_multitimeframe_quant_faithful"
    )
    assert result["timeframes"] == [1, 5, 15, 60]
    assert result["evaluated_steps"] > 0
    assert set(result["latest_timeframe_scores"]) == {
        "1",
        "5",
        "15",
        "60",
    }


def test_quant_only_score_preserves_live_component_weighting() -> None:
    score = quant_only_strategy_score(
        quant_score=Decimal("0.6"),
        genome={
            "weights": {
                "quant": 1.5,
                "news": 0.5,
                "macro": 0.3,
                "chief": 0.9,
            }
        },
    )

    assert score == Decimal("0.28125")


def test_multitimeframe_backtest_uses_intelligence_cadence() -> None:
    end = datetime(2026, 1, 10, tzinfo=timezone.utc)
    candle_sets = {
        1: _candles(180, interval_minutes=1, end=end),
        5: _candles(180, interval_minutes=5, end=end),
        15: _candles(180, interval_minutes=15, end=end),
        60: _candles(180, interval_minutes=60, end=end),
    }
    genome = {
        **_genome(),
        "weights": {
            "quant": 1.0,
            "news": 1.0,
            "macro": 1.0,
            "chief": 1.0,
        },
        "timeframe_weights": {
            "1": 0.4,
            "5": 0.3,
            "15": 0.2,
            "60": 0.1,
        },
    }

    result = run_multitimeframe_backtest(
        candle_sets=candle_sets,
        genome=genome,
        symbol="BTC/USD",
        base_interval_minutes=1,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        assumed_ai_cost_per_15m_usd=Decimal("0.01"),
        evaluation_interval_minutes=15,
    )

    assert result["evaluation_interval_minutes"] == 15
    assert result["evaluated_steps"] < 20
    assert Decimal(result["ai_cost_usd"]) == (
        Decimal(result["evaluated_steps"]) * Decimal("0.01")
    )


def test_research_mode_scores_genome_unless_raw_quant_is_explicit() -> None:
    # replay-decision-semantics-v2: RESEARCH scores the genome exactly like
    # FAITHFUL. Raw normalized Quant (the pre-v2 RESEARCH behavior) now
    # requires the explicit research_raw_quant_score opt-out.
    end = datetime(2026, 1, 10, tzinfo=timezone.utc)
    candle_sets = {
        1: _candles(180, interval_minutes=1, end=end),
        5: _candles(180, interval_minutes=5, end=end),
        15: _candles(180, interval_minutes=15, end=end),
        60: _candles(180, interval_minutes=60, end=end),
    }
    genome = {
        **_genome(),
        "weights": {
            "quant": 0.5,
            "news": 2.0,
            "macro": 2.0,
            "chief": 2.0,
        },
        "timeframe_weights": {
            "1": 0.4,
            "5": 0.3,
            "15": 0.2,
            "60": 0.1,
        },
    }

    faithful = run_multitimeframe_backtest(
        candle_sets=candle_sets,
        genome=genome,
        symbol="BTC/USD",
        base_interval_minutes=1,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        mode=BacktestMode.FAITHFUL,
    )
    research = run_multitimeframe_backtest(
        candle_sets=candle_sets,
        genome=genome,
        symbol="BTC/USD",
        base_interval_minutes=1,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        mode=BacktestMode.RESEARCH,
    )
    raw = run_multitimeframe_backtest(
        candle_sets=candle_sets,
        genome=genome,
        symbol="BTC/USD",
        base_interval_minutes=1,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        mode=BacktestMode.RESEARCH,
        research_raw_quant_score=True,
    )

    assert faithful["backtest_mode"] == "faithful"
    assert research["backtest_mode"] == "research"
    assert (
        research["score_diagnostics"]["strategy_score_max"]
        == faithful["score_diagnostics"]["strategy_score_max"]
    )
    assert (
        research["signal_source"]
        == "historical_multitimeframe_weighted_research"
    )
    assert (
        Decimal(raw["score_diagnostics"]["strategy_score_max"])
        > Decimal(
            faithful["score_diagnostics"]["strategy_score_max"]
        )
    )
    assert raw["signal_source"] == (
        "historical_multitimeframe_quant_research"
    )
    assert raw["replay_decision_semantics"][
        "research_raw_quant_score"
    ] is True


def test_backtest_reports_score_diagnostics() -> None:
    result = run_backtest(
        candles=_candles(),
        genome=_genome(),
        symbol="BTC/USD",
        interval_minutes=15,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
    )

    diagnostics = result["score_diagnostics"]
    assert "strategy_score_max" in diagnostics
    assert "closest_entry_gap" in diagnostics
    assert diagnostics["entry_signal_count"] >= 0


def test_prepared_backtest_reuses_quant_snapshots_across_modes() -> None:
    end = datetime(2026, 1, 10, tzinfo=timezone.utc)
    candle_sets = {
        1: _candles(180, interval_minutes=1, end=end),
        5: _candles(180, interval_minutes=5, end=end),
        15: _candles(180, interval_minutes=15, end=end),
        60: _candles(180, interval_minutes=60, end=end),
    }
    genome = {
        **_genome(),
        "weights": {
            "quant": 1.0,
            "news": 1.0,
            "macro": 1.0,
            "chief": 1.0,
        },
        "timeframe_weights": {
            "1": 0.4,
            "5": 0.3,
            "15": 0.2,
            "60": 0.1,
        },
    }

    prepared = prepare_multitimeframe_backtest(
        candle_sets=candle_sets,
        symbol="BTC/USD",
        base_interval_minutes=1,
        evaluation_interval_minutes=15,
    )

    faithful = run_multitimeframe_backtest(
        candle_sets=candle_sets,
        genome=genome,
        symbol="BTC/USD",
        base_interval_minutes=1,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        evaluation_interval_minutes=15,
        mode=BacktestMode.FAITHFUL,
        prepared=prepared,
    )
    research = run_multitimeframe_backtest(
        candle_sets=candle_sets,
        genome=genome,
        symbol="BTC/USD",
        base_interval_minutes=1,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        evaluation_interval_minutes=15,
        mode=BacktestMode.RESEARCH,
        prepared=prepared,
    )

    assert faithful["evaluated_steps"] == research["evaluated_steps"]
    assert faithful["quant_precomputed"] is True
    assert (
        faithful["quant_snapshot_computations"]
        == prepared.quant_snapshot_computations
    )
    assert (
        prepared.quant_snapshot_computations
        < faithful["evaluated_steps"] * 4
    )


def test_backtest_progress_reports_completion() -> None:
    end = datetime(2026, 1, 10, tzinfo=timezone.utc)
    candle_sets = {
        1: _candles(180, interval_minutes=1, end=end),
        5: _candles(180, interval_minutes=5, end=end),
        15: _candles(180, interval_minutes=15, end=end),
        60: _candles(180, interval_minutes=60, end=end),
    }
    events: list[dict] = []

    prepared = prepare_multitimeframe_backtest(
        candle_sets=candle_sets,
        symbol="BTC/USD",
        base_interval_minutes=1,
        evaluation_interval_minutes=15,
        progress_callback=events.append,
        progress_every=2,
    )

    assert events[0]["phase"] == "quant_precompute"
    assert events[0]["completed"] == 0
    assert events[-1]["completed"] == len(
        prepared.evaluation_points
    )
    assert events[-1]["percent"] == 100.0



def test_prepared_backtest_uses_exact_evaluation_window() -> None:
    end = datetime(2026, 1, 10, tzinfo=timezone.utc)
    start = end - timedelta(days=1)
    candle_sets = {
        1: _candles(3000, interval_minutes=1, end=end),
        5: _candles(1000, interval_minutes=5, end=end),
        15: _candles(500, interval_minutes=15, end=end),
        60: _candles(100, interval_minutes=60, end=end),
    }

    prepared = prepare_multitimeframe_backtest(
        candle_sets=candle_sets,
        symbol="BTC/USD",
        base_interval_minutes=1,
        evaluation_interval_minutes=15,
        evaluation_start=start,
        evaluation_end=end,
    )

    assert len(prepared.evaluation_points) == 96
    assert prepared.evaluation_start == start
    assert prepared.evaluation_end == end
    first_now = prepared.evaluation_points[0][1]
    last_now = prepared.evaluation_points[-1][1]
    assert first_now > start
    assert last_now <= end


def test_backtest_trade_audit_matches_closed_trades() -> None:
    result = run_backtest(
        candles=_candles(count=180),
        genome=_genome(),
        symbol="BTC/USD",
        interval_minutes=15,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("40"),
        slippage_bps=Decimal("5"),
        assumed_ai_cost_per_15m_usd=Decimal("0"),
    )

    assert len(result["trade_audit"]) == result["trade_count"]
    assert sum(result["exit_reason_counts"].values()) == (
        result["trade_count"]
    )
    assert result["wins"] + result["losses"] == result["trade_count"]

    trade = result["trade_audit"][0]
    assert trade["entry_time"]
    assert trade["exit_time"]
    assert trade["exit_reason"]
    assert "entry_score" in trade
    assert "exit_score" in trade
    assert "holding_minutes" in trade
    assert "gross_pnl_usd" in trade
    assert "exchange_fee_usd" in trade
    assert "slippage_cost_usd" in trade
    assert "net_pnl_usd" in trade



def test_entry_gate_can_block_candidate_entries() -> None:
    end = datetime(2026, 1, 10, tzinfo=timezone.utc)
    candle_sets = {
        1: _candles(240, interval_minutes=1, end=end),
    }
    genome = {
        **_genome(),
        "weights": {
            "quant": 1.0,
            "news": 0.0,
            "macro": 0.0,
            "chief": 0.0,
        },
        "timeframe_weights": {"1": 1.0},
    }

    baseline = run_multitimeframe_backtest(
        candle_sets=candle_sets,
        genome=genome,
        symbol="BTC/USD",
        base_interval_minutes=1,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        evaluation_interval_minutes=15,
    )
    blocked = run_multitimeframe_backtest(
        candle_sets=candle_sets,
        genome=genome,
        symbol="BTC/USD",
        base_interval_minutes=1,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        evaluation_interval_minutes=15,
        entry_gate=lambda context: False,
    )

    assert baseline["trade_count"] >= 1
    assert blocked["trade_count"] == 0
    assert blocked["entry_gate_enabled"] is True
    assert blocked["entry_gate_rejections"] >= 1


def test_entry_risk_plan_can_reject_candidate_entries() -> None:
    end = datetime(2026, 1, 10, tzinfo=timezone.utc)
    candle_sets = {
        1: _candles(count=1800, interval_minutes=1, end=end),
        5: _candles(count=360, interval_minutes=5, end=end),
        15: _candles(count=180, interval_minutes=15, end=end),
        60: _candles(count=80, interval_minutes=60, end=end),
    }
    result = run_multitimeframe_backtest(
        candle_sets=candle_sets,
        genome=_genome(),
        symbol="BTC/USD",
        base_interval_minutes=1,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        mode=BacktestMode.RESEARCH,
        min_candles=40,
        entry_risk_plan=lambda context: {
            "approved": False,
            "reason": "research_reject",
        },
    )

    assert result["trade_count"] == 0
    assert result["entry_risk_plan_enabled"] is True
    assert result["entry_risk_plan_rejections"] >= 1


def test_entry_risk_plan_is_written_to_trade_audit() -> None:
    end = datetime(2026, 1, 10, tzinfo=timezone.utc)
    candle_sets = {
        1: _candles(count=1800, interval_minutes=1, end=end),
        5: _candles(count=360, interval_minutes=5, end=end),
        15: _candles(count=180, interval_minutes=15, end=end),
        60: _candles(count=80, interval_minutes=60, end=end),
    }
    result = run_multitimeframe_backtest(
        candle_sets=candle_sets,
        genome=_genome(),
        symbol="BTC/USD",
        base_interval_minutes=1,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        mode=BacktestMode.RESEARCH,
        min_candles=40,
        entry_risk_plan=lambda context: {
            "approved": True,
            "reason": "approved_structure_risk_plan",
            "stop_loss_price_usd": (
                Decimal(str(context["price"])) * Decimal("0.98")
            ),
            "take_profit_price_usd": (
                Decimal(str(context["price"])) * Decimal("1.04")
            ),
            "stop_loss_pct": Decimal("0.02"),
            "take_profit_rr": Decimal("2"),
            "reward_risk": Decimal("2"),
        },
    )

    assert result["trade_count"] >= 1
    first = result["trade_audit"][0]
    assert first["entry_risk_plan"]["reason"] == (
        "approved_structure_risk_plan"
    )
    assert first["entry_risk_plan"]["reward_risk"] == "2"


def test_dynamic_stop_distance_drives_risk_based_position_size() -> None:
    end = datetime(2026, 1, 10, tzinfo=timezone.utc)
    candle_sets = {
        1: _candles(count=1800, interval_minutes=1, end=end),
    }
    genome = {
        **_genome(),
        "weights": {
            "quant": 1.0,
            "news": 0.0,
            "macro": 0.0,
            "chief": 0.0,
        },
        "timeframe_weights": {"1": 1.0},
        "entry_cash_pct": 1.0,
        "max_position_pct": 1.0,
        "risk_per_trade_pct": 0.01,
    }

    def risk_plan(stop_pct: Decimal):
        def plan(context):
            price = Decimal(str(context["price"]))
            return {
                "approved": True,
                "reason": "dynamic_stop_test",
                "stop_loss_price_usd": (
                    price * (Decimal("1") - stop_pct)
                ),
                "take_profit_price_usd": (
                    price * (Decimal("1") + stop_pct)
                ),
                "stop_loss_pct": stop_pct,
                "take_profit_rr": Decimal("1"),
                "reward_risk": Decimal("1"),
            }
        return plan

    narrow = run_multitimeframe_backtest(
        candle_sets=candle_sets,
        genome=genome,
        symbol="BTC/USD",
        base_interval_minutes=1,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        evaluation_interval_minutes=15,
        mode=BacktestMode.RESEARCH,
        entry_risk_plan=risk_plan(Decimal("0.01")),
    )
    wide = run_multitimeframe_backtest(
        candle_sets=candle_sets,
        genome=genome,
        symbol="BTC/USD",
        base_interval_minutes=1,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        evaluation_interval_minutes=15,
        mode=BacktestMode.RESEARCH,
        entry_risk_plan=risk_plan(Decimal("0.04")),
    )

    assert narrow["trade_count"] >= 1
    assert wide["trade_count"] >= 1
    narrow_quantity = Decimal(
        narrow["trade_audit"][0]["quantity"]
    )
    wide_quantity = Decimal(
        wide["trade_audit"][0]["quantity"]
    )
    assert narrow_quantity > wide_quantity


def test_intrabar_stop_uses_low_even_when_close_is_above_stop() -> None:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = [
        {
            "open_time": start.isoformat(),
            "open": "101",
            "high": "102",
            "low": "99",
            "close": "101",
        }
    ]
    close_times = [
        start + timedelta(minutes=1)
    ]

    hit = _detect_intrabar_protective_exit(
        base_candles=candles,
        base_close_times=close_times,
        after=start,
        through=close_times[0],
        stop_loss=Decimal("100"),
        take_profit=Decimal("104"),
    )

    assert hit is not None
    assert hit["reason"] == "stop_loss_exit"
    assert hit["market_price_usd"] == Decimal("100")


def test_intrabar_both_touched_uses_conservative_stop_first() -> None:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = [
        {
            "open_time": start.isoformat(),
            "open": "101",
            "high": "105",
            "low": "99",
            "close": "103",
        }
    ]
    close_times = [
        start + timedelta(minutes=1)
    ]

    hit = _detect_intrabar_protective_exit(
        base_candles=candles,
        base_close_times=close_times,
        after=start,
        through=close_times[0],
        stop_loss=Decimal("100"),
        take_profit=Decimal("104"),
    )

    assert hit is not None
    assert hit["reason"] == "stop_loss_exit"
    assert hit["both_touched"] is True
    assert hit["tie_break_rule"] == (
        "stop_first_conservative"
    )


def test_trade_path_and_post_exit_metrics_use_base_candle_extremes() -> None:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = []
    for minute, values in enumerate(
        (
            ("100", "102", "99", "101"),
            ("101", "103", "100", "102"),
            ("102", "104", "101", "103"),
            ("103", "105", "102", "104"),
        )
    ):
        open_price, high, low, close = values
        candles.append(
            {
                "open_time": (
                    start + timedelta(minutes=minute)
                ).isoformat(),
                "open": open_price,
                "high": high,
                "low": low,
                "close": close,
            }
        )
    close_times = [
        start + timedelta(minutes=index + 1)
        for index in range(len(candles))
    ]
    trade = {
        "entry_time": start.isoformat(),
        "exit_time": (
            start + timedelta(minutes=2)
        ).isoformat(),
        "entry_fill_price_usd": "100",
        "entry_market_price_usd": "100",
        "exit_fill_price_usd": "102",
        "exit_market_price_usd": "102",
        "stop_loss_price_usd": "98",
        "exit_reason": "signal_exit",
    }

    path = _trade_path_metrics(
        trade=trade,
        base_candles=candles,
        base_close_times=close_times,
    )
    post = _post_exit_metrics(
        trade=trade,
        base_candles=candles,
        base_close_times=close_times,
        horizons_minutes=(1, 2),
    )

    assert path["mfe_pct"] == "3.00000000"
    assert path["mae_pct"] == "1.00000000"
    assert path["mfe_r"] == "1.50000000"
    assert path["mae_r"] == "0.50000000"
    assert post["1"]["available"] is True
    assert post["2"]["available"] is True
    assert Decimal(post["2"]["close_return_pct"]) > 0


def test_prepared_backtest_slice_reuses_existing_points() -> None:
    end = datetime(2026, 1, 10, tzinfo=timezone.utc)
    start = end - timedelta(days=2)
    candles = {
        1: _candles(
            4000,
            interval_minutes=1,
            end=end,
        ),
    }
    prepared = prepare_multitimeframe_backtest(
        candle_sets=candles,
        symbol="BTC/USD",
        base_interval_minutes=1,
        evaluation_interval_minutes=15,
        evaluation_start=start,
        evaluation_end=end,
        min_candles=40,
    )
    month_like_start = end - timedelta(days=1)
    sliced = slice_prepared_multitimeframe_backtest(
        prepared=prepared,
        evaluation_start=month_like_start,
        evaluation_end=end,
    )

    assert sliced.ordered_sets is prepared.ordered_sets
    assert sliced.quant_snapshot_computations == 0
    assert len(sliced.evaluation_points) == 96
    assert all(
        now > month_like_start and now <= end
        for _, now, _ in sliced.evaluation_points
    )


def test_prepared_backtest_slice_rejects_empty_window() -> None:
    end = datetime(2026, 1, 10, tzinfo=timezone.utc)
    candles = {
        1: _candles(
            300,
            interval_minutes=1,
            end=end,
        ),
    }
    prepared = prepare_multitimeframe_backtest(
        candle_sets=candles,
        symbol="BTC/USD",
        base_interval_minutes=1,
        evaluation_interval_minutes=15,
        min_candles=40,
    )

    future = end + timedelta(days=1)
    try:
        slice_prepared_multitimeframe_backtest(
            prepared=prepared,
            evaluation_start=future,
            evaluation_end=(
                future + timedelta(days=1)
            ),
        )
    except ValueError as exc:
        assert "no evaluation points" in str(exc)
    else:
        raise AssertionError(
            "Expected empty prepared slice to fail"
        )



def test_registered_trend_pullback_uses_context_timeframes() -> None:
    end = datetime(2026, 6, 30, tzinfo=timezone.utc)
    candle_sets = {
        interval: _candles(
            180,
            interval_minutes=interval,
            end=end,
        )
        for interval in (1, 5, 15, 60, 240, 1440)
    }

    result = run_multitimeframe_backtest(
        candle_sets=candle_sets,
        genome=TREND_PULLBACK_RESEARCH_GENOME,
        symbol="BTC/USD",
        base_interval_minutes=1,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        mode=BacktestMode.RESEARCH,
        min_candles=40,
    )

    assert result["strategy_type"] == "trend_pullback_v1"
    assert result["strategy_research_only"] is True
    assert result["timeframes"] == [1, 5, 15, 60]
    assert result["context_timeframes"] == [
        1,
        5,
        15,
        60,
        240,
        1440,
    ]
    assert result["signal_source"] == (
        "historical_registered_trend_pullback_v1"
    )


def test_registered_trend_pullback_rejects_faithful_mode() -> None:
    end = datetime(2026, 6, 30, tzinfo=timezone.utc)
    candle_sets = {
        interval: _candles(
            60,
            interval_minutes=interval,
            end=end,
        )
        for interval in (1, 5, 15, 60, 240, 1440)
    }

    with pytest.raises(
        ValueError,
        match="research-only",
    ):
        run_multitimeframe_backtest(
            candle_sets=candle_sets,
            genome=TREND_PULLBACK_RESEARCH_GENOME,
            symbol="BTC/USD",
            base_interval_minutes=1,
            initial_capital_usd=Decimal("100"),
            fee_bps=Decimal("0"),
            slippage_bps=Decimal("0"),
            mode=BacktestMode.FAITHFUL,
            min_candles=40,
        )


def test_research_rule_spec_runs_in_existing_backtest_engine() -> None:
    candle_sets = {
        15: _candles(
            120,
            interval_minutes=15,
        )
    }
    genome = {
        "lineage": "video-rule-backtest",
        "strategy_type": "research_rule_spec_v1",
        "trading_style": "day",
        "min_confidence": 0.35,
        "risk_per_trade_pct": 0.01,
        "max_position_pct": 0.20,
        "stop_loss_pct": 0.02,
        "take_profit_rr": 2.0,
        "max_drawdown_pct": 0.20,
        "cooldown_minutes": 30,
        "rule_spec": {
            "version": "research_rule_spec_v1",
            "direction": "long",
            "entry_logic": "all",
            "exit_logic": "any",
            "required_features": [],
            "entry_rules": [
                {
                    "timeframe_minutes": 15,
                    "feature": "candle_color",
                    "operator": "eq",
                    "value": "bullish",
                }
            ],
            "exit_rules": [],
        },
    }

    result = run_multitimeframe_backtest(
        candle_sets=candle_sets,
        genome=genome,
        symbol="BTC/USD",
        base_interval_minutes=15,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        mode=BacktestMode.RESEARCH,
        evaluation_interval_minutes=15,
    )

    assert result["strategy_type"] == (
        "research_rule_spec_v1"
    )
    assert result["strategy_research_only"] is True
    assert result["signal_source"] == (
        "historical_registered_research_rule_spec_v1"
    )
    assert result["trade_count"] >= 1
    assert result["score_diagnostics"][
        "entry_signal_count"
    ] >= 1
    first_trade = result["trade_audit"][0]
    exit_snapshot = first_trade["exit_strategy_snapshot"]
    assert exit_snapshot["strategy_type"] == (
        "research_rule_spec_v1"
    )
    assert exit_snapshot["audit"]["point_in_time"] is True
    assert exit_snapshot["audit"]["as_of"] == (
        first_trade["exit_time"]
    )


def test_intrabar_exit_strategy_snapshot_uses_only_closed_candles() -> None:
    candle_sets = {
        1: _candles(
            240,
            interval_minutes=1,
        )
    }
    genome = {
        "lineage": "exit-snapshot-no-lookahead",
        "strategy_type": "research_rule_spec_v1",
        "trading_style": "day",
        "weights": {
            "quant": 1.0,
            "news": 0.0,
            "macro": 0.0,
            "chief": 0.0,
        },
        "timeframe_weights": {"1": 1.0},
        "min_confidence": 0.10,
        "risk_per_trade_pct": 0.01,
        "max_position_pct": 0.20,
        "stop_loss_pct": 0.02,
        "take_profit_rr": 0.10,
        "max_drawdown_pct": 0.50,
        "cooldown_minutes": 0,
        "rule_spec": {
            "version": "research_rule_spec_v1",
            "direction": "long",
            "entry_logic": "all",
            "exit_logic": "any",
            "required_features": [],
            "entry_rules": [
                {
                    "timeframe_minutes": 1,
                    "feature": "candle_color",
                    "operator": "eq",
                    "value": "bullish",
                }
            ],
            "exit_rules": [
                {
                    "timeframe_minutes": 1,
                    "feature": "candle_color",
                    "operator": "eq",
                    "value": "bearish",
                }
            ],
        },
    }

    result = run_multitimeframe_backtest(
        candle_sets=candle_sets,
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
    )

    trade = next(
        item
        for item in result["trade_audit"]
        if item["exit_reason"] == "take_profit_exit"
    )
    snapshot = trade["exit_strategy_snapshot"]
    audit = snapshot["audit"]
    exit_time = datetime.fromisoformat(
        trade["exit_time"].replace("Z", "+00:00")
    )

    assert audit["point_in_time"] is True
    assert audit["source"] == (
        "exit_time_closed_candle_replay"
    )
    assert audit["as_of"] == trade["exit_time"]
    assert snapshot["exit_rules"]
    assert snapshot["exit_rules"][0]["passed"] is False

    for interval, closed_at in (
        audit["source_candle_close_times"].items()
    ):
        candle_close = datetime.fromisoformat(
            str(closed_at).replace("Z", "+00:00")
        )
        assert candle_close <= exit_time
        opened_at = datetime.fromisoformat(
            str(
                audit["source_candle_open_times"][
                    interval
                ]
            ).replace("Z", "+00:00")
        )
        assert (
            opened_at
            + timedelta(minutes=int(interval))
            <= exit_time
        )


def test_prepared_quant_snapshots_ignore_future_candle_mutations() -> None:
    end = datetime(2026, 1, 10, tzinfo=timezone.utc)
    cutoff = end - timedelta(hours=1)
    candle_sets = {
        15: _candles(
            120,
            interval_minutes=15,
            end=end,
        )
    }
    future_mutated = deepcopy(candle_sets)
    for candle in future_mutated[15]:
        opened = datetime.fromisoformat(
            str(candle["open_time"]).replace("Z", "+00:00")
        )
        if opened >= cutoff:
            candle["open"] = "999999"
            candle["high"] = "1000000"
            candle["low"] = "1"
            candle["close"] = "999999"
            candle["vwap"] = "999999"
            candle["volume_base"] = "999999999"

    kwargs = {
        "symbol": "BTC/USD",
        "base_interval_minutes": 15,
        "evaluation_interval_minutes": 15,
        "evaluation_start": cutoff - timedelta(hours=4),
        "evaluation_end": cutoff,
        "history_candles": 60,
        "min_candles": 40,
    }
    baseline = prepare_multitimeframe_backtest(
        candle_sets=candle_sets,
        **kwargs,
    )
    contaminated = prepare_multitimeframe_backtest(
        candle_sets=future_mutated,
        **kwargs,
    )

    assert len(baseline.evaluation_points) == len(
        contaminated.evaluation_points
    )
    for baseline_point, contaminated_point in zip(
        baseline.evaluation_points,
        contaminated.evaluation_points,
    ):
        assert baseline_point[1] == contaminated_point[1]
        baseline_snapshots = deepcopy(baseline_point[2])
        contaminated_snapshots = deepcopy(
            contaminated_point[2]
        )
        for snapshots in (
            baseline_snapshots,
            contaminated_snapshots,
        ):
            for snapshot in snapshots.values():
                snapshot.pop("calculated_at", None)
        assert baseline_snapshots == contaminated_snapshots


def test_history_feature_context_contains_only_closed_candles(
    monkeypatch,
) -> None:
    import app.services.backtest as backtest_module

    end = datetime(2026, 1, 10, tzinfo=timezone.utc)
    candle_sets = {
        15: _candles(
            120,
            interval_minutes=15,
            end=end,
        )
    }
    history_spec = {
        "feature_key": "sweep_reclaim",
        "mode": "stateful_sequence",
        "value_type": "boolean",
        "primitive_features": [
            "candle_low",
            "candle_close",
        ],
        "history_spec": {
            "lookback_bars": 6,
            "parameter_provenance": {
                "source": "source_evidence",
                "segment_indexes": [0],
            },
            "sequence": [
                {
                    "condition": {
                        "op": "lt",
                        "args": [
                            {"field": "candle_low"},
                            {
                                "rolling": {
                                    "op": "min",
                                    "field": "candle_low",
                                    "lookback": 3,
                                    "offset": 1,
                                }
                            },
                        ],
                    }
                },
                {
                    "condition": {
                        "op": "gt",
                        "args": [
                            {"field": "candle_close"},
                            {"lag": {"field": "candle_close", "bars": 1}},
                        ],
                    }
                },
            ],
        },
    }
    genome = {
        "lineage": "no-lookahead-history-test",
        "strategy_type": "research_rule_spec_v1",
        "trading_style": "day",
        "weights": {
            "quant": 1.0,
            "news": 0.0,
            "macro": 0.0,
            "chief": 0.0,
        },
        "timeframe_weights": {"15": 1.0},
        "entry_threshold": 0.10,
        "exit_threshold": 0.10,
        "min_confidence": 0.10,
        "risk_per_trade_pct": 0.01,
        "max_position_pct": 0.25,
        "stop_loss_pct": 0.02,
        "take_profit_rr": 2.0,
        "max_drawdown_pct": 0.50,
        "cooldown_minutes": 0,
        "rule_spec": {
            "version": "research_rule_spec_v1",
            "direction": "long",
            "entry_logic": "all",
            "exit_logic": "any",
            "required_features": [],
            "entry_rules": [
                {
                    "timeframe_minutes": 15,
                    "feature": "sweep_reclaim",
                    "operator": "eq",
                    "value": True,
                }
            ],
            "exit_rules": [],
            "feature_adapters": {
                "sweep_reclaim": history_spec,
            },
        },
    }
    prepared = prepare_multitimeframe_backtest(
        candle_sets=candle_sets,
        symbol="BTC/USD",
        base_interval_minutes=15,
        evaluation_interval_minutes=15,
        history_candles=60,
        min_candles=40,
    )
    observed_histories: list[dict[int, list[dict]]] = []

    def capture_strategy_history(
        *,
        genome,
        snapshots,
        current_price=None,
        feature_history=None,
    ):
        observed_histories.append(
            deepcopy(feature_history or {})
        )
        return StrategySignal(
            action=TradeAction.HOLD,
            confidence=Decimal("0"),
            score=Decimal("0"),
            rationale="test-only neutral strategy signal",
            snapshot={},
        )

    monkeypatch.setattr(
        backtest_module,
        "evaluate_registered_strategy",
        capture_strategy_history,
    )

    run_multitimeframe_backtest(
        candle_sets=candle_sets,
        genome=genome,
        symbol="BTC/USD",
        base_interval_minutes=15,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        mode=BacktestMode.RESEARCH,
        evaluation_interval_minutes=15,
        history_candles=60,
        min_candles=40,
        prepared=prepared,
    )

    expected_points = [
        (
            point[1],
            point[2][15][
                "source_candle_open_time"
            ],
        )
        for point in prepared.evaluation_points
    ]
    assert len(observed_histories) == len(
        expected_points
    )
    assert observed_histories

    for (
        now,
        source_candle_open_time,
    ), feature_history in zip(
        expected_points,
        observed_histories,
    ):
        rows = feature_history[15]
        assert len(rows) == 6
        assert (
            str(rows[-1]["open_time"])
            == str(source_candle_open_time)
        )
        for candle in rows:
            opened = datetime.fromisoformat(
                str(candle["open_time"]).replace("Z", "+00:00")
            )
            assert opened + timedelta(minutes=15) <= now




def test_backtest_caps_entry_fill_by_base_candle_volume() -> None:
    result = run_backtest(
        candles=_candles(),
        genome=_genome(),
        symbol="BTC/USD",
        interval_minutes=15,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        assumed_ai_cost_per_15m_usd=Decimal("0"),
        max_volume_participation_pct=Decimal("0.000001"),
    )

    liquidity = result["liquidity_model"]
    assert liquidity["version"] == "base-candle-volume-participation-v1"
    assert liquidity["constrained_fill_count"] >= 1
    assert liquidity["pending_order_count"] >= 1
    assert liquidity["carried_fill_count"] >= 1
    assert (
        Decimal(liquidity["cancelled_remainder_quantity"])
        > Decimal("0")
    )
    assert liquidity["protective_exit_liquidity_capped"] is False
    assert liquidity["execution_authority"] is False
