from __future__ import annotations

from typing import Any

from app.services.knowledge_bank import (
    ASSOCIATION_ONLY,
    INSUFFICIENT,
    OBSERVED,
    TESTED_NOT_SUPPORTED,
    TESTED_SUPPORTED,
    canonical_fingerprint,
)
from app.services.knowledge_normalization import (
    NORMALIZATION_VERSION,
    KnowledgeNormalizationError,
    normalize_knowledge_item,
)
from app.services.knowledge_retrieval import (
    RETRIEVAL_VERSION,
    retrieve_relevant_knowledge,
)


CONTRADICTION_DETECTOR_VERSION = "knowledge-contradiction-v1"

_ELIGIBLE_EVIDENCE_STATES = frozenset(
    {
        OBSERVED,
        ASSOCIATION_ONLY,
        TESTED_SUPPORTED,
        TESTED_NOT_SUPPORTED,
    }
)
_ELIGIBLE_EVIDENCE_QUALITIES = frozenset(
    {
        "weak",
        "medium",
        "strong",
    }
)
_OPPOSING_EFFECTS = frozenset(
    {
        "positive",
        "negative",
    }
)


class KnowledgeContradictionError(ValueError):
    pass


def _item_id(item: dict[str, Any]) -> str:
    return str(
        item.get("knowledge_item_id")
        or item.get("id")
        or ""
    ).strip()


def _scope_overlap(
    left: dict[str, Any],
    right: dict[str, Any],
) -> tuple[bool, dict[str, Any], str | None]:
    overlap: dict[str, Any] = {}

    for key in ("symbols", "timeframes", "regimes"):
        left_values = {
            str(value)
            for value in (left.get(key) or [])
            if str(value).strip()
        }
        right_values = {
            str(value)
            for value in (right.get(key) or [])
            if str(value).strip()
        }

        if left_values and right_values:
            shared = left_values & right_values
            if not shared:
                return (
                    False,
                    {},
                    f"{key.upper()}_SCOPE_DISJOINT",
                )
            overlap[key] = sorted(shared)
        else:
            overlap[key] = sorted(
                left_values or right_values
            )

    for key in (
        "lineage",
        "strategy_version",
        "strategy_type",
    ):
        left_value = str(left.get(key) or "").strip()
        right_value = str(right.get(key) or "").strip()
        if (
            left_value
            and right_value
            and left_value != right_value
        ):
            return (
                False,
                {},
                f"{key.upper()}_SCOPE_CONFLICT",
            )
        overlap[key] = left_value or right_value or None

    return True, overlap, None


def _evidence_is_usable(
    item: dict[str, Any],
) -> bool:
    evidence = item.get("evidence")
    if not isinstance(evidence, dict):
        return False

    state = str(evidence.get("state") or "").strip()
    quality = str(
        evidence.get("quality") or ""
    ).strip().lower()

    return (
        state in _ELIGIBLE_EVIDENCE_STATES
        and state != INSUFFICIENT
        and quality in _ELIGIBLE_EVIDENCE_QUALITIES
    )


def _decision(
    *,
    left_id: str,
    right_id: str,
    comparable: bool,
    contradiction: bool,
    reason_code: str,
    relation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "detector_version": CONTRADICTION_DETECTOR_VERSION,
        "left_knowledge_item_id": left_id or None,
        "right_knowledge_item_id": right_id or None,
        "comparable": comparable,
        "contradiction": contradiction,
        "reason_code": reason_code,
        "relation": relation,
        "authority": {
            "candidate_creation": False,
            "automatic_test_start": False,
            "paper_mutation": False,
            "promotion": False,
            "live_execution": False,
        },
    }


