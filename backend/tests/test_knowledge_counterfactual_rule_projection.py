from __future__ import annotations

import asyncio
from uuid import UUID

import pytest

import app.services.knowledge_counterfactual_rule_projection as projection


CANDIDATE_ID = UUID(
    "5fcc47bf-e505-5b6b-be39-49e151f67853"
)


class _ResearchRepository:
    def __init__(self, *, with_decision: bool = True) -> None:
        self.with_decision = with_decision

    async def get_strategy_candidate(
        self,
        *,
        candidate_id: UUID,
    ):
        assert candidate_id == CANDIDATE_ID
        validation = {}
        if self.with_decision:
            validation[
                projection.DECISION_SUMMARY_KEY
            ] = {"persisted": True}
        return {
            "id": str(candidate_id),
            "status": "rejected",
            "lineage": "trend-pullback-v1",
            "strategy_type": "research_rule_spec_v1",
            "validation_summary": validation,
        }


class _KnowledgeRepository:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def project_items(self, **kwargs):
        self.calls.append(kwargs)
        return {
            "projection_run_id": (
                "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
            ),
            "item_count": len(kwargs["items"]),
            "reused": len(self.calls) > 1,
        }

    async def get_projection_items(
        self,
        *,
        projection_run_id: str,
    ):
        assert projection_run_id == (
            "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        )
        return []


def test_persisted_decision_projects_idempotently(
    monkeypatch,
) -> None:
    build_calls: list[dict] = []

    def fake_build(*, decision, candidate):
        build_calls.append(
            {
                "decision": decision,
                "candidate": candidate,
            }
        )
        return (
            "a" * 64,
            "b" * 64,
            [
                {"knowledge_type": "COUNTERFACTUAL_RULE_DECISION"},
                {
                    "knowledge_type": (
                        "COUNTERFACTUAL_RULE_SYMBOL_RESULT"
                    )
                },
                {
                    "knowledge_type": (
                        "COUNTERFACTUAL_RULE_SYMBOL_RESULT"
                    )
                },
            ],
        )

    monkeypatch.setattr(
        projection,
        "build_counterfactual_decision_items",
        fake_build,
    )

    research = _ResearchRepository()
    knowledge = _KnowledgeRepository()

    first = asyncio.run(
        projection.project_persisted_counterfactual_rule_decision_knowledge(
            research_repository=research,
            knowledge_repository=knowledge,
            candidate_id=CANDIDATE_ID,
        )
    )
    second = asyncio.run(
        projection.project_persisted_counterfactual_rule_decision_knowledge(
            research_repository=research,
            knowledge_repository=knowledge,
            candidate_id=CANDIDATE_ID,
        )
    )

    assert first["candidate_id"] == str(CANDIDATE_ID)
    assert first["knowledge_item_count"] == 3
    assert first["reused"] is False
    assert second["reused"] is True
    assert first["closed_learning_loop_error"] is None
    assert first["closed_learning_loop"]["knowledge_item_count"] == 0
    assert len(build_calls) == 2
    assert knowledge.calls[0]["source_id"] == str(CANDIDATE_ID)
    assert (
        knowledge.calls[0]["run_key"]
        == knowledge.calls[1]["run_key"]
        == "b" * 64
    )
    assert not any(first["authority"].values())


def test_missing_persisted_decision_fails_closed() -> None:
    with pytest.raises(
        ValueError,
        match="has no persisted",
    ):
        asyncio.run(
            projection.project_persisted_counterfactual_rule_decision_knowledge(
                research_repository=_ResearchRepository(
                    with_decision=False
                ),
                knowledge_repository=_KnowledgeRepository(),
                candidate_id=CANDIDATE_ID,
            )
        )
