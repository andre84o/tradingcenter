from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from app.services.closed_learning_loop import (
    CLOSED_LOOP_SYNTHESIS_VERSION,
    build_trigger_hypothesis_synthesis,
    process_projection_for_closed_learning_loop,
)
from app.services.knowledge_bank import canonical_fingerprint
from app.services.knowledge_reevaluation import (
    evaluate_reevaluation_pair,
)
from app.services.knowledge_retrieval import (
    build_retrieval_query,
    rank_relevant_knowledge,
)


BASE_TIME = datetime(2026, 10, 6, 8, 0, tzinfo=timezone.utc)


def _item(
    *,
    item_id: str,
    created_at: datetime,
    source_id: str,
    evidence_state: str,
    evidence_quality: str = "medium",
) -> dict:
    subject = {
        "kind": "feature",
        "feature_key": "resistance_room_15m_pct",
        "dimension": "entry",
    }
    claim = {
        "predicate": "feature_loss_association",
        "direction": "higher_value_associated_with_win",
    }
    scope = {
        "symbols": ["BTC/USD"],
        "timeframes": ["15m"],
        "regimes": ["trend:trend_up"],
        "lineage": "momentum-day",
        "strategy_version": "v1",
    }
    return {
        "id": item_id,
        "created_at": created_at,
        "knowledge_type": "FEATURE_LOSS_ASSOCIATION",
        "subject_key": "feature:resistance_room_15m_pct",
        "subject": subject,
        "claim": claim,
        "scope": scope,
        "symbol_scope": ["BTC/USD"],
        "timeframe_scope": ["15m"],
        "regime_scope": ["trend:trend_up"],
        "lineage": "momentum-day",
        "strategy_version": "v1",
        "strategy_version_id": None,
        "evidence_state": evidence_state,
        "evidence_type": "association",
        "effect_direction": "positive",
        "evidence_quality": evidence_quality,
        "sample_size": 30,
        "metrics": {},
        "source_kind": "pytest",
        "source_id": source_id,
        "source_fingerprint": canonical_fingerprint(
            {"source": source_id}
        ),
        "claim_fingerprint": canonical_fingerprint(
            {
                "subject": subject,
                "claim": claim,
                "scope": scope,
                "source_id": source_id,
            }
        ),
        "projector_name": "pytest",
        "projector_version": "v1",
        "provenance": {},
    }


def _anchor_and_prior() -> tuple[dict, dict]:
    prior = _item(
        item_id="11111111-1111-4111-8111-111111111111",
        created_at=BASE_TIME,
        source_id="older-association",
        evidence_state="ASSOCIATION_ONLY",
    )
    anchor = _item(
        item_id="22222222-2222-4222-8222-222222222222",
        created_at=BASE_TIME + timedelta(hours=1),
        source_id="new-observation",
        evidence_state="OBSERVED",
    )
    return anchor, prior


def _retrieval(anchor: dict, prior: dict) -> dict:
    query = build_retrieval_query(anchor)
    ranked = rank_relevant_knowledge(
        query=query,
        candidates=[prior],
        limit=20,
    )
    return {
        "retrieval_version": "knowledge-retrieval-v1",
        "query": query,
        "candidate_count": 1,
        "candidate_limit": 500,
        "candidate_scan_truncated": False,
        "matched_count": ranked["matched_count"],
        "retrieved_count": len(ranked["items"]),
        "retrieval_complete": True,
        "eligible_for_downstream_reasoning": True,
        "items": ranked["items"],
        "blocked": ranked["blocked"],
        "blocked_count": ranked["blocked_count"],
        "authority": {
            "candidate_creation": False,
            "paper": False,
            "promotion": False,
            "live": False,
        },
    }


def test_trigger_synthesis_runs_d1_d2_d3_and_stops_before_d4() -> None:
    anchor, prior = _anchor_and_prior()
    evaluation = evaluate_reevaluation_pair(
        anchor_item=anchor,
        prior_item=prior,
    )
    assert evaluation["triggered"] is True

    result = build_trigger_hypothesis_synthesis(
        anchor_item=anchor,
        prior_item=prior,
        evaluation=evaluation,
        retrieval=_retrieval(anchor, prior),
    )

    assert result["synthesis_version"] == CLOSED_LOOP_SYNTHESIS_VERSION
    assert result["selected_hypothesis"] is not None
    assert result["ranking"]["eligible_count"] == 1
    assert result["next_stage"] == "test_plan_generation"
    assert result["automatic_test_plan_generation"] is False
    assert not any(result["authority"].values())


