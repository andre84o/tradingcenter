from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from app.services.loss_path_analyzer import (
    analyze_loss_path,
    analyze_loss_paths,
    estimate_break_even_mfe_pct,
)


def _observation(
    *,
    exit_reason: str = "approved_exit",
    final_return: str = "-1.20",
) -> dict:
    return {
        "id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        "closing_trade_id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        "lineage": "momentum-day",
        "symbol": "BTC/USD",
        "opened_at": datetime(
            2026, 10, 1, 10, 0, tzinfo=timezone.utc
        ),
        "closed_at": datetime(
            2026, 10, 1, 10, 4, tzinfo=timezone.utc
        ),
        "average_entry_price_usd": "100",
        "average_exit_price_usd": "98.9",
        "net_return_pct": final_return,
        "mfe_pct": "2.0",
        "mae_pct": "1.5",
        "outcome": "loss",
        "exit_reason": exit_reason,
        "exit_action": "sell",
        "exit_strategy_score": "-0.24",
        "exit_confidence": "0.24",
        "entry_genome": {
            "lineage": "momentum-day",
            "strategy_type": "weighted_signal_v1",
        },
    }


def _candle(
    minute: int,
    *,
    high: str,
    low: str,
    close: str,
) -> dict:
    return {
        "open_time": datetime(
            2026, 10, 1, 10, minute, tzinfo=timezone.utc
        ),
        "open": "100",
        "high": high,
        "low": low,
        "close": close,
    }


def test_break_even_matches_paper_fill_semantics() -> None:
    value = estimate_break_even_mfe_pct(
        fee_bps=Decimal("40"),
        slippage_bps=Decimal("5"),
    )

    assert value.quantize(Decimal("0.00000001")) == Decimal(
        "0.85363967"
    )


def test_profit_giveback_loss_is_path_and_cost_aware() -> None:
    result = analyze_loss_path(
        observation=_observation(),
        candles=[
            _candle(0, high="102", low="99.8", close="101.2"),
            _candle(1, high="101.8", low="100.8", close="101.0"),
            _candle(2, high="100.4", low="98.7", close="99.1"),
            _candle(3, high="99.4", low="98.5", close="98.9"),
        ],
        fee_bps=Decimal("40"),
        slippage_bps=Decimal("5"),
    )

    assert result["primary_failure"] == "PROFIT_GIVEBACK_LOSS"
    assert "SIGNAL_REVERSAL_EXIT" in result["tags"]
    assert "LATE_SIGNAL_EXIT" in result["tags"]
    assert "ECONOMIC_PEAK_PROFIT" in result["tags"]
    assert result["market_path_mfe_pct"] == "2.00000000"
    assert result["cost_adjusted_mfe_pct"] == "1.14636033"
    assert result["giveback_pct"] == "2.34636033"
    assert Decimal(result["giveback_ratio"]) > Decimal("2")
    assert result["time_above_breakeven_minutes"] == 2
    assert result["mfe_at"] == "2026-10-01T10:01:00+00:00"


def test_small_positive_move_can_be_high_friction_no_opportunity() -> None:
    result = analyze_loss_path(
        observation=_observation(),
        candles=[
            _candle(0, high="100.50", low="99.4", close="100.2"),
            _candle(1, high="100.30", low="99.0", close="99.2"),
            _candle(2, high="100.20", low="98.9", close="99.1"),
            _candle(3, high="100.10", low="98.8", close="98.9"),
        ],
        fee_bps=Decimal("40"),
        slippage_bps=Decimal("5"),
    )

    assert result["primary_failure"] == "NO_OPPORTUNITY_LOSS"
    assert "HIGH_FRICTION" in result["tags"]
    assert "ECONOMIC_PEAK_PROFIT" not in result["tags"]


def test_stop_loss_remains_primary_even_after_favorable_excursion() -> None:
    result = analyze_loss_path(
        observation=_observation(exit_reason="stop_loss_exit"),
        candles=[
            _candle(0, high="101.5", low="99.8", close="101.0"),
            _candle(1, high="101.2", low="98.0", close="98.2"),
            _candle(2, high="100.0", low="98.1", close="98.6"),
            _candle(3, high="99.5", low="98.4", close="98.9"),
        ],
        fee_bps=Decimal("40"),
        slippage_bps=Decimal("5"),
    )

    assert result["primary_failure"] == "STOP_LOSS_FAILURE"
    assert "STOP_LOSS_EXIT" in result["tags"]


def test_missing_path_is_explicit_and_not_invented() -> None:
    result = analyze_loss_path(
        observation=_observation(),
        candles=[],
        fee_bps=Decimal("40"),
        slippage_bps=Decimal("5"),
    )

    assert result["path_complete"] is False
    assert result["path_status"] == "missing"
    assert result["primary_failure"] == "PATH_DATA_MISSING"
    assert result["tags"] == ["PATH_INCOMPLETE"]


def test_partial_path_is_not_treated_as_complete_evidence() -> None:
    observation = _observation()
    observation["closed_at"] = datetime(
        2026, 10, 1, 10, 10, tzinfo=timezone.utc
    )
    result = analyze_loss_path(
        observation=observation,
        candles=[
            _candle(0, high="102", low="99.5", close="101.5"),
            _candle(1, high="101", low="98.5", close="98.9"),
        ],
        fee_bps=Decimal("40"),
        slippage_bps=Decimal("5"),
    )

    assert result["path_complete"] is False
    assert result["path_status"] == "incomplete"
    assert result["primary_failure"] == "PATH_DATA_INCOMPLETE"
    assert result["candle_samples"] == 2
    assert result["expected_candle_samples"] == 10


def test_aggregate_analysis_only_proposes_hypothesis_families() -> None:
    observation = _observation()
    result = analyze_loss_paths(
        [observation],
        path_candles_by_trade_id={
            str(observation["id"]): [
                _candle(0, high="102", low="99.5", close="101.5"),
                _candle(1, high="101", low="98.5", close="99.2"),
                _candle(2, high="100", low="98.6", close="99.0"),
                _candle(3, high="99.5", low="98.5", close="98.9"),
            ]
        },
        fee_bps=Decimal("40"),
        slippage_bps=Decimal("5"),
        lineage="momentum-day",
        symbol="BTC/USD",
    )

    assert result["evidence_quality"] == "weak"
    assert result["primary_failure_counts"] == {
        "PROFIT_GIVEBACK_LOSS": 1
    }
    assert result["next_stage"] == "fixed_entry_counterfactual_replay"
    assert result["authority"] == {
        "execution_authority": False,
        "paper_mutation_allowed": False,
        "candidate_creation_allowed": False,
        "automatic_experiment_start_allowed": False,
    }
    assert all(
        item["parameter_values_selected"] is False
        for item in result["hypothesis_families"]
    )
