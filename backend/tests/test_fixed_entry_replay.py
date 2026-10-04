from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.services.fixed_entry_replay import (
    build_exit_policy_grid,
    fingerprint_source_result,
    run_fixed_entry_counterfactual_replay,
    validate_frozen_friction,
)


TRADE_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


def _candle(
    minute: int,
    *,
    open_price: str,
    high: str,
    low: str,
    close: str,
) -> dict:
    return {
        "open_time": datetime(
            2026, 10, 1, 10, minute, tzinfo=timezone.utc
        ),
        "open": open_price,
        "high": high,
        "low": low,
        "close": close,
    }


def _path() -> list[dict]:
    return [
        _candle(
            0,
            open_price="100.00",
            high="100.40",
            low="99.90",
            close="100.30",
        ),
        _candle(
            1,
            open_price="100.30",
            high="101.20",
            low="100.20",
            close="101.00",
        ),
        _candle(
            2,
            open_price="101.00",
            high="102.00",
            low="100.90",
            close="101.80",
        ),
        _candle(
            3,
            open_price="101.80",
            high="101.90",
            low="100.40",
            close="100.60",
        ),
    ]


def _observation() -> dict:
    return {
        "id": TRADE_ID,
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
        "net_return_pct": "-1.20",
        "outcome": "loss",
    }


def _source_trade() -> dict:
    return {
        "trade_learning_outcome_id": TRADE_ID,
        "path_complete": True,
        "primary_failure": "PROFIT_GIVEBACK_LOSS",
        "candle_samples": 4,
        "market_path_mfe_pct": "2.00000000",
        "market_path_mae_pct": "0.10000000",
        "mfe_at": "2026-10-01T10:03:00+00:00",
        "time_to_mfe_minutes": "3.00000000",
        "final_return_pct": "-1.20000000",
    }


def _source_result() -> dict:
    return {
        "analyzer_version": "loss-path-failure-analyzer-v1",
        "analysis_policy_version": "cost-aware-path-descriptive-v1",
        "feature_registry_version": "trade-path-features-v1",
        "strategy_version": "momentum-day",
        "data_source": "paper",
        "lineage": "momentum-day",
        "symbol": None,
        "observation_start": "2026-10-01T10:04:00+00:00",
        "observation_end": "2026-10-01T10:04:00+00:00",
        "fee_bps": "40",
        "slippage_bps": "5",
        "estimated_break_even_mfe_pct": "0.85363967",
        "trade_paths": [_source_trade()],
    }


def test_grid_is_deterministic_and_friction_relative() -> None:
    friction = Decimal("0.85363967")
    grid = build_exit_policy_grid(friction)

    assert len(grid) == 35
    assert [item.family for item in grid].count(
        "cost_aware_breakeven"
    ) == 4
    assert [item.family for item in grid].count(
        "profit_lock"
    ) == 9
    assert [item.family for item in grid].count(
        "trailing_stop"
    ) == 16
    assert [item.family for item in grid].count(
        "take_profit_sensitivity"
    ) == 6

    first = grid[0]
    assert first.variant_id == "breakeven:a1.00"
    assert first.parameters["activation_return_pct"] == (
        "0.85363967"
    )


def test_frozen_friction_must_reproduce_source_break_even() -> None:
    value = validate_frozen_friction(
        fee_bps=Decimal("40"),
        slippage_bps=Decimal("5"),
        stored_break_even_mfe_pct=Decimal("0.85363967"),
    )
    assert value.quantize(Decimal("0.00000001")) == Decimal(
        "0.85363967"
    )