class _FakeRepository:
    def __init__(self, anchor: dict, prior: dict) -> None:
        self.anchor = anchor
        self.prior = prior
        self.persisted_basis = None
        self.persisted_relations: list[dict] = []

    async def get_projection_items(
        self,
        *,
        projection_run_id: str,
    ) -> list[dict]:
        assert projection_run_id == "projection-1"
        return [self.anchor]

    async def find_retrieval_candidates(self, **kwargs) -> list[dict]:
        return [self.prior]

    async def persist_relation(self, **kwargs):
        self.persisted_relations.append(kwargs)
        return {
            "relation_id": len(self.persisted_relations),
            "relation_type": kwargs["relation_type"],
            "relation_fingerprint": kwargs[
                "relation_fingerprint"
            ],
            "reused": False,
        }

    async def persist_contradiction(self, **kwargs):
        raise AssertionError("maturity upgrade is not a contradiction")

    async def persist_reevaluation_trigger(self, **kwargs):
        self.persisted_basis = kwargs["basis"]
        return {
            "trigger_id": 1,
            "trigger_fingerprint": kwargs["trigger_fingerprint"],
            "trigger_type": kwargs["trigger_type"],
            "priority": kwargs["priority"],
            "reused": False,
        }


def test_projection_closed_loop_persists_trigger_with_synthesis() -> None:
    anchor, prior = _anchor_and_prior()
    repository = _FakeRepository(anchor, prior)

    result = asyncio.run(
        process_projection_for_closed_learning_loop(
            repository=repository,
            projection_run_id="projection-1",
        )
    )

    assert result["knowledge_item_count"] == 1
    assert result["relation_count"] == 1
    assert result["persisted_relation_count"] == 1
    assert result["trigger_count"] == 1
    assert result["persisted_trigger_count"] == 1
    assert result["selected_hypothesis_count"] == 1
    assert result["next_stage"] == "test_plan_generation"
    assert not any(result["authority"].values())

    assert isinstance(repository.persisted_basis, dict)
    synthesis = repository.persisted_basis["hypothesis_synthesis"]
    assert synthesis["selected_hypothesis"] is not None
    assert synthesis["automatic_test_plan_generation"] is False
    assert not any(synthesis["authority"].values())


class _FakeEvolutionRepository:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def enqueue(self, **kwargs):
        self.calls.append(dict(kwargs))
        return {
            "id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            "status": "queued",
            "reused": False,
        }


def test_projection_queues_selected_hypothesis_for_evolution() -> None:
    anchor, prior = _anchor_and_prior()
    repository = _FakeRepository(anchor, prior)
    evolution_repository = _FakeEvolutionRepository()

    result = asyncio.run(
        process_projection_for_closed_learning_loop(
            repository=repository,
            projection_run_id="projection-1",
            evolution_repository=evolution_repository,
        )
    )

    assert result["selected_hypothesis_count"] == 1
    assert result["queued_evolution_count"] == 1
    assert result["reused_evolution_count"] == 0
    assert result["next_stage"] == "closed_learning_evolution_queue"
    assert len(evolution_repository.calls) == 1

    queued = evolution_repository.calls[0]
    assert queued["trigger_id"] == 1
    assert len(queued["trigger_fingerprint"]) == 64
    assert len(queued["synthesis_fingerprint"]) == 64
    assert len(queued["hypothesis_identity_fingerprint"]) == 64


def test_projection_replay_does_not_auto_queue_evolution() -> None:
    anchor, prior = _anchor_and_prior()
    repository = _FakeRepository(anchor, prior)
    repository.database_url = (
        "postgresql://unused:unused@localhost/unused"
    )

    result = asyncio.run(
        process_projection_for_closed_learning_loop(
            repository=repository,
            projection_run_id="projection-1",
            queue_evolution=False,
        )
    )

    assert result["selected_hypothesis_count"] == 1
    assert result["queued_evolution_count"] == 0
    assert result["reused_evolution_count"] == 0
    assert result["next_stage"] == "test_plan_generation"