def evaluate_knowledge_pair(
    *,
    left_item: dict[str, Any],
    right_item: dict[str, Any],
) -> dict[str, Any]:
    left = normalize_knowledge_item(dict(left_item))
    right = normalize_knowledge_item(dict(right_item))

    left_id = _item_id(left)
    right_id = _item_id(right)

    if not left_id or not right_id:
        return _decision(
            left_id=left_id,
            right_id=right_id,
            comparable=False,
            contradiction=False,
            reason_code="KNOWLEDGE_ITEM_ID_MISSING",
        )
    if left_id == right_id:
        return _decision(
            left_id=left_id,
            right_id=right_id,
            comparable=False,
            contradiction=False,
            reason_code="SAME_KNOWLEDGE_ITEM",
        )

    if (
        left.get("concept_fingerprint")
        != right.get("concept_fingerprint")
    ):
        return _decision(
            left_id=left_id,
            right_id=right_id,
            comparable=False,
            contradiction=False,
            reason_code="CONCEPT_MISMATCH",
        )

    left_claim = left.get("claim")
    right_claim = right.get("claim")
    if (
        not isinstance(left_claim, dict)
        or not isinstance(right_claim, dict)
        or not left_claim.get("predicate")
        or left_claim != right_claim
    ):
        return _decision(
            left_id=left_id,
            right_id=right_id,
            comparable=False,
            contradiction=False,
            reason_code="CLAIM_SEMANTICS_MISMATCH",
        )

    scope_compatible, overlap_scope, scope_reason = (
        _scope_overlap(left, right)
    )
    if not scope_compatible:
        return _decision(
            left_id=left_id,
            right_id=right_id,
            comparable=False,
            contradiction=False,
            reason_code=scope_reason or "SCOPE_CONFLICT",
        )

    if not _evidence_is_usable(left) or not _evidence_is_usable(
        right
    ):
        return _decision(
            left_id=left_id,
            right_id=right_id,
            comparable=True,
            contradiction=False,
            reason_code="EVIDENCE_NOT_ELIGIBLE",
        )

    left_effect = str(
        left["evidence"].get("effect_direction") or ""
    ).strip().lower()
    right_effect = str(
        right["evidence"].get("effect_direction") or ""
    ).strip().lower()

    if {
        left_effect,
        right_effect,
    } != _OPPOSING_EFFECTS:
        return _decision(
            left_id=left_id,
            right_id=right_id,
            comparable=True,
            contradiction=False,
            reason_code="EFFECTS_NOT_OPPOSING",
        )

    source_id, target_id = sorted(
        [left_id, right_id]
    )
    by_id = {
        left_id: left,
        right_id: right,
    }
    source = by_id[source_id]
    target = by_id[target_id]

    relation_identity = {
        "relation_type": "CONTRADICTS",
        "source_knowledge_id": source_id,
        "target_knowledge_id": target_id,
    }
    relation = {
        **relation_identity,
        "relation_fingerprint": canonical_fingerprint(
            relation_identity
        ),
        "basis": {
            "detector_version": CONTRADICTION_DETECTOR_VERSION,
            "normalization_version": NORMALIZATION_VERSION,
            "retrieval_version": RETRIEVAL_VERSION,
            "reason": (
                "opposing_effect_direction_for_same_normalized_claim"
            ),
            "concept_key": source.get("concept_key"),
            "concept_fingerprint": source.get(
                "concept_fingerprint"
            ),
            "claim": source.get("claim"),
            "overlap_scope": overlap_scope,
            "source_effect_direction": source[
                "evidence"
            ].get("effect_direction"),
            "target_effect_direction": target[
                "evidence"
            ].get("effect_direction"),
            "source_evidence_state": source[
                "evidence"
            ].get("state"),
            "target_evidence_state": target[
                "evidence"
            ].get("state"),
            "source_evidence_quality": source[
                "evidence"
            ].get("quality"),
            "target_evidence_quality": target[
                "evidence"
            ].get("quality"),
            "source_normalization_fingerprint": source.get(
                "normalization_fingerprint"
            ),
            "target_normalization_fingerprint": target.get(
                "normalization_fingerprint"
            ),
        },
    }

    return _decision(
        left_id=left_id,
        right_id=right_id,
        comparable=True,
        contradiction=True,
        reason_code="OPPOSING_EFFECT_DIRECTION",
        relation=relation,
    )


