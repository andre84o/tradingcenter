from copy import deepcopy

import pytest

from app.services.research_candidate_failure_diagnosis import (
    ResearchCandidateDiagnosisError,
    build_research_candidate_failure_diagnosis,
)


def _trade(
    *,
    rsi: str,
    macd: str,
    pnl: str,
    symbol: str,
    regime: str,
) -> dict:
    winner = float(pnl) > 0
    return {
        "entry_time": "2026-01-01T00:00:00+00:00",
        "entry_fill_price_usd": "100",
        "entry_market_price_usd": "100",
        "quantity": "1",
        "net_pnl_usd": pnl,
        "exchange_fee_usd": "0.10",
        "slippage_cost_usd": "0.05",
        "holding_minutes": 60 if winner else 180,
        "exit_reason": (
            "signal_exit"
            if winner
            else "maximum_holding_time_exit"
        ),
        "entry_market_regime": {
            "primary_regime": regime,
        },
        "entry_strategy_snapshot": {
            "entry_allowed": True,
            "entry_rules": [
                {
                    "timeframe_minutes": 15,
                    "feature": "rsi_14",
                    "operator": "lt",
                    "expected": 65,
                    "actual": rsi,
                    "passed": True,
                },
                {
                    "timeframe_minutes": 15,
                    "feature": "macd_histogram",
                    "operator": "gt",
                    "expected": 0,
                    "actual": macd,
                    "passed": True,
                },
                {
                    "timeframe_minutes": 60,
                    "feature": "trend_direction",
                    "operator": "eq",
                    "expected": "uptrend",
                    "actual": "uptrend",
                    "passed": True,
                },
            ],
            "exit_rules": [],
        },
        "path_metrics": {
            "mfe_pct": "1.5" if winner else "0.2",
            "mae_pct": "0.3" if winner else "1.8",
            "mfe_r": "1.0" if winner else "0.1",
            "mae_r": "0.2" if winner else "1.0",
        },
        "post_exit": {
            "60": {
                "available": True,
                "max_up_pct": "0.4",
            },
            "240": {
                "available": True,
                "max_up_pct": "0.8",
            },
        },
        "symbol": symbol,
    }


def _checkpoint(
    *,
    symbol: str,
    window_index: int,
    trades: list[dict],
) -> dict:
    return {
        "symbol": symbol,
        "checkpoint_kind": "walk_forward",
        "window_index": window_index,
        "payload": {
            "result": {
                "window": {
                    "index": window_index,
                },
                "strategy": {
                    "symbol": symbol,
                    "trade_audit": trades,
                },
                "regime": {
                    "trend_regime": "bull",
                },
            }
        },
    }


def _candidate() -> dict:
    return {
        "id": "5fcc47bf-e505-5b6b-be39-49e151f67853",
        "status": "rejected",
        "genome": {
            "rule_spec": {
                "entry_rules": [],
                "exit_rules": [],
            }
        },
        "validation_summary": {
            "checkpointing": {
                "fingerprint": "fingerprint-1",
            },
            "challenger_eligibility": {
                "checks": {
                    "positive_mean_return": {
                        "passed": False,
                    },
                    "drawdown_limit": {
                        "passed": True,
                    },
                }
            },
        },
    }


