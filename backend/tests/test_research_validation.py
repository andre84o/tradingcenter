import asyncio

from app.config import Settings
from app.services.research_validation import (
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