def test_replay_is_loss_only_recovery_research() -> None:
    source = _source_result()
    result = run_fixed_entry_counterfactual_replay(
        source_analysis_run_id=(
            "370e5054-0449-4254-b6de-9de6ab82fbf9"
        ),
        source_result=source,
        observations_by_id={TRADE_ID: _observation()},
        candles_by_trade_id={TRADE_ID: _path()},
        source_result_fingerprint=fingerprint_source_result(source),
        market_data_provider="kraken",
    )

    assert result["trade_count"] == 1
    assert result["variant_count"] == 35
    assert result["comparisons_performed"] == 35
    assert result["ranking_scope"] == (
        "loss_only_hypothesis_recovery_not_strategy_selection"
    )
    assert result["authority"] == {
        "execution_authority": False,
        "paper_mutation_allowed": False,
        "candidate_creation_allowed": False,
        "automatic_experiment_start_allowed": False,
        "promotion_allowed": False,
    }
    assert result["next_stage"] == (
        "full_historical_walk_forward_required"
    )
    assert all(
        row["losses_saved"] == row["trades_improved"]
        for row in result["variant_recovery_ranking"]
    )
    assert any(
        "selection-biased" in warning
        for warning in result["warnings"]
    )


def test_replay_persists_mfe_and_activation_timing_per_trade() -> None:
    source = _source_result()
    result = run_fixed_entry_counterfactual_replay(
        source_analysis_run_id="source-run",
        source_result=source,
        observations_by_id={TRADE_ID: _observation()},
        candles_by_trade_id={TRADE_ID: _path()},
        source_result_fingerprint=fingerprint_source_result(source),
        market_data_provider="kraken",
    )

    rows = result["per_trade_results"]
    activated = next(
        row
        for row in rows
        if row["variant_id"] == "take_profit:t1.00"
    )
    assert activated["policy_activated"] is True
    assert activated["mfe_at"] == "2026-10-01T10:03:00+00:00"
    assert activated["time_to_mfe_minutes"] == "3.00000000"
    assert activated["activation_at"] is not None
    assert activated["activation_time_minutes"] is not None
    assert activated["activation_before_mfe"] is True
    assert "counterfactual_exit_at" in activated
    assert "counterfactual_holding_minutes" in activated


def test_intrabar_ambiguity_is_flagged_and_uses_worse_branch() -> None:
    source = _source_result()
    path = [
        _candle(
            0,
            open_price="100.00",
            high="101.00",
            low="99.50",
            close="100.40",
        ),
        _candle(
            1,
            open_price="100.40",
            high="102.00",
            low="100.40",
            close="101.80",
        ),
        _candle(
            2,
            open_price="101.80",
            high="102.00",
            low="100.20",
            close="100.50",
        ),
        _candle(
            3,
            open_price="100.50",
            high="100.60",
            low="98.80",
            close="98.90",
        ),
    ]
    source["trade_paths"][0].update(
        {
            "market_path_mfe_pct": "2.00000000",
            "market_path_mae_pct": "1.20000000",
            "mfe_at": "2026-10-01T10:02:00+00:00",
            "time_to_mfe_minutes": "2.00000000",
        }
    )

    result = run_fixed_entry_counterfactual_replay(
        source_analysis_run_id="source-run",
        source_result=source,
        observations_by_id={TRADE_ID: _observation()},
        candles_by_trade_id={TRADE_ID: path},
        source_result_fingerprint=fingerprint_source_result(source),
        market_data_provider="kraken",
    )

    ambiguous = [
        row
        for row in result["per_trade_results"]
        if row["intrabar_ambiguous"]
    ]
    assert ambiguous
    assert all(
        row["intrabar_ambiguous_reason"]
        for row in ambiguous
    )
    assert any(
        row["intrabar_ambiguous_count"] > 0
        for row in result["variant_recovery_ranking"]
    )


def test_source_path_drift_is_rejected() -> None:
    source = _source_result()
    drifted = _path()
    drifted[2] = {
        **drifted[2],
        "high": "103.00",
    }

    try:
        run_fixed_entry_counterfactual_replay(
            source_analysis_run_id="source-run",
            source_result=source,
            observations_by_id={TRADE_ID: _observation()},
            candles_by_trade_id={TRADE_ID: drifted},
            source_result_fingerprint=fingerprint_source_result(source),
            market_data_provider="kraken",
        )
    except ValueError as exc:
        assert "MFE differs" in str(exc)
    else:
        raise AssertionError("source path drift must be rejected")
