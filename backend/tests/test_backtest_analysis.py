from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.domain.models import BacktestMode
from app.services.backtest import (
    prepare_multitimeframe_backtest,
)
from app.services.backtest_analysis import (
    analyze_entry_quality,
    analyze_pre_entry_trajectory,
    analyze_signal_exit_delays,
    run_entry_gate_experiments,
    run_execution_cost_scenarios,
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
