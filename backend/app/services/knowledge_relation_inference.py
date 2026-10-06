from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.knowledge_bank import (
    INSUFFICIENT,
    canonical_fingerprint,
)
from app.services.knowledge_normalization import (
    KnowledgeNormalizationError,
    normalize_knowledge_item,
)
from app.services.knowledge_retrieval import (
    retrieve_relevant_knowledge,
)


RELATION_INFERENCE_VERSION = "knowledge-relation-inference-v1"
_ACTIONABLE_DIRECTIONS = {"positive", "negative"}
_RELATION_TYPES = {"SUPPORTS", "REPLICATES", "REFINES"}


class KnowledgeRelationInferenceError(ValueError):
    pass


def _authority() -> dict[str, bool]:
    return {
        "candidate_creation": False,
        "automatic_test_start": False,
        "paper": False,
        "risk_guard": False,
        "promotion": False,
        "live": False,
    }


def _normalized(item: dict[str, Any]) -> dict[str, Any]:
    try:
        normalized = normalize_knowledge_item(dict(item))
    except (
        KnowledgeNormalizationError,
        TypeError,
        ValueError,
    ) as exc:
        raise KnowledgeRelationInferenceError(
            f"knowledge normalization failed: {exc}"
        ) from exc

    item_id = str(
        normalized.get("knowledge_item_id") or ""
    ).strip()
    if not item_id:
        raise KnowledgeRelationInferenceError(
            "persisted knowledge item id is required"
        )
    return normalized


def _created_at(item: dict[str, Any]) -> datetime:
    value = item.get("created_at")
    if not isinstance(value, datetime):
        raise KnowledgeRelationInferenceError(
            "persisted knowledge created_at is required"
        )
    return value


def _source_identity(
    normalized: dict[str, Any],
) -> tuple[str, str, str]:
    provenance = dict(normalized.get("provenance") or {})
    return (
        str(provenance.get("source_kind") or ""),
        str(provenance.get("source_id") or ""),
        str(provenance.get("source_fingerprint") or ""),
    )


def _independent_sources(
    first: dict[str, Any],
    second: dict[str, Any],
) -> bool:
    first_kind, first_id, first_fp = _source_identity(first)
    second_kind, second_id, second_fp = _source_identity(second)

    if first_fp and first_fp == second_fp:
        return False
    if (
        first_kind
        and first_id
        and first_kind == second_kind
        and first_id == second_id
    ):
        return False
    return True


def _scope_compatible(
    first: dict[str, Any],
    second: dict[str, Any],
) -> bool:
    for key in ("symbols", "timeframes", "regimes"):
        left = set(first.get(key) or [])
        right = set(second.get(key) or [])
        if left and right and not (left & right):
            return False

    for key in ("lineage", "strategy_version"):
        left = first.get(key)
        right = second.get(key)
        if left and right and left != right:
            return False

    return True


def _strict_refinement(
    source: dict[str, Any],
    target: dict[str, Any],
) -> bool:
    for key in (
        "semantic_family",
        "concept_key",
        "feature",
        "rule_family",
        "dimension",
    ):
        if source.get(key) != target.get(key):
            return False

    more_specific = False
    for key in ("operator", "threshold", "range", "rule_value"):
        source_value = source.get(key)
        target_value = target.get(key)
        if target_value is not None:
            if source_value != target_value:
                return False
        elif source_value is not None:
            more_specific = True

    for key in ("symbols", "timeframes", "regimes"):
        source_values = set(source.get(key) or [])
        target_values = set(target.get(key) or [])
        if target_values:
            if not source_values or not source_values.issubset(
                target_values
            ):
                return False
            if source_values != target_values:
                more_specific = True
        elif source_values:
            more_specific = True

    for key in ("lineage", "strategy_version"):
        source_value = source.get(key)
        target_value = target.get(key)
        if target_value is not None:
            if source_value != target_value:
                return False
        elif source_value is not None:
            more_specific = True

    return more_specific


def _relation_fingerprint(
    *,
    relation_type: str,
    source_id: str,
    target_id: str,
    concept_key: str,
) -> str:
    return canonical_fingerprint(
        {
            "inference_version": RELATION_INFERENCE_VERSION,
            "relation_type": relation_type,
            "source_knowledge_id": source_id,
            "target_knowledge_id": target_id,
            "concept_key": concept_key,
        }
    )


