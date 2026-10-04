import asyncio

import pytest

from app.config import Settings
from app.services.research_validation import (
    _run_preflight_with_progress,
    challenger_eligibility,
    validate_strategy_candidate,
)


def _wf_summary(
    *,
    windows: int = 4,
    trades: int = 12,
    mean_return: str = "1.50",
    bh_delta: str = "0.40",
    sma_delta: str = "0.20",
    drawdown: str = "8.00",
) -> dict:
    return {
        "window_count": windows,
        "strategy": {
            "trade_count": trades,
            "mean_return_pct": mean_return,
            "worst_max_drawdown_pct": drawdown,
        },
        "paired_deltas": {
            "strategy_minus_buy_and_hold_mean_pct": bh_delta,
            "strategy_minus_sma_trend_mean_pct": sma_delta,
        },
    }


def test_challenger_gate_requires_positive_oos_and_benchmarks() -> None:
    settings = Settings(
        research_challenger_min_windows=4,
        research_challenger_min_trades=10,
        research_challenger_max_drawdown_pct=20,
    )
    result = challenger_eligibility(
        per_symbol={
            "BTC/USD": {
                "walk_forward": _wf_summary(),
            }
        },
        settings=settings,
    )

    assert result["eligible"] is True
    assert result["paper_promotion_allowed"] is False


def test_challenger_gate_rejects_benchmark_underperformance() -> None:
    settings = Settings(
        research_challenger_min_windows=4,
        research_challenger_min_trades=10,
        research_challenger_max_drawdown_pct=20,
    )
    result = challenger_eligibility(
        per_symbol={
            "BTC/USD": {
                "walk_forward": _wf_summary(
                    bh_delta="-0.01",
                ),
            }
        },
        settings=settings,
    )

    assert result["eligible"] is False
    assert result["checks"][
        "beats_buy_and_hold_mean"
    ]["passed"] is False


def test_candidate_validation_rejects_contradiction_before_data_access() -> None:
    class NoDataRepository:
        async def get_historical_candle_bounds(self, **kwargs):
            raise AssertionError(
                "Contradictory candidate must be rejected before data reads"
            )

    candidate = {
        "id": "d57144e5-ee4c-5649-a24c-51c3695f4186",
        "lineage": "research-video-test",
        "strategy_type": "research_rule_spec_v1",
        "genome": {
            "strategy_type": "research_rule_spec_v1",
            "research_only": True,
            "trading_style": "swing",
            "rule_spec": {
                "version": "research_rule_spec_v1",
                "direction": "long",
                "entry_logic": "all",
                "exit_logic": "any",
                "required_features": [],
                "entry_rules": [
                    {
                        "timeframe_minutes": 1440,
                        "feature": "trend_direction",
                        "operator": "eq",
                        "value": "downtrend",
                    },
                    {
                        "timeframe_minutes": 1440,
                        "feature": "higher_high",
                        "operator": "eq",
                        "value": True,
                    },
                ],
                "exit_rules": [],
            },
        },
    }

    status, summary = asyncio.run(
        validate_strategy_candidate(
            candidate=candidate,
            settings=Settings(),
            backtest_repository=NoDataRepository(),
        )
    )

    assert status == "rejected"
    assert summary["rejection_reason"] == (
        "contradictory_entry_rules"
    )
    assert summary["logical_consistency"]["passed"] is False


