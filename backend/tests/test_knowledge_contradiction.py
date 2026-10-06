from __future__ import annotations

import asyncio
from copy import deepcopy

from app.services.hypothesis_combination_policy import (
    evaluate_knowledge_combination,
)
from app.services.knowledge_bank import canonical_fingerprint
from app.services.knowledge_contradiction import (
    CONTRADICTION_DETECTOR_VERSION,
    detect_contradictions_for_item,
    evaluate_knowledge_pair,
)


def _item(
    item_id: str,
    *,
    effect_direction: str = "positive",
    symbols: list[str] | None = None,
    timeframes: list[str] | None = None,
    regimes: list[str] | None = None,
    lineage: str | None = "momentum-day",
    strategy_version: str | None = "v1",
    evidence_state: str = "ASSOCIATION_ONLY",
    evidence_quality: str = "medium",
    scope_kind: str | None = None,
) -> dict:
    symbols = symbols if symbols is not None else ["BTC/USD"]
    timeframes = (
        timeframes if timeframes is not None else ["15m"]
    )
    regimes = regimes if regimes is not None else []
    subject = {
        "kind": "feature",
        "feature_key": "resistance_room_15m_pct",
        "dimension": "entry",
    }
    claim = {
        "predicate": "outcome_association",
        "direction": (
            "higher_in_wins"
            if effect_direction == "positive"
            else "higher_in_losses"
        ),
    }
    if scope_kind is not None:
        claim["scope_kind"] = scope_kind

    scope = {
        "symbols": symbols,
        "timeframes": timeframes,
        "regimes": regimes,
        "lineage": lineage,
        "strategy_version": strategy_version,
    }

    return {
        "id": item_id,
        "knowledge_type": "FEATURE_OUTCOME_ASSOCIATION",
        "subject_key": "feature:resistance_room_15m_pct",
        "subject": subject,
        "claim": claim,
        "scope": scope,
        "symbol_scope": symbols,
        "timeframe_scope": timeframes,
        "regime_scope": regimes,
        "lineage": lineage,
        "strategy_version": strategy_version,
        "strategy_version_id": None,
        "evidence_state": evidence_state,
        "evidence_type": "association",
        "effect_direction": effect_direction,
        "evidence_quality": evidence_quality,
        "sample_size": 40,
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


class FakeRepository:
    def __init__(self, candidates: list[dict]) -> None:
        self.candidates = candidates
        self.persisted: list[dict] = []

    async def find_retrieval_candidates(
        self,
        **kwargs,
    ) -> list[dict]:
        limit = int(kwargs["limit"])
        return [
            deepcopy(row)
            for row in self.candidates[:limit]
        ]

    async def append_relations(
        self,
        *,
        relations: list[dict],
    ) -> dict[str, int]:
        existing = {
            row["relation_fingerprint"]
            for row in self.persisted
        }
        inserted_count = 0
        existing_count = 0

        for relation in relations:
            fingerprint = relation[
                "relation_fingerprint"
            ]
            if fingerprint in existing:
                existing_count += 1
                continue
            self.persisted.append(deepcopy(relation))
            existing.add(fingerprint)
            inserted_count += 1

        return {
            "inserted_count": inserted_count,
            "existing_count": existing_count,
        }


def test_opposing_effects_create_canonical_contradiction() -> None:
    first = _item("11111111-1111-1111-1111-111111111111")
    second = _item(
        "22222222-2222-2222-2222-222222222222",
        effect_direction="negative",
    )

    result = evaluate_knowledge_pair(
        left_item=first,
        right_item=second,
    )
    reverse = evaluate_knowledge_pair(
        left_item=second,
        right_item=first,
    )

    assert result["detector_version"] == (
        CONTRADICTION_DETECTOR_VERSION
    )
    assert result["contradiction"] is True
    assert result["reason_code"] == "OPPOSING_EFFECT_DIRECTION"
    assert result["relation"]["relation_type"] == "CONTRADICTS"
    assert (
        result["relation"]["relation_fingerprint"]
        == reverse["relation"]["relation_fingerprint"]
    )
    assert not any(result["authority"].values())


def test_same_effect_direction_is_not_a_contradiction() -> None:
    result = evaluate_knowledge_pair(
        left_item=_item(
            "11111111-1111-1111-1111-111111111111"
        ),
        right_item=_item(
            "22222222-2222-2222-2222-222222222222"
        ),
    )

    assert result["comparable"] is True
    assert result["contradiction"] is False
    assert result["reason_code"] == "EFFECTS_NOT_OPPOSING"


def test_disjoint_symbol_scope_is_not_a_contradiction() -> None:
    result = evaluate_knowledge_pair(
        left_item=_item(
            "11111111-1111-1111-1111-111111111111",
            symbols=["BTC/USD"],
        ),
        right_item=_item(
            "22222222-2222-2222-2222-222222222222",
            symbols=["ETH/USD"],
            effect_direction="negative",
        ),
    )

    assert result["comparable"] is False
    assert result["contradiction"] is False
    assert result["reason_code"] == "SYMBOLS_SCOPE_DISJOINT"


def test_strategy_version_conflict_is_not_a_contradiction() -> None:
    result = evaluate_knowledge_pair(
        left_item=_item(
            "11111111-1111-1111-1111-111111111111",
            strategy_version="v1",
        ),
        right_item=_item(
            "22222222-2222-2222-2222-222222222222",
            strategy_version="v2",
            effect_direction="negative",
        ),
    )

    assert result["comparable"] is False
    assert result["reason_code"] == (
        "STRATEGY_VERSION_SCOPE_CONFLICT"
    )


def test_claim_scope_kind_must_match() -> None:
    result = evaluate_knowledge_pair(
        left_item=_item(
            "11111111-1111-1111-1111-111111111111",
            scope_kind="aggregate",
        ),
        right_item=_item(
            "22222222-2222-2222-2222-222222222222",
            effect_direction="negative",
            scope_kind="symbol",
        ),
    )

    assert result["comparable"] is False
    assert result["reason_code"] == "CLAIM_SEMANTICS_MISMATCH"


def test_insufficient_evidence_does_not_persist_contradiction() -> None:
    result = evaluate_knowledge_pair(
        left_item=_item(
            "11111111-1111-1111-1111-111111111111",
            evidence_state="INSUFFICIENT",
            evidence_quality="insufficient",
        ),
        right_item=_item(
            "22222222-2222-2222-2222-222222222222",
            effect_direction="negative",
        ),
    )

    assert result["comparable"] is True
    assert result["contradiction"] is False
    assert result["reason_code"] == "EVIDENCE_NOT_ELIGIBLE"


def test_detect_and_persist_reuses_c2_retrieval() -> None:
    anchor = _item(
        "11111111-1111-1111-1111-111111111111"
    )
    contradictory = _item(
        "22222222-2222-2222-2222-222222222222",
        effect_direction="negative",
    )
    repository = FakeRepository([contradictory])

    result = asyncio.run(
        detect_contradictions_for_item(
            repository=repository,
            anchor_item=anchor,
            candidate_limit=10,
            persist=True,
        )
    )

    assert result["status"] == "COMPLETE"
    assert result["detected_count"] == 1
    assert result["persistence"]["inserted_count"] == 1
    assert len(repository.persisted) == 1
    assert repository.persisted[0]["relation_type"] == (
        "CONTRADICTS"
    )


def test_incomplete_c2_scan_fails_closed_before_persistence() -> None:
    anchor = _item(
        "11111111-1111-1111-1111-111111111111"
    )
    contradictory = _item(
        "22222222-2222-2222-2222-222222222222",
        effect_direction="negative",
    )
    repository = FakeRepository([contradictory])

    result = asyncio.run(
        detect_contradictions_for_item(
            repository=repository,
            anchor_item=anchor,
            candidate_limit=1,
            persist=True,
        )
    )

    assert result["status"] == "BLOCKED_RETRIEVAL_INCOMPLETE"
    assert result["detected_count"] == 0
    assert repository.persisted == []


def test_c3_relation_is_already_consumable_by_d1() -> None:
    first = _item(
        "11111111-1111-1111-1111-111111111111"
    )
    second = _item(
        "22222222-2222-2222-2222-222222222222",
        effect_direction="negative",
    )
    detected = evaluate_knowledge_pair(
        left_item=first,
        right_item=second,
    )
    relation = detected["relation"]

    result = evaluate_knowledge_combination(
        items=[first, second],
        relations=[relation],
    )

    block_codes = {
        row["code"]
        for row in result["blocks"]
    }
    assert "EXPLICIT_CONTRADICTION" in block_codes