def evaluate_knowledge_relation(
    *,
    anchor_item: dict[str, Any],
    prior_item: dict[str, Any],
) -> dict[str, Any]:
    anchor = _normalized(anchor_item)
    prior = _normalized(prior_item)

    anchor_id = str(anchor["knowledge_item_id"])
    prior_id = str(prior["knowledge_item_id"])
    if anchor_id == prior_id:
        raise KnowledgeRelationInferenceError(
            "cannot relate a knowledge item to itself"
        )

    result: dict[str, Any] = {
        "inference_version": RELATION_INFERENCE_VERSION,
        "related": False,
        "relation_type": None,
        "reason_code": "NO_RELATION",
        "source_knowledge_id": anchor_id,
        "target_knowledge_id": prior_id,
        "relation_fingerprint": None,
        "concept_key": anchor.get("concept_key"),
        "authority": _authority(),
    }

    if _created_at(anchor_item) <= _created_at(prior_item):
        result["reason_code"] = "ANCHOR_NOT_NEWER_THAN_PRIOR"
        return result

    if not _independent_sources(anchor, prior):
        result["reason_code"] = "SAME_SOURCE_EVIDENCE"
        return result

    if anchor["concept_key"] != prior["concept_key"]:
        result["reason_code"] = "DIFFERENT_CONCEPT"
        return result

    anchor_evidence = dict(anchor.get("evidence") or {})
    prior_evidence = dict(prior.get("evidence") or {})
    anchor_state = str(anchor_evidence.get("state") or "")
    prior_state = str(prior_evidence.get("state") or "")
    anchor_direction = str(
        anchor_evidence.get("effect_direction") or ""
    ).lower()
    prior_direction = str(
        prior_evidence.get("effect_direction") or ""
    ).lower()

    if anchor_state == INSUFFICIENT or prior_state == INSUFFICIENT:
        result["reason_code"] = "INSUFFICIENT_EVIDENCE"
        return result
    if (
        anchor_direction not in _ACTIONABLE_DIRECTIONS
        or prior_direction not in _ACTIONABLE_DIRECTIONS
    ):
        result["reason_code"] = "NON_ACTIONABLE_EFFECT_DIRECTION"
        return result
    if anchor_direction != prior_direction:
        result["reason_code"] = "OPPOSING_EFFECT_DIRECTION"
        return result

    relation_type: str | None = None
    reason_code = "NO_RELATION"

    if _strict_refinement(anchor, prior):
        relation_type = "REFINES"
        reason_code = "NEWER_EVIDENCE_IS_STRICT_REFINEMENT"
    elif (
        anchor["concept_fingerprint"]
        != prior["concept_fingerprint"]
    ):
        reason_code = "DIFFERENT_CONCEPT_SEMANTICS"
    elif (
        anchor["semantic_fingerprint"]
        == prior["semantic_fingerprint"]
        and str(anchor_evidence.get("type") or "")
        == str(prior_evidence.get("type") or "")
    ):
        relation_type = "REPLICATES"
        reason_code = "INDEPENDENT_EXACT_REPLICATION"
    elif _scope_compatible(anchor, prior):
        relation_type = "SUPPORTS"
        reason_code = "COMPATIBLE_INDEPENDENT_SUPPORT"
    else:
        reason_code = "INCOMPATIBLE_SCOPE_OR_STRATEGY_CONTEXT"

    if relation_type is None:
        result["reason_code"] = reason_code
        return result
    if relation_type not in _RELATION_TYPES:
        raise KnowledgeRelationInferenceError(
            f"unsupported inferred relation type: {relation_type}"
        )

    fingerprint = _relation_fingerprint(
        relation_type=relation_type,
        source_id=anchor_id,
        target_id=prior_id,
        concept_key=str(anchor["concept_key"]),
    )
    result.update(
        {
            "related": True,
            "relation_type": relation_type,
            "reason_code": reason_code,
            "relation_fingerprint": fingerprint,
            "concept_fingerprint": anchor.get(
                "concept_fingerprint"
            ),
            "semantic_fingerprint": anchor.get(
                "semantic_fingerprint"
            ),
            "effect_direction": anchor_direction,
            "evidence_types": {
                anchor_id: anchor_evidence.get("type"),
                prior_id: prior_evidence.get("type"),
            },
            "evidence_states": {
                anchor_id: anchor_state,
                prior_id: prior_state,
            },
        }
    )
    return result