def test_candidate_validation_preserves_unknown_features_for_learning() -> None:
    class NoDataRepository:
        async def get_historical_candle_bounds(self, **kwargs):
            raise AssertionError(
                "Feature-gap candidate must wait before historical reads"
            )

    candidate = {
        "id": "e67144e5-ee4c-5649-a24c-51c3695f4186",
        "lineage": "research-video-feature-gap",
        "strategy_type": "research_rule_spec_v1",
        "hypothesis": {
            "statement": "Buy after a liquidity sweep and reclaim."
        },
        "genome": {
            "strategy_type": "research_rule_spec_v1",
            "research_only": True,
            "trading_style": "day",
            "rule_spec": {
                "version": "research_rule_spec_v1",
                "direction": "long",
                "entry_logic": "all",
                "exit_logic": "any",
                "required_features": ["liquidity_sweep"],
                "entry_rules": [],
                "exit_rules": [],
            },
        },
        "evidence": {
            "concepts": [
                {
                    "name": "liquidity_sweep",
                    "description": (
                        "Price sweeps a prior low before reclaiming."
                    ),
                    "confidence": 0.91,
                }
            ]
        },
    }

    status, summary = asyncio.run(
        validate_strategy_candidate(
            candidate=candidate,
            settings=Settings(),
            backtest_repository=NoDataRepository(),
        )
    )

    assert status == "needs_feature"
    assert summary["final_status"] == "needs_feature"
    assert summary["feature_gap"]["required_features"] == [
        "liquidity_sweep"
    ]
    assert summary["feature_gap"]["next_action"] == (
        "implement_feature_adapter"
    )
    assert summary["feature_gap"]["concept_evidence"][0]["name"] == (
        "liquidity_sweep"
    )
    assert summary["challenger_eligibility"]["eligible"] is False
    assert summary.get("rejection_reason") is None


def test_candidate_with_contradiction_is_rejected_even_with_feature_gap() -> None:
    class NoDataRepository:
        async def get_historical_candle_bounds(self, **kwargs):
            raise AssertionError(
                "Contradictory candidate must stop before data reads"
            )

    candidate = {
        "id": "f67144e5-ee4c-5649-a24c-51c3695f4186",
        "lineage": "research-video-invalid-feature-gap",
        "strategy_type": "research_rule_spec_v1",
        "genome": {
            "strategy_type": "research_rule_spec_v1",
            "research_only": True,
            "trading_style": "day",
            "rule_spec": {
                "version": "research_rule_spec_v1",
                "direction": "long",
                "entry_logic": "all",
                "exit_logic": "any",
                "required_features": ["liquidity_sweep"],
                "entry_rules": [
                    {
                        "timeframe_minutes": 15,
                        "feature": "candle_color",
                        "operator": "eq",
                        "value": "bullish",
                    },
                    {
                        "timeframe_minutes": 15,
                        "feature": "candle_color",
                        "operator": "eq",
                        "value": "bearish",
                    },
                ],
                "exit_rules": [],
            },
        },
    }

    status, summary = asyncio.run(
        validate_strategy_candidate(
            candidate=candidate,
            settings=Settings(),
            backtest_repository=NoDataRepository(),
        )
    )

    assert status == "rejected"
    assert summary["rejection_reason"] == "contradictory_entry_rules"



def test_preflight_progress_maps_engine_progress() -> None:
    events: list[dict] = []

    def runner(*, progress_callback):
        progress_callback(
            {
                "phase": "quant_precompute",
                "completed": 50,
                "total": 100,
                "percent": 50.0,
            }
        )
        progress_callback(
            {
                "phase": "strategy_replay",
                "completed": 50,
                "total": 100,
                "percent": 50.0,
            }
        )
        return {"ok": True}

    async def capture(detail: dict) -> None:
        events.append(detail)

    result = asyncio.run(
        _run_preflight_with_progress(
            runner=runner,
            runner_kwargs={},
            progress_callback=capture,
            progress_context={
                "phase": "historical_preflight",
                "symbol": "BTC/USD",
            },
            overall_start=0.25,
            overall_span=0.20,
        )
    )

    assert result == {"ok": True}
    assert [event["engine_phase"] for event in events] == [
        "quant_precompute",
        "strategy_replay",
    ]
    assert events[0]["fraction"] == pytest.approx(0.30)
    assert events[1]["fraction"] == pytest.approx(0.40)
    assert events[1]["engine_percent"] == 50.0