def test_failure_diagnosis_builds_structured_recommendations() -> None:
    checkpoints = [
        _checkpoint(
            symbol="BTC/USD",
            window_index=1,
            trades=[
                _trade(
                    rsi="42",
                    macd="0.30",
                    pnl="4",
                    symbol="BTC/USD",
                    regime="trend_up",
                ),
                _trade(
                    rsi="44",
                    macd="0.25",
                    pnl="3",
                    symbol="BTC/USD",
                    regime="trend_up",
                ),
                _trade(
                    rsi="61",
                    macd="0.05",
                    pnl="-5",
                    symbol="BTC/USD",
                    regime="trend_up",
                ),
                _trade(
                    rsi="63",
                    macd="0.04",
                    pnl="-4",
                    symbol="BTC/USD",
                    regime="range",
                ),
            ],
        ),
        _checkpoint(
            symbol="ETH/USD",
            window_index=1,
            trades=[
                _trade(
                    rsi="43",
                    macd="0.28",
                    pnl="3",
                    symbol="ETH/USD",
                    regime="trend_up",
                ),
                _trade(
                    rsi="45",
                    macd="0.22",
                    pnl="2",
                    symbol="ETH/USD",
                    regime="trend_up",
                ),
                _trade(
                    rsi="60",
                    macd="0.06",
                    pnl="-4",
                    symbol="ETH/USD",
                    regime="range",
                ),
                _trade(
                    rsi="62",
                    macd="0.03",
                    pnl="-6",
                    symbol="ETH/USD",
                    regime="range",
                ),
            ],
        ),
    ]

    result = build_research_candidate_failure_diagnosis(
        candidate=_candidate(),
        checkpoint_rows=checkpoints,
    )
    summary = result["summary"]

    assert summary["overall_diagnosis"]["trade_count"] == 8
    assert summary["overall_diagnosis"]["walk_forward_windows"] == 2
    assert summary["overall_diagnosis"]["symbols"] == [
        "BTC/USD",
        "ETH/USD",
    ]
    assert summary["causal_claims"]["causality_proven"] is False
    assert (
        summary["causal_claims"]["historical_counterfactual_run"]
        is False
    )
    assert summary["safety"]["automatic_strategy_mutation"] is False
    assert summary["safety"]["one_rule_change_per_test"] is True
    entry_failure = summary["entry_analysis"][
        "entry_failure_analyzer"
    ]
    assert entry_failure[
        "entry_failure_analyzer_version"
    ] == "entry-failure-analyzer-v1.1"
    assert entry_failure[
        "entry_failure_context_coverage"
    ] == "0.00000000"
    assert "source_failure_counts" in entry_failure
    assert entry_failure["trade_count"] == 8

    rsi = next(
        item
        for item in summary["feature_loss_association"]
        if item.get("feature") == "rsi_14"
    )
    assert rsi["status"] == "association_only"
    assert float(rsi["correlation_with_loss"]) > 0
    assert float(rsi["loss_effect_size"]) > 0

    trend = next(
        item
        for item in summary["feature_loss_association"]
        if item.get("feature") == "trend_direction"
    )
    assert trend["status"] == "insufficient_numeric_samples"

    recommendations = result["recommendations"]
    assert recommendations
    assert [row["priority"] for row in recommendations] == list(
        range(1, len(recommendations) + 1)
    )
    for row in recommendations:
        assert isinstance(row["baseline_rule"], dict)
        assert isinstance(row["proposed_test"], dict)
        assert row["status"] == "proposed"
        assert row["causal_evidence_strength"] == "not_tested"
        assert row["test_design"] == "single_rule_counterfactual"
        assert row["execution_authority"] is False

    rsi_rec = next(
        row
        for row in recommendations
        if row["baseline_rule"]["feature"] == "rsi_14"
    )
    assert float(rsi_rec["proposed_test"]["value"]) < 65


def test_failure_diagnosis_does_not_mutate_candidate() -> None:
    candidate = _candidate()
    original = deepcopy(candidate)
    checkpoint = _checkpoint(
        symbol="BTC/USD",
        window_index=1,
        trades=[
            _trade(
                rsi="45",
                macd="0.2",
                pnl="2",
                symbol="BTC/USD",
                regime="trend_up",
            ),
            _trade(
                rsi="46",
                macd="0.18",
                pnl="3",
                symbol="BTC/USD",
                regime="trend_up",
            ),
            _trade(
                rsi="61",
                macd="0.04",
                pnl="-3",
                symbol="BTC/USD",
                regime="range",
            ),
            _trade(
                rsi="62",
                macd="0.03",
                pnl="-4",
                symbol="BTC/USD",
                regime="range",
            ),
        ],
    )

    build_research_candidate_failure_diagnosis(
        candidate=candidate,
        checkpoint_rows=[checkpoint],
    )

    assert candidate == original


def test_failure_diagnosis_requires_saved_trade_audit() -> None:
    with pytest.raises(
        ResearchCandidateDiagnosisError,
        match="No walk-forward trade_audit",
    ):
        build_research_candidate_failure_diagnosis(
            candidate=_candidate(),
            checkpoint_rows=[],
        )