async def detect_contradictions_for_item(
    *,
    repository: Any,
    anchor_item: dict[str, Any],
    candidate_limit: int = 500,
    persist: bool = False,
) -> dict[str, Any]:
    if candidate_limit < 1:
        raise KnowledgeContradictionError(
            "candidate_limit must be at least 1"
        )

    try:
        normalized_anchor = normalize_knowledge_item(
            dict(anchor_item)
        )
    except (
        KnowledgeNormalizationError,
        TypeError,
        ValueError,
    ) as exc:
        raise KnowledgeContradictionError(
            f"anchor knowledge item cannot be normalized: {exc}"
        ) from exc

    anchor_id = _item_id(normalized_anchor)
    if not anchor_id:
        raise KnowledgeContradictionError(
            "anchor knowledge item must be persisted"
        )

    retrieval = await retrieve_relevant_knowledge(
        repository=repository,
        anchor_item=anchor_item,
        limit=candidate_limit,
        candidate_limit=candidate_limit,
    )

    if not retrieval.get(
        "eligible_for_downstream_reasoning"
    ):
        return {
            "detector_version": CONTRADICTION_DETECTOR_VERSION,
            "anchor_knowledge_item_id": anchor_id,
            "status": "BLOCKED_RETRIEVAL_INCOMPLETE",
            "retrieval": retrieval,
            "considered_direct_evidence_count": 0,
            "detected_count": 0,
            "relations": [],
            "evaluations": [],
            "persistence": {
                "requested": persist,
                "inserted_count": 0,
                "existing_count": 0,
            },
            "authority": {
                "candidate_creation": False,
                "automatic_test_start": False,
                "paper_mutation": False,
                "promotion": False,
                "live_execution": False,
            },
        }

    evaluations: list[dict[str, Any]] = []
    relations_by_fingerprint: dict[
        str,
        dict[str, Any],
    ] = {}
    direct_count = 0

    for retrieved in retrieval.get("items") or []:
        if retrieved.get("retrieval_role") != "direct_evidence":
            continue
        candidate = retrieved.get("knowledge_item")
        if not isinstance(candidate, dict):
            continue

        direct_count += 1
        evaluation = evaluate_knowledge_pair(
            left_item=anchor_item,
            right_item=candidate,
        )
        evaluations.append(evaluation)

        relation = evaluation.get("relation")
        if (
            evaluation.get("contradiction") is True
            and isinstance(relation, dict)
        ):
            fingerprint = str(
                relation.get("relation_fingerprint") or ""
            )
            if fingerprint:
                relations_by_fingerprint[
                    fingerprint
                ] = relation

    relations = [
        relations_by_fingerprint[key]
        for key in sorted(relations_by_fingerprint)
    ]

    persistence = {
        "requested": persist,
        "inserted_count": 0,
        "existing_count": 0,
    }
    if persist and relations:
        persisted = await repository.append_relations(
            relations=relations
        )
        persistence.update(persisted)

    return {
        "detector_version": CONTRADICTION_DETECTOR_VERSION,
        "anchor_knowledge_item_id": anchor_id,
        "status": "COMPLETE",
        "retrieval": {
            "retrieval_version": retrieval.get(
                "retrieval_version"
            ),
            "candidate_count": retrieval.get(
                "candidate_count"
            ),
            "matched_count": retrieval.get("matched_count"),
            "retrieval_complete": retrieval.get(
                "retrieval_complete"
            ),
        },
        "considered_direct_evidence_count": direct_count,
        "detected_count": len(relations),
        "relations": relations,
        "evaluations": evaluations,
        "persistence": persistence,
        "authority": {
            "candidate_creation": False,
            "automatic_test_start": False,
            "paper_mutation": False,
            "promotion": False,
            "live_execution": False,
        },
    }
