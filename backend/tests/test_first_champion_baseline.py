"""S2 option A: the unvalidated incumbent seed is never a Champion baseline.

docs/self-improving-system-plan.md, "S2. Stäng sidodörrarna" (owner decision
2026-10-27). The Shadow seed picked from an agent stays only as the reference
strategy Shadow runs against; the first real Champion is judged on the
absolute checks alone and has no previous Champion to roll back to.
"""
import asyncio
import os
from uuid import uuid4

import pytest

from app.services.promotion_gate import (
    evaluate_promotion_policy,
    is_unvalidated_incumbent_seed,
    promotion_policy_snapshot,
)

SEED = {"action": "seeded", "reason_code": "paper_incumbent_seed"}


def metrics(quality_delta="-0.10", rate_delta="-4", champion_actionable=0):
    champion = {
        "observation_count": 192,
        "actionable_signals": champion_actionable,
        "mean_action_quality_pct": "0.45",
        "positive_action_rate_pct": "62",
    }
    challenger = {
        "observation_count": 192,
        "actionable_signals": 44,
        "mean_action_quality_pct": "0.35",
        "positive_action_rate_pct": "58",
    }
    comparison = {
        "observation_count": 192,
        "mean_action_quality_delta_pct": quality_delta,
        "positive_action_rate_delta_pct": rate_delta,
    }
    return champion, challenger, comparison


def decide(*, validated, **overrides):
    champion, challenger, comparison = metrics()
    challenger.update(overrides)
    return evaluate_promotion_policy(
        champion_metrics=champion,
        challenger_metrics=challenger,
        comparison_metrics=comparison,
        manual_evidence_override=True,
        champion_baseline_validated=validated,
    )


def test_seed_is_recognised_and_promoted_rows_are_not():
    assert is_unvalidated_incumbent_seed(SEED)
    assert not is_unvalidated_incumbent_seed({"action": "promoted", "reason_code": "promotion_gate_passed"})
    assert not is_unvalidated_incumbent_seed({"action": "seeded", "reason_code": "ci_seed"})
    assert not is_unvalidated_incumbent_seed(None)


def test_against_a_validated_champion_the_deltas_still_reject():
    result = decide(validated=True)
    assert result["decision"] in {"REJECTED", "DEFERRED"}
    assert result["decision"] != "PROMOTED"


def test_against_the_seed_only_the_absolute_checks_apply():
    result = decide(validated=False)
    assert result["decision"] == "PROMOTED"
    assert result["checks"]["champion_baseline_validated"] is False
    assert "first_champion_without_validated_baseline" in result["reason_details"]


def test_absolute_checks_still_hold_without_a_baseline():
    assert decide(validated=False, actionable_signals=10)["reason_code"] == (
        "insufficient_actionable_signals"
    )
    assert decide(validated=False, mean_action_quality_pct="-0.1")["decision"] == "REJECTED"
    assert decide(validated=False, positive_action_rate_pct="40")["decision"] == "REJECTED"


def test_policy_snapshot_records_the_rule():
    rule = promotion_policy_snapshot()["first_champion_without_validated_baseline"]
    assert rule["champion_relative_checks"] == "not_applied"
    assert rule["previous_champion_version_id"] is None


DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_postgres_first_champion_has_no_previous_version():
    from app.services.challenger_repository import PostgresChallengerRepository
    from app.services.promotion_gate import PostgresPromotionGateRepository

    async def scenario():
        suffix = uuid4().hex[:10]
        registry = PostgresChallengerRepository(database_url=DATABASE_URL)
        gate = PostgresPromotionGateRepository(database_url=DATABASE_URL)
        provenance = {"test": True, "promotion_evidence_override": True}
        seed = await registry.create_strategy_version(
            lineage=f"paper-incumbent:ci-{suffix}", version=f"agent-{suffix}",
            strategy_type="weighted_signal_v1",
            config_snapshot={"lineage": f"ci-{suffix}", "entry_threshold": 0.5},
            provenance=provenance,
        )
        version = await registry.create_strategy_version(
            lineage=f"ci-first-champion-{suffix}", version=f"v1-{suffix}",
            strategy_type="weighted_signal_v1",
            config_snapshot={"lineage": f"ci-first-{suffix}", "entry_threshold": 0.4},
            provenance=provenance,
        )
        challenger = await registry.create_challenger(
            strategy_version_id=version["id"], parent_champion_version_id=seed["id"],
            source_kind="manual", provenance=provenance,
        )
        await registry.record_champion_transition(
            strategy_version_id=seed["id"], action="seeded",
            reason_code="paper_incumbent_seed", provenance=provenance,
        )
        for event in ("validation_passed", "marked_eligible"):
            await registry.append_challenger_event(
                challenger_id=challenger["id"], event_type=event, source="research",
            )
        run = await registry.create_paper_shadow_run(
            challenger_id=challenger["id"], champion_strategy_version_id=seed["id"],
            challenger_strategy_version_id=version["id"],
            provenance={"execution_authority": False},
        )
        await registry.append_paper_shadow_event(paper_shadow_run_id=run["id"], event_type="started")
        champion_metrics, challenger_metrics, comparison = metrics()
        await registry.save_paper_shadow_result(
            paper_shadow_run_id=run["id"], evaluator_version="ci-shadow-v1",
            champion_metrics=champion_metrics, challenger_metrics=challenger_metrics,
            comparison_metrics=comparison,
            provenance={"execution_authority": False, "promotion_authority": False},
        )
        await registry.append_paper_shadow_event(paper_shadow_run_id=run["id"], event_type="completed")
        await registry.append_challenger_event(
            challenger_id=challenger["id"], event_type="shadow_completed", source="paper_shadow",
        )
        decision = await gate.evaluate_next(challenger_id=challenger["id"])
        history = await registry.list_champion_history(limit=1)
        return decision, history[0], seed, version

    decision, latest, seed, version = asyncio.run(scenario())
    assert decision["decision"] == "PROMOTED"
    assert latest["action"] == "promoted"
    assert latest["strategy_version_id"] == version["id"]
    assert latest["previous_champion_version_id"] is None
    assert latest["reason_details"]["first_champion"] is True
    assert latest["reason_details"]["replaced_unvalidated_seed_version_id"] == str(seed["id"])