async def infer_relations_for_item(
    *,
    repository: Any,
    anchor_item: dict[str, Any],
    candidate_limit: int = 500,
    persist: bool = True,
    retrieval: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if candidate_limit < 1:
        raise KnowledgeRelationInferenceError(
            "candidate_limit must be at least 1"
        )

    if retrieval is None:
        retrieval = await retrieve_relevant_knowledge(
            repository=repository,
            anchor_item=anchor_item,
            limit=candidate_limit,
            candidate_limit=candidate_limit,
        )

    if retrieval.get("retrieval_complete") is not True:
        return {
            "inference_version": RELATION_INFERENCE_VERSION,
            "scan_complete": False,
            "reason_code": "RETRIEVAL_INCOMPLETE",
            "anchor_knowledge_item_id": str(
                anchor_item.get("id") or ""
            )
            or None,
            "evaluated_pair_count": 0,
            "relation_count": 0,
            "persisted_count": 0,
            "reused_count": 0,
            "relation_type_counts": {},
            "evaluations": [],
            "retrieval": retrieval,
            "authority": _authority(),
        }

    evaluations: list[dict[str, Any]] = []
    persisted_count = 0
    reused_count = 0
    relation_type_counts: dict[str, int] = {}

    for row in retrieval.get("items") or []:
        if row.get("retrieval_role") != "direct_evidence":
            continue
        prior = row.get("knowledge_item")
        if not isinstance(prior, dict):
            raise KnowledgeRelationInferenceError(
                "retrieval returned invalid knowledge item"
            )

        evaluation = evaluate_knowledge_relation(
            anchor_item=anchor_item,
            prior_item=prior,
        )
        if evaluation["related"]:
            relation_type = str(evaluation["relation_type"])
            relation_type_counts[relation_type] = (
                relation_type_counts.get(relation_type, 0) + 1
            )
            if persist:
                basis = {
                    "inference_version": RELATION_INFERENCE_VERSION,
                    "reason_code": evaluation["reason_code"],
                    "concept_key": evaluation["concept_key"],
                    "concept_fingerprint": evaluation.get(
                        "concept_fingerprint"
                    ),
                    "semantic_fingerprint": evaluation.get(
                        "semantic_fingerprint"
                    ),
                    "effect_direction": evaluation.get(
                        "effect_direction"
                    ),
                    "evidence_types": evaluation.get(
                        "evidence_types"
                    ),
                    "evidence_states": evaluation.get(
                        "evidence_states"
                    ),
                    "authority": _authority(),
                }
                persistence = await repository.persist_relation(
                    source_knowledge_id=evaluation[
                        "source_knowledge_id"
                    ],
                    target_knowledge_id=evaluation[
                        "target_knowledge_id"
                    ],
                    relation_type=relation_type,
                    relation_fingerprint=evaluation[
                        "relation_fingerprint"
                    ],
                    basis=basis,
                )
                evaluation["persistence"] = persistence
                if persistence["reused"]:
                    reused_count += 1
                else:
                    persisted_count += 1

        evaluations.append(evaluation)

    relation_count = sum(relation_type_counts.values())
    return {
        "inference_version": RELATION_INFERENCE_VERSION,
        "scan_complete": True,
        "reason_code": "SCAN_COMPLETE",
        "anchor_knowledge_item_id": str(
            anchor_item.get("id") or ""
        )
        or None,
        "evaluated_pair_count": len(evaluations),
        "relation_count": relation_count,
        "persisted_count": persisted_count,
        "reused_count": reused_count,
        "relation_type_counts": dict(
            sorted(relation_type_counts.items())
        ),
        "evaluations": evaluations,
        "retrieval": retrieval,
        "authority": _authority(),
    }


__all__ = [
    "RELATION_INFERENCE_VERSION",
    "KnowledgeRelationInferenceError",
    "evaluate_knowledge_relation",
    "infer_relations_for_item",
]
