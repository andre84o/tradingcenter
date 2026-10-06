from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from app.services.knowledge_bank import canonical_fingerprint
from app.services.knowledge_relation_inference import (
    RELATION_INFERENCE_VERSION,
    evaluate_knowledge_relation,
    infer_relations_for_item,
)


BASE_TIME = datetime(2026, 10, 6, 8, 0, tzinfo=timezone.utc)


def _item(
    *,
    item_id: str,
    created_at: datetime,
    source_id: str,
    symbols: list[str] | None = None,
    effect_direction: str = "positive",
    evidence_state: str = "OBSERVED",
) -> dict:
    symbols = symbols or ["BTC/USD"]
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
        "symbols": symbols,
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
        "symbol_scope": symbols,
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
        "source_id": source_id,
        "source_fingerprint": canonical_fingerprint(
            {"source": source_id}
        ),
        "claim_fingerprint": canonical_fingerprint(
            {
                "subject": subject,
                "claim": claim,
                "scope": scope,
                "source": source_id,
            }
        ),
        "projector_name": "pytest",
        "projector_version": "v1",
        "provenance": {},
    }


def test_exact_independent_evidence_replicates() -> None:
    prior = _item(
        item_id="11111111-1111-4111-8111-111111111111",
        created_at=BASE_TIME,
        source_id="prior",
    )
    anchor = _item(
        item_id="22222222-2222-4222-8222-222222222222",
        created_at=BASE_TIME + timedelta(hours=1),
        source_id="anchor",
    )

    result = evaluate_knowledge_relation(
        anchor_item=anchor,
        prior_item=prior,
    )

    assert result["inference_version"] == RELATION_INFERENCE_VERSION
    assert result["related"] is True
    assert result["relation_type"] == "REPLICATES"
    assert result["reason_code"] == "INDEPENDENT_EXACT_REPLICATION"
    assert len(result["relation_fingerprint"]) == 64
    assert not any(result["authority"].values())


def test_compatible_broader_scope_supports() -> None:
    prior = _item(
        item_id="11111111-1111-4111-8111-111111111111",
        created_at=BASE_TIME,
        source_id="prior",
        symbols=["BTC/USD"],
    )
    anchor = _item(
        item_id="22222222-2222-4222-8222-222222222222",
        created_at=BASE_TIME + timedelta(hours=1),
        source_id="anchor",
        symbols=["BTC/USD", "ETH/USD"],
    )

    result = evaluate_knowledge_relation(
        anchor_item=anchor,
        prior_item=prior,
    )

    assert result["related"] is True
    assert result["relation_type"] == "SUPPORTS"


def test_narrower_scope_refines() -> None:
    prior = _item(
        item_id="11111111-1111-4111-8111-111111111111",
        created_at=BASE_TIME,
        source_id="prior",
        symbols=["BTC/USD", "ETH/USD"],
    )
    anchor = _item(
        item_id="22222222-2222-4222-8222-222222222222",
        created_at=BASE_TIME + timedelta(hours=1),
        source_id="anchor",
        symbols=["BTC/USD"],
    )

    result = evaluate_knowledge_relation(
        anchor_item=anchor,
        prior_item=prior,
    )

    assert result["related"] is True
    assert result["relation_type"] == "REFINES"


def test_opposite_direction_is_left_for_contradiction_logic() -> None:
    prior = _item(
        item_id="11111111-1111-4111-8111-111111111111",
        created_at=BASE_TIME,
        source_id="prior",
        effect_direction="negative",
    )
    anchor = _item(
        item_id="22222222-2222-4222-8222-222222222222",
        created_at=BASE_TIME + timedelta(hours=1),
        source_id="anchor",
        effect_direction="positive",
    )

    result = evaluate_knowledge_relation(
        anchor_item=anchor,
        prior_item=prior,
    )

    assert result["related"] is False
    assert result["reason_code"] == "OPPOSING_EFFECT_DIRECTION"


class _Repository:
    def __init__(self, candidates: list[dict]) -> None:
        self.candidates = candidates
        self.fingerprints: set[str] = set()

    async def find_retrieval_candidates(self, **_: object):
        return list(self.candidates)

    async def persist_relation(
        self,
        *,
        relation_type: str,
        relation_fingerprint: str,
        **_: object,
    ) -> dict:
        reused = relation_fingerprint in self.fingerprints
        self.fingerprints.add(relation_fingerprint)
        return {
            "relation_id": 1,
            "relation_type": relation_type,
            "relation_fingerprint": relation_fingerprint,
            "reused": reused,
        }


def test_scan_uses_c2_and_persists_idempotently() -> None:
    prior = _item(
        item_id="11111111-1111-4111-8111-111111111111",
        created_at=BASE_TIME,
        source_id="prior",
    )
    anchor = _item(
        item_id="22222222-2222-4222-8222-222222222222",
        created_at=BASE_TIME + timedelta(hours=1),
        source_id="anchor",
    )
    repository = _Repository([prior])

    first = asyncio.run(
        infer_relations_for_item(
            repository=repository,
            anchor_item=anchor,
            candidate_limit=10,
            persist=True,
        )
    )
    second = asyncio.run(
        infer_relations_for_item(
            repository=repository,
            anchor_item=anchor,
            candidate_limit=10,
            persist=True,
        )
    )

    assert first["scan_complete"] is True
    assert first["relation_count"] == 1
    assert first["persisted_count"] == 1
    assert first["reused_count"] == 0
    assert first["relation_type_counts"] == {"REPLICATES": 1}
    assert second["persisted_count"] == 0
    assert second["reused_count"] == 1
