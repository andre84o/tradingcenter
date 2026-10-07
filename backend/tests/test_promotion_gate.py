import asyncio
import os
from uuid import uuid4

import pytest

from app.services.challenger_repository import PostgresChallengerRepository
from app.services.paper_shadow import PostgresPaperShadowRepository
from app.services.promotion_gate import (
    PostgresPromotionGateRepository,
    evaluate_promotion_policy,
    promotion_policy_snapshot,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def _passing_metrics() -> tuple[dict, dict, dict]:
    champion = {
        "observation_count": 192,
        "actionable_signals": 40,
        "mean_action_quality_pct": "0.20",
        "positive_action_rate_pct": "52",
    }
    challenger = {
        "observation_count": 192,
        "actionable_signals": 44,
        "mean_action_quality_pct": "0.35",
        "positive_action_rate_pct": "58",
    }
    comparison = {
        "observation_count": 192,
        "mean_action_quality_delta_pct": "0.15",
        "positive_action_rate_delta_pct": "6",
    }
    return champion, challenger, comparison


def _passing_historical_evidence() -> dict:
    return {
        "available": True,
        "challenger_eligibility": {
            "eligible": True,
            "checks": {
                "minimum_windows": {"passed": True},
                "minimum_trades": {"passed": True},
                "positive_mean_return": {"passed": True},
                "beats_buy_and_hold_mean": {"passed": True},
                "beats_sma_trend_mean": {"passed": True},
                "drawdown_limit": {"passed": True},
            },
        },
        "economic_evidence": {
            "net_pnl_available": True,
            "net_pnl_usd": "12.50",
            "execution_cost_available": True,
            "total_execution_cost_usd": "1.25",
        },
        "window_consistency": {
            "median_window_return_pct": "0.25",
        },
        "regime_evidence": {
            "regime_group_count": 3,
        },
    }


def test_promotion_policy_snapshot_marks_thresholds_provisional() -> None:
    snapshot = promotion_policy_snapshot()

    assert snapshot["min_observations"] == 192
    assert snapshot["min_actionable_signals_per_side"] == 24
    assert (
        snapshot["threshold_calibration_status"]
        == "PROVISIONAL_UNCALIBRATED"
    )
    assert snapshot["require_positive_net_pnl"] is True
    assert snapshot["require_execution_cost_evidence"] is True
    assert snapshot["require_drawdown_evidence"] is True
    assert snapshot["selection_bias_evidence_required"] is False
    assert snapshot["selection_bias_evidence_observational_only"] is True


def test_promotion_policy_promotes_with_complete_hardening_evidence() -> None:
    champion, challenger, comparison = _passing_metrics()
    result = evaluate_promotion_policy(
        champion_metrics=champion,
        challenger_metrics=challenger,
        comparison_metrics=comparison,
        historical_evidence=_passing_historical_evidence(),
        evidence_policy={"status": "EVIDENCE_SUPPORTED"},
    )

    assert result["decision"] == "PROMOTED"


def test_promotion_policy_defers_missing_net_pnl_evidence() -> None:
    champion, challenger, comparison = _passing_metrics()
    historical = _passing_historical_evidence()
    historical["economic_evidence"]["net_pnl_available"] = False
    historical["economic_evidence"]["net_pnl_usd"] = None

    result = evaluate_promotion_policy(
        champion_metrics=champion,
        challenger_metrics=challenger,
        comparison_metrics=comparison,
        historical_evidence=historical,
        evidence_policy={"status": "EVIDENCE_SUPPORTED"},
    )

    assert result["decision"] == "DEFERRED"
    assert "incomplete_economic_evidence" in result["reason_codes"]


def test_promotion_policy_defers_missing_execution_cost_evidence() -> None:
    champion, challenger, comparison = _passing_metrics()
    historical = _passing_historical_evidence()
    historical["economic_evidence"]["execution_cost_available"] = False
    historical["economic_evidence"]["total_execution_cost_usd"] = None

    result = evaluate_promotion_policy(
        champion_metrics=champion,
        challenger_metrics=challenger,
        comparison_metrics=comparison,
        historical_evidence=historical,
        evidence_policy={"status": "EVIDENCE_SUPPORTED"},
    )

    assert result["decision"] == "DEFERRED"
    assert "incomplete_cost_evidence" in result["reason_codes"]


def test_promotion_policy_rejects_excessive_drawdown() -> None:
    champion, challenger, comparison = _passing_metrics()
    historical = _passing_historical_evidence()
    historical["challenger_eligibility"]["eligible"] = False
    historical["challenger_eligibility"]["checks"][
        "drawdown_limit"
    ] = {"passed": False}

    result = evaluate_promotion_policy(
        champion_metrics=champion,
        challenger_metrics=challenger,
        comparison_metrics=comparison,
        historical_evidence=historical,
        evidence_policy={"status": "EVIDENCE_SUPPORTED"},
    )

    assert result["decision"] == "REJECTED"
    assert "excessive_drawdown" in result["reason_codes"]


def test_promotion_policy_defers_missing_drawdown_evidence() -> None:
    champion, challenger, comparison = _passing_metrics()
    historical = _passing_historical_evidence()
    historical["challenger_eligibility"]["checks"].pop("drawdown_limit")

    result = evaluate_promotion_policy(
        champion_metrics=champion,
        challenger_metrics=challenger,
        comparison_metrics=comparison,
        historical_evidence=historical,
        evidence_policy={"status": "EVIDENCE_SUPPORTED"},
    )

    assert result["decision"] == "DEFERRED"
    assert "incomplete_drawdown_evidence" in result["reason_codes"]


def test_promotion_policy_defers_missing_regime_evidence() -> None:
    champion, challenger, comparison = _passing_metrics()
    historical = _passing_historical_evidence()
    historical["regime_evidence"]["regime_group_count"] = 0

    result = evaluate_promotion_policy(
        champion_metrics=champion,
        challenger_metrics=challenger,
        comparison_metrics=comparison,
        historical_evidence=historical,
        evidence_policy={"status": "EVIDENCE_SUPPORTED"},
    )

    assert result["decision"] == "DEFERRED"
    assert "insufficient_regime_coverage" in result["reason_codes"]


def test_promotion_policy_defers_insufficient_replication_evidence() -> None:
    champion, challenger, comparison = _passing_metrics()

    result = evaluate_promotion_policy(
        champion_metrics=champion,
        challenger_metrics=challenger,
        comparison_metrics=comparison,
        historical_evidence=_passing_historical_evidence(),
        evidence_policy={"status": "NOT_ENOUGH_EVIDENCE"},
    )

    assert result["decision"] == "DEFERRED"
    assert "insufficient_replication_evidence" in result["reason_codes"]


def test_frozen_promotion_policy_promotes_only_superior_quality() -> None:
    champion, challenger, comparison = _passing_metrics()
    result = evaluate_promotion_policy(
        champion_metrics=champion,
        challenger_metrics=challenger,
        comparison_metrics=comparison,
        manual_evidence_override=True,
    )
    assert result["decision"] == "PROMOTED"
    assert result["reason_code"] == "promotion_gate_passed"

    comparison["positive_action_rate_delta_pct"] = "0"
    rejected = evaluate_promotion_policy(
        champion_metrics=champion,
        challenger_metrics=challenger,
        comparison_metrics=comparison,
        manual_evidence_override=True,
    )
    assert rejected["decision"] == "REJECTED"
    assert (
        rejected["reason_code"]
        == "positive_action_rate_not_superior"
    )


def test_promotion_policy_defers_thin_actionable_sample() -> None:
    champion, challenger, comparison = _passing_metrics()
    challenger["actionable_signals"] = 23
    result = evaluate_promotion_policy(
        champion_metrics=champion,
        challenger_metrics=challenger,
        comparison_metrics=comparison,
        manual_evidence_override=True,
    )
    assert result["decision"] == "DEFERRED"
    assert result["reason_code"] == "insufficient_actionable_signals"
    assert result["next_evaluation_condition"]["conditions"]


def test_promotion_policy_rejects_poor_window_consistency() -> None:
    champion, challenger, comparison = _passing_metrics()
    historical = {
        "available": True,
        "challenger_eligibility": {
            "eligible": True,
            "checks": {
                "minimum_windows": {"passed": True},
                "minimum_trades": {"passed": True},
                "positive_mean_return": {"passed": True},
                "beats_buy_and_hold_mean": {"passed": True},
                "beats_sma_trend_mean": {"passed": True},
                "drawdown_limit": {"passed": True},
            },
        },
        "economic_evidence": {
            "net_pnl_available": True,
            "net_pnl_usd": "12.50",
        },
        "window_consistency": {
            "median_window_return_pct": "-0.10",
        },
        "regime_evidence": {
            "regime_group_count": 3,
        },
    }
    result = evaluate_promotion_policy(
        champion_metrics=champion,
        challenger_metrics=challenger,
        comparison_metrics=comparison,
        historical_evidence=historical,
        evidence_policy={"status": "EVIDENCE_SUPPORTED"},
    )
    assert result["decision"] == "REJECTED"
    assert "poor_window_consistency" in result["reason_codes"]


def test_promotion_policy_rejects_negative_net_economics() -> None:
    champion, challenger, comparison = _passing_metrics()
    historical = {
        "available": True,
        "challenger_eligibility": {
            "eligible": True,
            "checks": {
                "minimum_windows": {"passed": True},
                "minimum_trades": {"passed": True},
                "positive_mean_return": {"passed": True},
                "beats_buy_and_hold_mean": {"passed": True},
                "beats_sma_trend_mean": {"passed": True},
                "drawdown_limit": {"passed": True},
            },
        },
        "economic_evidence": {
            "net_pnl_available": True,
            "net_pnl_usd": "-1.00",
        },
        "window_consistency": {
            "median_window_return_pct": "0.25",
        },
        "regime_evidence": {
            "regime_group_count": 2,
        },
    }
    result = evaluate_promotion_policy(
        champion_metrics=champion,
        challenger_metrics=challenger,
        comparison_metrics=comparison,
        historical_evidence=historical,
        evidence_policy={"status": "EVIDENCE_SUPPORTED"},
    )
    assert result["decision"] == "REJECTED"
    assert "negative_economic_evidence" in result["reason_codes"]


def test_promotion_policy_defers_thin_history_before_rejecting() -> None:
    champion, challenger, comparison = _passing_metrics()
    historical = {
        "available": True,
        "challenger_eligibility": {
            "eligible": False,
            "checks": {
                "minimum_windows": {"passed": False},
                "minimum_trades": {"passed": True},
                "positive_mean_return": {"passed": False},
                "beats_buy_and_hold_mean": {"passed": False},
                "beats_sma_trend_mean": {"passed": False},
                "drawdown_limit": {"passed": True},
            },
        },
        "economic_evidence": {
            "net_pnl_available": True,
            "net_pnl_usd": "-2.00",
        },
        "window_consistency": {
            "median_window_return_pct": "-0.25",
        },
        "regime_evidence": {
            "regime_group_count": 1,
        },
    }
    result = evaluate_promotion_policy(
        champion_metrics=champion,
        challenger_metrics=challenger,
        comparison_metrics=comparison,
        historical_evidence=historical,
        evidence_policy={"status": "EVIDENCE_SUPPORTED"},
    )
    assert result["decision"] == "DEFERRED"
    assert result["primary_reason_code"] == "insufficient_window_evidence"
    assert "negative_economic_evidence" not in result["reason_codes"]
    assert "benchmark_underperformance" not in result["reason_codes"]


def test_promotion_gate_is_idempotent_and_preserves_previous_champion() -> None:
    asyncio.run(_exercise_promotion_gate())


async def _exercise_promotion_gate() -> None:
    assert DATABASE_URL is not None
    suffix = uuid4().hex[:10]
    registry = PostgresChallengerRepository(database_url=DATABASE_URL)
    gate = PostgresPromotionGateRepository(database_url=DATABASE_URL)

    champion = await registry.create_strategy_version(
        lineage=f"ci-promotion-champion-{suffix}",
        version=f"v1-{suffix}",
        strategy_type="weighted_signal_v1",
        config_snapshot={
            "lineage": f"ci-promotion-champion-{suffix}",
            "entry_threshold": 0.5,
            "exit_threshold": 0.5,
        },
        provenance={"test": True, "promotion_evidence_override": True},
    )
    challenger_version = await registry.create_strategy_version(
        lineage=f"ci-promotion-challenger-{suffix}",
        version=f"v1-{suffix}",
        strategy_type="weighted_signal_v1",
        config_snapshot={
            "lineage": f"ci-promotion-challenger-{suffix}",
            "entry_threshold": 0.4,
            "exit_threshold": 0.5,
        },
        provenance={"test": True, "promotion_evidence_override": True},
    )
    challenger = await registry.create_challenger(
        strategy_version_id=challenger_version["id"],
        parent_champion_version_id=champion["id"],
        source_kind="manual",
        provenance={"test": True, "promotion_evidence_override": True},
    )
    await registry.record_champion_transition(
        strategy_version_id=champion["id"],
        action="seeded",
        reason_code="ci_seed",
        provenance={"test": True, "promotion_evidence_override": True},
    )
    await registry.append_challenger_event(
        challenger_id=challenger["id"],
        event_type="validation_passed",
        source="research",
    )
    await registry.append_challenger_event(
        challenger_id=challenger["id"],
        event_type="marked_eligible",
        source="research",
    )
    shadow_run = await registry.create_paper_shadow_run(
        challenger_id=challenger["id"],
        champion_strategy_version_id=champion["id"],
        challenger_strategy_version_id=challenger_version["id"],
        provenance={"execution_authority": False},
    )
    await registry.append_paper_shadow_event(
        paper_shadow_run_id=shadow_run["id"],
        event_type="started",
    )
    champion_metrics, challenger_metrics, comparison_metrics = (
        _passing_metrics()
    )
    await registry.save_paper_shadow_result(
        paper_shadow_run_id=shadow_run["id"],
        evaluator_version="ci-shadow-v1",
        champion_metrics=champion_metrics,
        challenger_metrics=challenger_metrics,
        comparison_metrics=comparison_metrics,
        provenance={
            "execution_authority": False,
            "promotion_authority": False,
        },
    )
    await registry.append_paper_shadow_event(
        paper_shadow_run_id=shadow_run["id"],
        event_type="completed",
    )
    await registry.append_challenger_event(
        challenger_id=challenger["id"],
        event_type="shadow_completed",
        source="paper_shadow",
    )

    decision = await gate.evaluate_next(
        challenger_id=challenger["id"]
    )
    assert decision is not None
    assert decision["decision"] == "PROMOTED"
    assert decision["execution_authority"] is False
    assert decision["evaluation_sequence_number"] == 1
    assert decision["previous_evaluation_id"] is None
    assert decision["promotion_evidence_snapshot_id"] is not None
    assert decision["reason_codes"] == ["promotion_gate_passed"]

    duplicate = await gate.evaluate_next(
        challenger_id=challenger["id"]
    )
    assert duplicate is None

    detail = await registry.get_challenger(
        challenger_id=challenger["id"]
    )
    assert detail is not None
    assert detail["current_status"] == "promoted"
    assert len(detail["promotion_gate_decisions"]) == 1
    assert (
        detail["promotion_gate_decisions"][0]["decision"]
        == "PROMOTED"
    )

    history = await registry.list_champion_history(limit=2)
    assert history[0]["action"] == "promoted"
    assert history[0]["strategy_version_id"] == challenger_version["id"]
    assert history[0]["previous_champion_version_id"] == champion["id"]
    assert history[0]["provenance"]["execution_authority"] is False


    deferred_version = await registry.create_strategy_version(
        lineage=f"ci-promotion-deferred-{suffix}",
        version=f"v1-{suffix}",
        strategy_type="weighted_signal_v1",
        config_snapshot={
            "lineage": f"ci-promotion-deferred-{suffix}",
            "entry_threshold": 0.45,
            "exit_threshold": 0.5,
        },
        provenance={"test": True},
    )
    deferred_challenger = await registry.create_challenger(
        strategy_version_id=deferred_version["id"],
        parent_champion_version_id=challenger_version["id"],
        source_kind="manual",
        provenance={"test": True, "promotion_evidence_override": True},
    )
    await registry.append_challenger_event(
        challenger_id=deferred_challenger["id"],
        event_type="validation_passed",
        source="research",
    )
    await registry.append_challenger_event(
        challenger_id=deferred_challenger["id"],
        event_type="marked_eligible",
        source="research",
    )
    deferred_run = await registry.create_paper_shadow_run(
        challenger_id=deferred_challenger["id"],
        champion_strategy_version_id=challenger_version["id"],
        challenger_strategy_version_id=deferred_version["id"],
        config_snapshot={"min_observations": 192},
        provenance={"execution_authority": False},
    )
    await registry.append_paper_shadow_event(
        paper_shadow_run_id=deferred_run["id"],
        event_type="started",
    )
    thin_challenger_metrics = {
        **challenger_metrics,
        "actionable_signals": 12,
    }
    await registry.save_paper_shadow_result(
        paper_shadow_run_id=deferred_run["id"],
        evaluator_version="ci-shadow-v1",
        champion_metrics=champion_metrics,
        challenger_metrics=thin_challenger_metrics,
        comparison_metrics=comparison_metrics,
        provenance={"execution_authority": False},
    )
    await registry.append_paper_shadow_event(
        paper_shadow_run_id=deferred_run["id"],
        event_type="completed",
    )
    await registry.append_challenger_event(
        challenger_id=deferred_challenger["id"],
        event_type="shadow_completed",
        source="paper_shadow",
    )

    deferred_decision = await gate.evaluate_next(
        challenger_id=deferred_challenger["id"]
    )
    assert deferred_decision is not None
    assert deferred_decision["decision"] == "DEFERRED"
    assert deferred_decision["evaluation_sequence_number"] == 1
    assert "insufficient_actionable_signals" in (
        deferred_decision["reason_codes"]
    )

    shadow_retry_service = PostgresPaperShadowRepository(
        database_url=DATABASE_URL
    )
    deferred_retry = await shadow_retry_service.start_next_shadow_run(
        champion_strategy_version_id=challenger_version["id"],
        challenger_id=deferred_challenger["id"],
        symbols=["BTC/USD", "ETH/USD"],
        forward_horizon_minutes=240,
        min_observations=192,
    )
    assert deferred_retry is not None
    assert deferred_retry["config_snapshot"]["min_observations"] == 384
    assert deferred_retry["config_snapshot"]["retry_kind"] == (
        "deferred_more_shadow_evidence"
    )

    rejected_version = await registry.create_strategy_version(
        lineage=f"ci-promotion-rejected-{suffix}",
        version=f"v1-{suffix}",
        strategy_type="weighted_signal_v1",
        config_snapshot={
            "lineage": f"ci-promotion-rejected-{suffix}",
            "entry_threshold": 0.42,
            "exit_threshold": 0.5,
        },
        provenance={"test": True, "promotion_evidence_override": True},
    )
    rejected_challenger = await registry.create_challenger(
        strategy_version_id=rejected_version["id"],
        parent_champion_version_id=challenger_version["id"],
        source_kind="manual",
        provenance={"test": True, "promotion_evidence_override": True},
    )
    await registry.append_challenger_event(
        challenger_id=rejected_challenger["id"],
        event_type="validation_passed",
        source="research",
    )
    await registry.append_challenger_event(
        challenger_id=rejected_challenger["id"],
        event_type="marked_eligible",
        source="research",
    )
    rejected_run = await registry.create_paper_shadow_run(
        challenger_id=rejected_challenger["id"],
        champion_strategy_version_id=challenger_version["id"],
        challenger_strategy_version_id=rejected_version["id"],
        provenance={"execution_authority": False},
    )
    await registry.append_paper_shadow_event(
        paper_shadow_run_id=rejected_run["id"],
        event_type="started",
    )
    rejected_challenger_metrics = {
        **challenger_metrics,
        "mean_action_quality_pct": "-0.05",
    }
    rejected_comparison_metrics = {
        **comparison_metrics,
        "mean_action_quality_delta_pct": "-0.25",
    }
    await registry.save_paper_shadow_result(
        paper_shadow_run_id=rejected_run["id"],
        evaluator_version="ci-shadow-v1",
        champion_metrics=champion_metrics,
        challenger_metrics=rejected_challenger_metrics,
        comparison_metrics=rejected_comparison_metrics,
        provenance={"execution_authority": False},
    )
    await registry.append_paper_shadow_event(
        paper_shadow_run_id=rejected_run["id"],
        event_type="completed",
    )
    await registry.append_challenger_event(
        challenger_id=rejected_challenger["id"],
        event_type="shadow_completed",
        source="paper_shadow",
    )

    rejected_decision = await gate.evaluate_next(
        challenger_id=rejected_challenger["id"]
    )
    assert rejected_decision is not None
    assert rejected_decision["decision"] == "REJECTED"
    assert rejected_decision["evaluation_sequence_number"] == 1
    assert rejected_decision["promotion_evidence_snapshot_id"] is not None
    assert (
        "non_positive_challenger_quality"
        in rejected_decision["reason_codes"]
    )

    rejected_detail = await registry.get_challenger(
        challenger_id=rejected_challenger["id"]
    )
    assert rejected_detail is not None
    assert rejected_detail["current_status"] == "rejected"

    history_after_rejection = await registry.list_champion_history(limit=1)
    assert history_after_rejection[0]["strategy_version_id"] == (
        challenger_version["id"]
    )

    stale_version = await registry.create_strategy_version(
        lineage=f"ci-promotion-stale-{suffix}",
        version=f"v1-{suffix}",
        strategy_type="weighted_signal_v1",
        config_snapshot={
            "lineage": f"ci-promotion-stale-{suffix}",
            "entry_threshold": 0.3,
            "exit_threshold": 0.5,
        },
        provenance={"test": True, "promotion_evidence_override": True},
    )
    stale_challenger = await registry.create_challenger(
        strategy_version_id=stale_version["id"],
        parent_champion_version_id=champion["id"],
        source_kind="manual",
        provenance={"test": True, "promotion_evidence_override": True},
    )
    await registry.append_challenger_event(
        challenger_id=stale_challenger["id"],
        event_type="validation_passed",
        source="research",
    )
    await registry.append_challenger_event(
        challenger_id=stale_challenger["id"],
        event_type="marked_eligible",
        source="research",
    )
    stale_run = await registry.create_paper_shadow_run(
        challenger_id=stale_challenger["id"],
        champion_strategy_version_id=champion["id"],
        challenger_strategy_version_id=stale_version["id"],
        provenance={"execution_authority": False},
    )
    await registry.append_paper_shadow_event(
        paper_shadow_run_id=stale_run["id"],
        event_type="started",
    )
    await registry.save_paper_shadow_result(
        paper_shadow_run_id=stale_run["id"],
        evaluator_version="ci-shadow-v1",
        champion_metrics=champion_metrics,
        challenger_metrics=challenger_metrics,
        comparison_metrics=comparison_metrics,
        provenance={"execution_authority": False},
    )
    await registry.append_paper_shadow_event(
        paper_shadow_run_id=stale_run["id"],
        event_type="completed",
    )
    await registry.append_challenger_event(
        challenger_id=stale_challenger["id"],
        event_type="shadow_completed",
        source="paper_shadow",
    )

    stale_decision = await gate.evaluate_next(
        challenger_id=stale_challenger["id"]
    )
    assert stale_decision is not None
    assert stale_decision["decision"] == "INVALIDATED"
    assert stale_decision["reason_code"] == "stale_champion_baseline"
    assert stale_decision["evaluation_sequence_number"] == 1

    stale_detail = await registry.get_challenger(
        challenger_id=stale_challenger["id"]
    )
    assert stale_detail is not None
    assert stale_detail["current_status"] == "invalidated"

    history_after_stale = await registry.list_champion_history(limit=1)
    assert history_after_stale[0]["strategy_version_id"] == (
        challenger_version["id"]
    )

    shadow = PostgresPaperShadowRepository(database_url=DATABASE_URL)
    retry_run = await shadow.start_next_shadow_run(
        champion_strategy_version_id=challenger_version["id"],
        challenger_id=stale_challenger["id"],
        symbols=["BTC/USD", "ETH/USD"],
        forward_horizon_minutes=240,
        min_observations=192,
    )
    assert retry_run is not None
    assert retry_run["champion_strategy_version_id"] == (
        challenger_version["id"]
    )
    assert retry_run["config_snapshot"]["retry_kind"] == (
        "invalidated_new_champion_baseline"
    )

    await registry.save_paper_shadow_result(
        paper_shadow_run_id=retry_run["id"],
        evaluator_version="ci-shadow-v1",
        champion_metrics=champion_metrics,
        challenger_metrics=challenger_metrics,
        comparison_metrics=comparison_metrics,
        provenance={"execution_authority": False},
    )
    await registry.append_paper_shadow_event(
        paper_shadow_run_id=retry_run["id"],
        event_type="completed",
    )
    await registry.append_challenger_event(
        challenger_id=stale_challenger["id"],
        event_type="shadow_completed",
        source="paper_shadow",
        source_ref={"paper_shadow_run_id": str(retry_run["id"])},
    )

    reevaluated = await gate.evaluate_next(
        challenger_id=stale_challenger["id"]
    )
    assert reevaluated is not None
    assert reevaluated["decision"] == "PROMOTED"
    assert reevaluated["evaluation_sequence_number"] == 2
    assert reevaluated["previous_evaluation_id"] == stale_decision["id"]
    assert reevaluated["paper_shadow_run_id"] == retry_run["id"]

    lifecycle = await registry.get_challenger(
        challenger_id=stale_challenger["id"]
    )
    assert lifecycle is not None
    assert lifecycle["current_status"] == "promoted"
    assert len(lifecycle["promotion_gate_decisions"]) == 2
