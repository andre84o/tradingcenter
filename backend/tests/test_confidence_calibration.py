from decimal import Decimal

import pytest

from app.services.confidence_calibration import (
    CONFIDENCE_CALIBRATION_VERSION,
    build_confidence_calibration_observation,
    summarize_confidence_calibration,
)


def _source(
    *,
    confidence: str,
    pnl: str,
    agent_id: str = "agent-1",
    strategy_version_id: str | None = "strategy-1",
    regime: str = "trend_up",
    index: int = 1,
) -> dict:
    return {
        "id": f"outcome-{index}",
        "position_episode_id": f"episode-{index}",
        "entry_decision_id": f"decision-{index}",
        "agent_id": agent_id,
        "lineage": "momentum-day",
        "symbol": "BTC/USD",
        "entry_strategy_version_id": strategy_version_id,
        "entry_market_regime": {
            "primary_regime": regime,
        },
        "net_trade_pnl_usd": pnl,
        "economic_pnl_after_entry_ai_cost_usd": "-999",
        "closed_at": f"2026-10-{index:02d}T12:00:00+00:00",
        "entry_action": "buy",
        "entry_confidence": confidence,
    }


def test_build_observation_uses_trading_pnl_success_label() -> None:
    winner = build_confidence_calibration_observation(
        _source(confidence="0.8", pnl="5", index=1)
    )
    loser = build_confidence_calibration_observation(
        _source(confidence="0.8", pnl="-1", index=2)
    )

    assert winner["calibration_version"] == CONFIDENCE_CALIBRATION_VERSION
    assert winner["success"] is True
    assert winner["brier_component"] == "0.04000000"
    assert loser["success"] is False
    assert loser["brier_component"] == "0.64000000"


def test_observation_rejects_non_buy_or_invalid_confidence() -> None:
    invalid_action = _source(confidence="0.8", pnl="1")
    invalid_action["entry_action"] = "sell"
    with pytest.raises(ValueError):
        build_confidence_calibration_observation(invalid_action)

    invalid_confidence = _source(confidence="1.2", pnl="1")
    with pytest.raises(ValueError):
        build_confidence_calibration_observation(invalid_confidence)


def test_summary_computes_brier_reliability_and_scope_sufficiency() -> None:
    observations = []
    for index in range(1, 5):
        observations.append(
            build_confidence_calibration_observation(
                _source(
                    confidence="0.8",
                    pnl="5" if index <= 3 else "-1",
                    index=index,
                )
            )
        )

    summary = summarize_confidence_calibration(
        observations,
        minimum_samples=4,
        minimum_class_samples=1,
        bin_count=5,
    )

    assert summary["execution_authority"] is False
    assert summary["observation_count"] == 4
    assert summary["global"]["evidence_status"] == "OBSERVATIONAL"
    assert summary["global"]["observed_success_rate"] == "0.75000000"
    assert summary["global"]["mean_confidence"] == "0.80000000"
    assert summary["global"]["brier_score"] == "0.19000000"
    assert summary["global"]["expected_calibration_error"] == "0.05000000"
    assert len(summary["summary_fingerprint"]) == 64

    combined = [
        row
        for row in summary["scopes"]
        if row["scope_type"] == "agent_strategy_regime"
    ]
    assert len(combined) == 1
    assert combined[0]["sample_size"] == 4
    assert combined[0]["evidence_status"] == "OBSERVATIONAL"


def test_summary_requires_positive_and_negative_class_support() -> None:
    observations = [
        build_confidence_calibration_observation(
            _source(
                confidence="0.4",
                pnl="-1",
                index=index,
            )
        )
        for index in range(1, 7)
    ]

    summary = summarize_confidence_calibration(
        observations,
        minimum_samples=5,
        minimum_class_samples=1,
    )

    assert (
        summary["global"]["evidence_status"]
        == "INSUFFICIENT_CLASS_SUPPORT"
    )
    assert summary["global"]["success_count"] == 0
    assert summary["global"]["failure_count"] == 6
    assert summary["global"]["class_support_sufficient"] is False


def test_summary_stays_insufficient_below_sample_floor() -> None:
    observation = build_confidence_calibration_observation(
        _source(confidence="0.6", pnl="1")
    )
    summary = summarize_confidence_calibration(
        [observation],
        minimum_samples=30,
    )

    assert summary["global"]["evidence_status"] == "INSUFFICIENT"
    assert all(
        scope["evidence_status"] == "INSUFFICIENT"
        for scope in summary["scopes"]
    )
