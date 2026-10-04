import asyncio
import os
from uuid import uuid4

import pytest

from app.services.challenger_repository import PostgresChallengerRepository
from app.services.promotion_gate import (
    PostgresPromotionGateRepository,
    evaluate_promotion_policy,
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


def test_frozen_promotion_policy_promotes_only_superior_quality() -> None:
    champion, challenger, comparison = _passing_metrics()
    result = evaluate_promotion_policy(
        champion_metrics=champion,
        challenger_metrics=challenger,
        comparison_metrics=comparison,
    )
    assert result["decision"] == "PROMOTED"
    assert result["reason_code"] == "promotion_gate_passed"

    comparison["positive_action_rate_delta_pct"] = "0"
    rejected = evaluate_promotion_policy(
        champion_metrics=champion,
        challenger_metrics=challenger,
        comparison_metrics=comparison,
    )
    assert rejected["decision"] == "REJECTED"
    assert (
        rejected["reason_code"]
        == "positive_action_rate_not_superior"
    )


def test_promotion_policy_rejects_thin_actionable_sample() -> None:
    champion, challenger, comparison = _passing_metrics()
    challenger["actionable_signals"] = 23
    result = evaluate_promotion_policy(
        champion_metrics=champion,
        challenger_metrics=challenger,
        comparison_metrics=comparison,
    )
    assert result["decision"] == "REJECTED"
    assert result["reason_code"] == "insufficient_actionable_signals"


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
        provenance={"test": True},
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
        provenance={"test": True},
    )
    challenger = await registry.create_challenger(
        strategy_version_id=challenger_version["id"],
        parent_champion_version_id=champion["id"],
        source_kind="manual",
        provenance={"test": True},
    )
    await registry.record_champion_transition(
        strategy_version_id=champion["id"],
        action="seeded",
        reason_code="ci_seed",
        provenance={"test": True},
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


    stale_version = await registry.create_strategy_version(
        lineage=f"ci-promotion-stale-{suffix}",
        version=f"v1-{suffix}",
        strategy_type="weighted_signal_v1",
        config_snapshot={
            "lineage": f"ci-promotion-stale-{suffix}",
            "entry_threshold": 0.3,
            "exit_threshold": 0.5,
        },
        provenance={"test": True},
    )
    stale_challenger = await registry.create_challenger(
        strategy_version_id=stale_version["id"],
        parent_champion_version_id=champion["id"],
        source_kind="manual",
        provenance={"test": True},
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
    await registry.save_paper_shadow_result(
        paper_shadow_run_id=stale_run["id"],
        evaluator_version="ci-shadow-v1",
        champion_metrics=champion_metrics,
        challenger_metrics=challenger_metrics,
        comparison_metrics=comparison_metrics,
        provenance={"execution_authority": False},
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
    assert stale_decision["decision"] == "REJECTED"
    assert stale_decision["reason_code"] == "stale_champion_baseline"

    stale_detail = await registry.get_challenger(
        challenger_id=stale_challenger["id"]
    )
    assert stale_detail is not None
    assert stale_detail["current_status"] == "rejected"

    history_after_stale = await registry.list_champion_history(limit=1)
    assert history_after_stale[0]["strategy_version_id"] == (
        challenger_version["id"]
    )
