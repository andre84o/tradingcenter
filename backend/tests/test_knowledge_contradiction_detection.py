from __future__ import annotations

import asyncio
import os
from uuid import uuid4

import pytest

from app.services.knowledge_bank import canonical_fingerprint
from app.services.knowledge_contradiction_detection import (
    CONTRADICTION_DETECTOR_VERSION,
    detect_contradictions_for_item,
    evaluate_knowledge_contradiction,
)
from app.services.knowledge_repository import (
    PostgresKnowledgeRepository,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")


def _item(
    *,
    item_id: str,
    symbol: str = "BTC/USD",
    effect_direction: str = "positive",
    evidence_state: str = "ASSOCIATION_ONLY",
    threshold: str | None = None,
) -> dict:
    subject = {
        "kind": "feature",
        "feature_key": "resistance_room_15m_pct",
        "dimension": "entry",
    }
    claim = {
        "predicate": "feature_loss_association",
        "direction": (
            "higher_value_associated_with_win"
            if effect_direction == "positive"
            else "higher_value_associated_with_loss"
        ),
    }
    if threshold is not None:
        claim["threshold"] = threshold

    scope = {
        "symbols": [symbol],
        "timeframes": ["15m"],
        "regimes": ["trend:trend_up"],
        "lineage": "momentum-day",
        "strategy_version": "v1",
    }
    return {
        "id": item_id,
        "knowledge_type": "FEATURE_LOSS_ASSOCIATION",
        "subject_key": "feature:resistance_room_15m_pct",
        "subject": subject,
        "claim": claim,
        "scope": scope,
        "symbol_scope": [symbol],
        "timeframe_scope": ["15m"],
        "regime_scope": ["trend:trend_up"],
        "lineage": "momentum-day",
        "strategy_version": "v1",
        "strategy_version_id": None,
        "evidence_state": evidence_state,
        "evidence_type": "association",
        "effect_direction": effect_direction,
        "evidence_quality": "medium",
        "sample_size": 50,
        "metrics": {},
        "source_kind": "pytest",
        "source_id": f"source-{item_id}",
        "source_fingerprint": canonical_fingerprint(
            {"source": item_id}
        ),
        "claim_fingerprint": canonical_fingerprint(
            {
                "subject": subject,
                "claim": claim,
                "scope": scope,
            }
        ),
        "projector_name": "pytest",
        "projector_version": "v1",
        "provenance": {},
    }


def test_exact_semantic_opposites_are_contradictions() -> None:
    first = _item(
        item_id="11111111-1111-1111-1111-111111111111",
        effect_direction="positive",
    )
    second = _item(
        item_id="22222222-2222-2222-2222-222222222222",
        effect_direction="negative",
    )

    result = evaluate_knowledge_contradiction(
        first_item=first,
        second_item=second,
    )
    reverse = evaluate_knowledge_contradiction(
        first_item=second,
        second_item=first,
    )

    assert result["detector_version"] == (
        CONTRADICTION_DETECTOR_VERSION
    )
    assert result["contradiction"] is True
    assert result["decision"] == "CONTRADICTION"
    assert result["reason_code"] == "OPPOSING_EFFECT_DIRECTION"
    assert len(result["relation_fingerprint"]) == 64
    assert (
        result["relation_fingerprint"]
        == reverse["relation_fingerprint"]
    )
    assert not any(result["authority"].values())


def test_same_effect_direction_is_not_contradiction() -> None:
    first = _item(
        item_id="11111111-1111-1111-1111-111111111111"
    )
    second = _item(
        item_id="22222222-2222-2222-2222-222222222222"
    )

    result = evaluate_knowledge_contradiction(
        first_item=first,
        second_item=second,
    )

    assert result["contradiction"] is False
    assert result["reason_code"] == "EFFECT_DIRECTION_AGREES"


def test_cross_symbol_opposites_are_not_direct_contradictions() -> None:
    first = _item(
        item_id="11111111-1111-1111-1111-111111111111",
        symbol="BTC/USD",
        effect_direction="positive",
    )
    second = _item(
        item_id="22222222-2222-2222-2222-222222222222",
        symbol="ETH/USD",
        effect_direction="negative",
    )

    result = evaluate_knowledge_contradiction(
        first_item=first,
        second_item=second,
    )

    assert result["contradiction"] is False
    assert result["reason_code"] == (
        "DIFFERENT_SCOPE_OR_STRATEGY_CONTEXT"
    )


def test_different_rule_threshold_is_not_direct_contradiction() -> None:
    first = _item(
        item_id="11111111-1111-1111-1111-111111111111",
        effect_direction="positive",
        threshold="0.10",
    )
    second = _item(
        item_id="22222222-2222-2222-2222-222222222222",
        effect_direction="negative",
        threshold="0.20",
    )

    result = evaluate_knowledge_contradiction(
        first_item=first,
        second_item=second,
    )

    assert result["contradiction"] is False
    assert result["reason_code"] == "DIFFERENT_CONCEPT_SEMANTICS"


def test_insufficient_evidence_does_not_create_contradiction() -> None:
    first = _item(
        item_id="11111111-1111-1111-1111-111111111111",
        effect_direction="positive",
        evidence_state="INSUFFICIENT",
    )
    second = _item(
        item_id="22222222-2222-2222-2222-222222222222",
        effect_direction="negative",
    )

    result = evaluate_knowledge_contradiction(
        first_item=first,
        second_item=second,
    )

    assert result["contradiction"] is False
    assert result["reason_code"] == "INSUFFICIENT_EVIDENCE"


class _FakeRepository:
    def __init__(self, candidates: list[dict]) -> None:
        self.candidates = candidates
        self.relations: set[str] = set()

    async def find_retrieval_candidates(self, **_: object):
        return list(self.candidates)

    async def persist_contradiction(
        self,
        *,
        relation_fingerprint: str,
        **_: object,
    ) -> dict:
        reused = relation_fingerprint in self.relations
        self.relations.add(relation_fingerprint)
        return {
            "relation_id": 1,
            "relation_type": "CONTRADICTS",
            "relation_fingerprint": relation_fingerprint,
            "reused": reused,
        }


def test_detection_uses_c2_and_persists_idempotently() -> None:
    anchor = _item(
        item_id="11111111-1111-1111-1111-111111111111",
        effect_direction="positive",
    )
    opposite = _item(
        item_id="22222222-2222-2222-2222-222222222222",
        effect_direction="negative",
    )
    cross_symbol = _item(
        item_id="33333333-3333-3333-3333-333333333333",
        symbol="ETH/USD",
        effect_direction="negative",
    )
    repository = _FakeRepository(
        [opposite, cross_symbol]
    )

    first = asyncio.run(
        detect_contradictions_for_item(
            repository=repository,
            anchor_item=anchor,
            candidate_limit=10,
            persist=True,
        )
    )
    second = asyncio.run(
        detect_contradictions_for_item(
            repository=repository,
            anchor_item=anchor,
            candidate_limit=10,
            persist=True,
        )
    )

    assert first["scan_complete"] is True
    assert first["contradiction_count"] == 1
    assert first["persisted_count"] == 1
    assert first["reused_count"] == 0
    assert second["persisted_count"] == 0
    assert second["reused_count"] == 1
    assert not any(first["authority"].values())


@pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)
def test_postgres_contradiction_relation_is_idempotent() -> None:
    asyncio.run(_exercise_postgres_contradiction())


