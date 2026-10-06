from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import os
from uuid import uuid4

import pytest

from app.services.knowledge_bank import canonical_fingerprint
from app.services.knowledge_reevaluation import (
    REEVALUATION_TRIGGER_VERSION,
    evaluate_reevaluation_pair,
    scan_reevaluation_triggers_for_item,
)
from app.services.knowledge_repository import (
    PostgresKnowledgeRepository,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")
BASE_TIME = datetime(2026, 10, 6, 8, 0, tzinfo=timezone.utc)


def _item(
    *,
    item_id: str,
    created_at: datetime,
    source_id: str,
    symbol: str = "BTC/USD",
    lineage: str = "momentum-day",
    evidence_state: str = "ASSOCIATION_ONLY",
    evidence_type: str = "association",
    effect_direction: str = "positive",
    evidence_quality: str = "medium",
    sample_size: int = 25,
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
    scope = {
        "symbols": [symbol],
        "timeframes": ["15m"],
        "regimes": ["trend:trend_up"],
        "lineage": lineage,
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
        "symbol_scope": [symbol],
        "timeframe_scope": ["15m"],
        "regime_scope": ["trend:trend_up"],
        "lineage": lineage,
        "strategy_version": "v1",
        "strategy_version_id": None,
        "evidence_state": evidence_state,
        "evidence_type": evidence_type,
        "effect_direction": effect_direction,
        "evidence_quality": evidence_quality,
        "sample_size": sample_size,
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


def test_exact_new_contradiction_triggers_high_priority() -> None:
    prior = _item(
        item_id="11111111-1111-1111-1111-111111111111",
        created_at=BASE_TIME,
        source_id="older-negative",
        evidence_state="OBSERVED",
        effect_direction="negative",
    )
    anchor = _item(
        item_id="22222222-2222-2222-2222-222222222222",
        created_at=BASE_TIME + timedelta(hours=1),
        source_id="new-positive",
        evidence_state="OBSERVED",
        effect_direction="positive",
    )

    result = evaluate_reevaluation_pair(
        anchor_item=anchor,
        prior_item=prior,
    )

    assert result["triggered"] is True
    assert result["trigger_type"] == (
        "CONTRADICTORY_NEW_EVIDENCE"
    )
    assert result["priority"] == "HIGH"
    assert result["contradiction"]["decision"] == (
        "CONTRADICTION"
    )
    assert result["hypothesis_seed"]["next_stage"] == (
        "hypothesis_synthesis"
    )
    assert not any(result["authority"].values())


def test_positive_evidence_revives_prior_insufficient_item() -> None:
    prior = _item(
        item_id="11111111-1111-1111-1111-111111111111",
        created_at=BASE_TIME,
        source_id="older-insufficient",
        evidence_state="INSUFFICIENT",
        effect_direction="positive",
    )
    anchor = _item(
        item_id="22222222-2222-2222-2222-222222222222",
        created_at=BASE_TIME + timedelta(hours=1),
        source_id="new-association",
        evidence_state="ASSOCIATION_ONLY",
        effect_direction="positive",
        evidence_quality="weak",
    )

    result = evaluate_reevaluation_pair(
        anchor_item=anchor,
        prior_item=prior,
    )

    assert result["triggered"] is True
    assert result["trigger_type"] == (
        "REVIVAL_AFTER_INSUFFICIENT"
    )
    assert result["priority"] == "MEDIUM"


def test_mature_positive_evidence_revives_weak_association() -> None:
    prior = _item(
        item_id="11111111-1111-1111-1111-111111111111",
        created_at=BASE_TIME,
        source_id="older-association",
        evidence_state="ASSOCIATION_ONLY",
        effect_direction="positive",
    )
    anchor = _item(
        item_id="22222222-2222-2222-2222-222222222222",
        created_at=BASE_TIME + timedelta(hours=1),
        source_id="new-observation",
        evidence_state="OBSERVED",
        effect_direction="positive",
    )

    result = evaluate_reevaluation_pair(
        anchor_item=anchor,
        prior_item=prior,
    )

    assert result["triggered"] is True
    assert result["trigger_type"] == (
        "REVIVAL_AFTER_WEAK_ASSOCIATION"
    )


def test_positive_mature_cross_scope_evidence_can_revive_negative() -> None:
    prior = _item(
        item_id="11111111-1111-1111-1111-111111111111",
        created_at=BASE_TIME,
        source_id="btc-negative",
        symbol="BTC/USD",
        evidence_state="TESTED_NOT_SUPPORTED",
        evidence_type="counterfactual",
        effect_direction="negative",
    )
    anchor = _item(
        item_id="22222222-2222-2222-2222-222222222222",
        created_at=BASE_TIME + timedelta(hours=1),
        source_id="eth-positive",
        symbol="ETH/USD",
        evidence_state="TESTED_SUPPORTED",
        evidence_type="counterfactual",
        effect_direction="positive",
    )

    result = evaluate_reevaluation_pair(
        anchor_item=anchor,
        prior_item=prior,
    )

    assert result["triggered"] is True
    assert result["trigger_type"] == (
        "CONTEXTUAL_REVIVAL_AFTER_NEGATIVE_EVIDENCE"
    )
    assert result["priority"] == "HIGH"
    assert result["contradiction"]["decision"] == (
        "NO_CONTRADICTION"
    )


def test_same_source_does_not_create_trigger() -> None:
    prior = _item(
        item_id="11111111-1111-1111-1111-111111111111",
        created_at=BASE_TIME,
        source_id="same-source",
        evidence_state="INSUFFICIENT",
    )
    anchor = _item(
        item_id="22222222-2222-2222-2222-222222222222",
        created_at=BASE_TIME + timedelta(hours=1),
        source_id="same-source",
        evidence_state="ASSOCIATION_ONLY",
    )

    result = evaluate_reevaluation_pair(
        anchor_item=anchor,
        prior_item=prior,
    )

    assert result["triggered"] is False
    assert result["reason_code"] == "SAME_SOURCE_EVIDENCE"


def test_older_anchor_does_not_create_trigger() -> None:
    prior = _item(
        item_id="11111111-1111-1111-1111-111111111111",
        created_at=BASE_TIME + timedelta(hours=1),
        source_id="future-prior",
        evidence_state="INSUFFICIENT",
    )
    anchor = _item(
        item_id="22222222-2222-2222-2222-222222222222",
        created_at=BASE_TIME,
        source_id="older-anchor",
        evidence_state="ASSOCIATION_ONLY",
    )

    result = evaluate_reevaluation_pair(
        anchor_item=anchor,
        prior_item=prior,
    )

    assert result["triggered"] is False
    assert result["reason_code"] == (
        "ANCHOR_NOT_NEWER_THAN_PRIOR"
    )


class _FakeRepository:
    def __init__(self, candidates: list[dict]) -> None:
        self.candidates = candidates
        self.contradictions: set[str] = set()
        self.triggers: set[str] = set()

    async def find_retrieval_candidates(self, **_: object):
        return list(self.candidates)

    async def persist_contradiction(
        self,
        *,
        relation_fingerprint: str,
        **_: object,
    ) -> dict:
        reused = relation_fingerprint in self.contradictions
        self.contradictions.add(relation_fingerprint)
        return {
            "relation_id": 1,
            "relation_type": "CONTRADICTS",
            "relation_fingerprint": relation_fingerprint,
            "reused": reused,
        }

    async def persist_reevaluation_trigger(
        self,
        *,
        trigger_fingerprint: str,
        trigger_type: str,
        priority: str,
        **_: object,
    ) -> dict:
        reused = trigger_fingerprint in self.triggers
        self.triggers.add(trigger_fingerprint)
        return {
            "trigger_id": 1,
            "trigger_fingerprint": trigger_fingerprint,
            "trigger_type": trigger_type,
            "priority": priority,
            "reused": reused,
        }


def test_scan_persists_trigger_and_contradiction_idempotently() -> None:
    prior = _item(
        item_id="11111111-1111-1111-1111-111111111111",
        created_at=BASE_TIME,
        source_id="older-negative",
        evidence_state="OBSERVED",
        effect_direction="negative",
    )
    anchor = _item(
        item_id="22222222-2222-2222-2222-222222222222",
        created_at=BASE_TIME + timedelta(hours=1),
        source_id="new-positive",
        evidence_state="OBSERVED",
        effect_direction="positive",
    )
    repository = _FakeRepository([prior])

    first = asyncio.run(
        scan_reevaluation_triggers_for_item(
            repository=repository,
            anchor_item=anchor,
            candidate_limit=10,
            persist=True,
        )
    )
    second = asyncio.run(
        scan_reevaluation_triggers_for_item(
            repository=repository,
            anchor_item=anchor,
            candidate_limit=10,
            persist=True,
        )
    )

    assert first["scan_complete"] is True
    assert first["trigger_count"] == 1
    assert first["persisted_count"] == 1
    assert first["contradiction_persisted_count"] == 1
    assert second["persisted_count"] == 0
    assert second["reused_count"] == 1
    assert second["contradiction_reused_count"] == 1


@pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)
def test_postgres_reevaluation_trigger_is_idempotent() -> None:
    asyncio.run(_exercise_postgres_reevaluation())


async def _exercise_postgres_reevaluation() -> None:
    assert DATABASE_URL is not None
    repository = PostgresKnowledgeRepository(
        database_url=DATABASE_URL
    )
    token = uuid4().hex[:12]
    symbol = f"C4TEST-{token.upper()}/USD"
    lineage = f"c4-{token}"
    feature = f"resistance_room_173m_pct_{token}"
    subject_key = f"feature:{feature}"

    def persisted_item(
        *,
        effect_direction: str,
        source_id: str,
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
            "timeframes": ["173m"],
            "regimes": [],
            "lineage": lineage,
            "strategy_version": "v1",
        }
        return {
            "knowledge_type": "FEATURE_LOSS_ASSOCIATION",
            "subject_key": subject_key,
            "subject": subject,
            "claim": claim,
            "scope": scope,
            "symbol_scope": [symbol],
            "timeframe_scope": ["173m"],
            "regime_scope": [],
            "lineage": lineage,
            "strategy_version": "v1",
            "strategy_version_id": None,
            "evidence_state": "OBSERVED",
            "evidence_type": "association",
            "effect_direction": effect_direction,
            "evidence_quality": "medium",
            "sample_size": 30,
            "metrics": {},
            "source_kind": "c4-ci",
            "source_id": source_id,
            "source_fingerprint": canonical_fingerprint(
                {"source_id": source_id}
            ),
            "claim_fingerprint": canonical_fingerprint(
                {
                    "subject": subject,
                    "claim": claim,
                    "scope": scope,
                    "source_id": source_id,
                }
            ),
            "projector_name": "c4-ci",
            "projector_version": "v1",
            "provenance": {},
        }

    prior = persisted_item(
        effect_direction="negative",
        source_id=f"prior-{token}",
    )
    prior_run_key = canonical_fingerprint(
        {"c4_prior": token}
    )
    prior_projection = await repository.project_items(
        run_key=prior_run_key,
        projector_name="c4-ci",
        projector_version="v1",
        source_kind="c4-ci",
        source_id=prior["source_id"],
        source_fingerprint=prior["source_fingerprint"],
        items=[prior],
    )
    assert prior_projection["item_count"] == 1

    anchor = persisted_item(
        effect_direction="positive",
        source_id=f"anchor-{token}",
    )
    anchor_run_key = canonical_fingerprint(
        {"c4_anchor": token}
    )
    anchor_projection = await repository.project_items(
        run_key=anchor_run_key,
        projector_name="c4-ci",
        projector_version="v1",
        source_kind="c4-ci",
        source_id=anchor["source_id"],
        source_fingerprint=anchor["source_fingerprint"],
        items=[anchor],
    )
    assert anchor_projection["item_count"] == 1

    rows = await repository.list_items(
        subject_key=subject_key,
        symbol=symbol,
        limit=10,
    )
    assert len(rows) == 2
    persisted_anchor = next(
        row
        for row in rows
        if row["effect_direction"] == "positive"
    )

    first = await scan_reevaluation_triggers_for_item(
        repository=repository,
        anchor_item=persisted_anchor,
        candidate_limit=50,
        persist=True,
    )
    second = await scan_reevaluation_triggers_for_item(
        repository=repository,
        anchor_item=persisted_anchor,
        candidate_limit=50,
        persist=True,
    )

    assert first["trigger_count"] == 1
    assert first["persisted_count"] == 1
    assert first["contradiction_persisted_count"] == 1
    assert second["persisted_count"] == 0
    assert second["reused_count"] == 1
    assert second["contradiction_reused_count"] == 1

    triggers = await repository.list_reevaluation_triggers(
        anchor_knowledge_id=str(persisted_anchor["id"]),
        limit=10,
    )
    assert len(triggers) == 1
    assert triggers[0]["trigger_version"] == (
        REEVALUATION_TRIGGER_VERSION
    )
    assert triggers[0]["trigger_type"] == (
        "CONTRADICTORY_NEW_EVIDENCE"
    )
    assert triggers[0]["priority"] == "HIGH"