async def _exercise_postgres_contradiction() -> None:
    assert DATABASE_URL is not None
    repository = PostgresKnowledgeRepository(
        database_url=DATABASE_URL
    )
    token = uuid4().hex[:12]
    symbol = f"C3TEST-{token.upper()}/USD"
    feature = f"resistance_room_15m_pct_{token}"
    subject_key = f"feature:{feature}"

    def item(
        *,
        item_id: str,
        effect_direction: str,
    ) -> dict:
        subject = {
            "kind": "feature",
            "feature_key": feature,
            "dimension": "entry",
        }
        claim = {
            "predicate": "feature_loss_association",
            "direction": (
                "higher_value_associated_with_win"
                if effect_direction == "positive"
                else "higher_value_associated_with_loss"
            ),
        }
        scope = {
            "symbols": [symbol],
            "timeframes": ["15m"],
            "regimes": [],
            "lineage": f"c3-{token}",
            "strategy_version": "v1",
        }
        return {
            "id": item_id,
            "knowledge_type": "FEATURE_LOSS_ASSOCIATION",
            "subject_key": subject_key,
            "subject": subject,
            "claim": claim,
            "scope": scope,
            "symbol_scope": [symbol],
            "timeframe_scope": ["15m"],
            "regime_scope": [],
            "lineage": f"c3-{token}",
            "strategy_version": "v1",
            "strategy_version_id": None,
            "evidence_state": "ASSOCIATION_ONLY",
            "evidence_type": "association",
            "effect_direction": effect_direction,
            "evidence_quality": "medium",
            "sample_size": 25,
            "metrics": {},
            "source_kind": "c3-ci",
            "source_id": f"c3-source-{token}",
            "source_fingerprint": canonical_fingerprint(
                {"source": token}
            ),
            "claim_fingerprint": canonical_fingerprint(
                {
                    "subject": subject,
                    "claim": claim,
                    "scope": scope,
                }
            ),
            "projector_name": "c3-ci",
            "projector_version": "v1",
            "provenance": {},
        }

    positive = item(
        item_id=str(uuid4()),
        effect_direction="positive",
    )
    negative = item(
        item_id=str(uuid4()),
        effect_direction="negative",
    )
    run_key = canonical_fingerprint(
        {"c3_test": token}
    )
    projected = await repository.project_items(
        run_key=run_key,
        projector_name="c3-ci",
        projector_version="v1",
        source_kind="c3-ci",
        source_id=f"c3-source-{token}",
        source_fingerprint=positive["source_fingerprint"],
        items=[positive, negative],
    )
    assert projected["item_count"] == 2

    persisted = await repository.list_items(
        subject_key=subject_key,
        symbol=symbol,
        limit=10,
    )
    assert len(persisted) == 2
    anchor = next(
        row
        for row in persisted
        if row["effect_direction"] == "positive"
    )

    first = await detect_contradictions_for_item(
        repository=repository,
        anchor_item=anchor,
        candidate_limit=20,
        persist=True,
    )
    second = await detect_contradictions_for_item(
        repository=repository,
        anchor_item=anchor,
        candidate_limit=20,
        persist=True,
    )

    assert first["contradiction_count"] == 1
    assert first["persisted_count"] == 1
    assert first["reused_count"] == 0
    assert second["persisted_count"] == 0
    assert second["reused_count"] == 1
