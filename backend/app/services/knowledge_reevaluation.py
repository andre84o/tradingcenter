from __future__ import annotations

from datetime import datetime
from typing import Any, Callable

from app.services.knowledge_bank import (
    ASSOCIATION_ONLY,
    INSUFFICIENT,
    OBSERVED,
    TESTED_NOT_SUPPORTED,
    TESTED_SUPPORTED,
    canonical_fingerprint,
)
from app.services.knowledge_contradiction_detection import (
    CONTRADICTION_DETECTOR_VERSION,
    evaluate_knowledge_contradiction,
)
from app.services.knowledge_normalization import (
    KnowledgeNormalizationError,
    normalize_knowledge_item,
)
from app.services.knowledge_retrieval import (
    retrieve_relevant_knowledge,
)


REEVALUATION_TRIGGER_VERSION = "knowledge-reevaluation-trigger-v1"

_TRIGGER_TYPES = {
    "CONTRADICTORY_NEW_EVIDENCE",
    "REVIVAL_AFTER_INSUFFICIENT",
    "REVIVAL_AFTER_WEAK_ASSOCIATION",
    "CONTEXTUAL_REVIVAL_AFTER_NEGATIVE_EVIDENCE",
}
_ACTIONABLE_DIRECTIONS = {"positive", "negative"}
_ACTIONABLE_QUALITIES = {"weak", "medium", "strong"}
_MATURE_STATES = {
    OBSERVED,
    TESTED_SUPPORTED,
    TESTED_NOT_SUPPORTED,
}
_POSITIVE_MATURE_STATES = {
    OBSERVED,
    TESTED_SUPPORTED,
}


class KnowledgeReevaluationError(ValueError):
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


def _normalized(
    item: dict[str, Any],
) -> dict[str, Any]:
    try:
        normalized = normalize_knowledge_item(dict(item))
    except (
        KnowledgeNormalizationError,
        TypeError,
        ValueError,
    ) as exc:
        raise KnowledgeReevaluationError(
            f"knowledge normalization failed: {exc}"
        ) from exc

    item_id = str(
        normalized.get("knowledge_item_id") or ""
    ).strip()
    if not item_id:
        raise KnowledgeReevaluationError(
            "persisted knowledge item id is required"
        )
    return normalized


def _created_at(item: dict[str, Any]) -> datetime:
    value = item.get("created_at")
    if not isinstance(value, datetime):
        raise KnowledgeReevaluationError(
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


def _evidence(
    normalized: dict[str, Any],
) -> dict[str, Any]:
    return dict(normalized.get("evidence") or {})


def _anchor_is_actionable(
    normalized: dict[str, Any],
) -> bool:
    evidence = _evidence(normalized)
    return (
        str(evidence.get("state") or "") != INSUFFICIENT
        and str(
            evidence.get("effect_direction") or ""
        ).lower()
        in _ACTIONABLE_DIRECTIONS
        and str(evidence.get("quality") or "").lower()
        in _ACTIONABLE_QUALITIES
    )


def _same_explicit_lineage(
    first: dict[str, Any],
    second: dict[str, Any],
) -> bool:
    first_lineage = str(first.get("lineage") or "").strip()
    second_lineage = str(second.get("lineage") or "").strip()
    return bool(
        first_lineage
        and second_lineage
        and first_lineage == second_lineage
    )


def _trigger_fingerprint(
    *,
    trigger_type: str,
    anchor_id: str,
    prior_id: str,
    concept_fingerprint: str,
) -> str:
    return canonical_fingerprint(
        {
            "trigger_version": REEVALUATION_TRIGGER_VERSION,
            "trigger_type": trigger_type,
            "anchor_knowledge_id": anchor_id,
            "prior_knowledge_id": prior_id,
            "concept_fingerprint": concept_fingerprint,
        }
    )


def _hypothesis_seed(
    *,
    trigger_type: str,
    anchor: dict[str, Any],
    prior: dict[str, Any],
) -> dict[str, Any]:
    return {
        "seed_type": "knowledge_reevaluation",
        "trigger_version": REEVALUATION_TRIGGER_VERSION,
        "trigger_type": trigger_type,
        "concept_key": anchor["concept_key"],
        "concept_fingerprint": anchor["concept_fingerprint"],
        "anchor_knowledge_item_id": anchor[
            "knowledge_item_id"
        ],
        "historical_context_knowledge_item_id": prior[
            "knowledge_item_id"
        ],
        "requires_fresh_combination_policy_evaluation": True,
        "next_stage": "hypothesis_synthesis",
        "automatic_candidate_creation": False,
    }


def evaluate_reevaluation_pair(
    *,
    anchor_item: dict[str, Any],
    prior_item: dict[str, Any],
) -> dict[str, Any]:
    anchor = _normalized(anchor_item)
    prior = _normalized(prior_item)

    anchor_id = str(anchor["knowledge_item_id"])
    prior_id = str(prior["knowledge_item_id"])
    if anchor_id == prior_id:
        raise KnowledgeReevaluationError(
            "cannot re-evaluate an item against itself"
        )

    result: dict[str, Any] = {
        "trigger_version": REEVALUATION_TRIGGER_VERSION,
        "triggered": False,
        "decision": "NO_TRIGGER",
        "reason_code": "NO_REEVALUATION_TRIGGER",
        "trigger_type": None,
        "priority": None,
        "trigger_fingerprint": None,
        "concept_key": anchor.get("concept_key"),
        "concept_fingerprint": anchor.get(
            "concept_fingerprint"
        ),
        "anchor_knowledge_item_id": anchor_id,
        "prior_knowledge_item_id": prior_id,
        "hypothesis_seed": None,
        "contradiction": None,
        "authority": _authority(),
    }

    if anchor["concept_key"] != prior["concept_key"]:
        result["reason_code"] = "DIFFERENT_CONCEPT"
        return result
    if (
        anchor["concept_fingerprint"]
        != prior["concept_fingerprint"]
    ):
        result["reason_code"] = "DIFFERENT_CONCEPT_SEMANTICS"
        return result

    anchor_created = _created_at(anchor_item)
    prior_created = _created_at(prior_item)
    if anchor_created <= prior_created:
        result["reason_code"] = "ANCHOR_NOT_NEWER_THAN_PRIOR"
        return result

    if _source_identity(anchor) == _source_identity(prior):
        result["reason_code"] = "SAME_SOURCE_EVIDENCE"
        return result

    if not _anchor_is_actionable(anchor):
        result["reason_code"] = "NEW_EVIDENCE_NOT_ACTIONABLE"
        return result

    contradiction = evaluate_knowledge_contradiction(
        first_item=anchor_item,
        second_item=prior_item,
    )
    result["contradiction"] = {
        "decision": contradiction["decision"],
        "reason_code": contradiction["reason_code"],
        "relation_fingerprint": contradiction[
            "relation_fingerprint"
        ],
        "evaluation_fingerprint": contradiction[
            "evaluation_fingerprint"
        ],
    }

    trigger_type: str | None = None
    priority: str | None = None
    reason_code = "NO_REEVALUATION_TRIGGER"

    if contradiction["contradiction"]:
        trigger_type = "CONTRADICTORY_NEW_EVIDENCE"
        priority = "HIGH"
        reason_code = "EXACT_SEMANTIC_CONTRADICTION"
    else:
        anchor_evidence = _evidence(anchor)
        prior_evidence = _evidence(prior)
        anchor_state = str(anchor_evidence.get("state") or "")
        prior_state = str(prior_evidence.get("state") or "")
        anchor_direction = str(
            anchor_evidence.get("effect_direction") or ""
        ).lower()
        prior_direction = str(
            prior_evidence.get("effect_direction") or ""
        ).lower()

        if (
            anchor_direction == "positive"
            and anchor_state in _POSITIVE_MATURE_STATES
            and (
                prior_direction == "negative"
                or prior_state == TESTED_NOT_SUPPORTED
            )
            and _same_explicit_lineage(anchor, prior)
            and anchor["semantic_fingerprint"]
            != prior["semantic_fingerprint"]
        ):
            trigger_type = (
                "CONTEXTUAL_REVIVAL_AFTER_NEGATIVE_EVIDENCE"
            )
            priority = "HIGH"
            reason_code = "POSITIVE_EVIDENCE_IN_NEW_CONTEXT"
        elif (
            anchor_direction == "positive"
            and prior_state == INSUFFICIENT
        ):
            trigger_type = "REVIVAL_AFTER_INSUFFICIENT"
            priority = "MEDIUM"
            reason_code = "NEW_POSITIVE_EVIDENCE_AFTER_INSUFFICIENT"
        elif (
            anchor_direction == "positive"
            and prior_state == ASSOCIATION_ONLY
            and prior_direction == "positive"
            and anchor_state in _POSITIVE_MATURE_STATES
        ):
            trigger_type = "REVIVAL_AFTER_WEAK_ASSOCIATION"
            priority = "MEDIUM"
            reason_code = "POSITIVE_EVIDENCE_MATURITY_UPGRADE"

    if trigger_type is None:
        result["reason_code"] = reason_code
        return result
    if trigger_type not in _TRIGGER_TYPES:
        raise KnowledgeReevaluationError(
            f"unsupported trigger type: {trigger_type}"
        )

    fingerprint = _trigger_fingerprint(
        trigger_type=trigger_type,
        anchor_id=anchor_id,
        prior_id=prior_id,
        concept_fingerprint=str(
            anchor["concept_fingerprint"]
        ),
    )
    result.update(
        {
            "triggered": True,
            "decision": "TRIGGER_REEVALUATION",
            "reason_code": reason_code,
            "trigger_type": trigger_type,
            "priority": priority,
            "trigger_fingerprint": fingerprint,
            "hypothesis_seed": _hypothesis_seed(
                trigger_type=trigger_type,
                anchor=anchor,
                prior=prior,
            ),
        }
    )
    return result


def _contradiction_basis(
    evaluation: dict[str, Any],
) -> dict[str, Any]:
    return {
        "detector_version": CONTRADICTION_DETECTOR_VERSION,
        "reason_code": evaluation["reason_code"],
        "concept_key": evaluation["concept_key"],
        "concept_fingerprint": evaluation[
            "concept_fingerprint"
        ],
        "semantic_fingerprint": evaluation[
            "semantic_fingerprint"
        ],
        "effect_directions": evaluation[
            "effect_directions"
        ],
        "evidence_states": evaluation[
            "evidence_states"
        ],
        "evaluation_fingerprint": evaluation[
            "evaluation_fingerprint"
        ],
        "authority": _authority(),
    }


async def scan_reevaluation_triggers_for_item(
    *,
    repository: Any,
    anchor_item: dict[str, Any],
    candidate_limit: int = 500,
    persist: bool = False,
    hypothesis_synthesis_builder: Callable[..., dict[str, Any]] | None = None,
    retrieval: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if candidate_limit < 1:
        raise KnowledgeReevaluationError(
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
            "trigger_version": REEVALUATION_TRIGGER_VERSION,
            "scan_complete": False,
            "reason_code": "RETRIEVAL_INCOMPLETE",
            "anchor_knowledge_item_id": str(
                anchor_item.get("id") or ""
            )
            or None,
            "evaluated_pair_count": 0,
            "trigger_count": 0,
            "persisted_count": 0,
            "reused_count": 0,
            "contradiction_persisted_count": 0,
            "contradiction_reused_count": 0,
            "evaluations": [],
            "retrieval": retrieval,
            "authority": _authority(),
        }

    evaluations: list[dict[str, Any]] = []
    persisted_count = 0
    reused_count = 0
    contradiction_persisted_count = 0
    contradiction_reused_count = 0

    for row in retrieval.get("items") or []:
        if row.get("retrieval_role") != "direct_evidence":
            continue
        prior = row.get("knowledge_item")
        if not isinstance(prior, dict):
            raise KnowledgeReevaluationError(
                "retrieval returned invalid knowledge item"
            )

        evaluation = evaluate_reevaluation_pair(
            anchor_item=anchor_item,
            prior_item=prior,
        )

        if evaluation["triggered"]:
            synthesis = None
            if hypothesis_synthesis_builder is not None:
                synthesis = hypothesis_synthesis_builder(
                    anchor_item=anchor_item,
                    prior_item=prior,
                    evaluation=evaluation,
                    retrieval=retrieval,
                )
                if not isinstance(synthesis, dict):
                    raise KnowledgeReevaluationError(
                        "hypothesis synthesis builder must return an object"
                    )
                authority = (
                    synthesis.get("authority")
                    if isinstance(synthesis.get("authority"), dict)
                    else {}
                )
                if any(bool(value) for value in authority.values()):
                    raise KnowledgeReevaluationError(
                        "hypothesis synthesis unexpectedly grants authority"
                    )
                evaluation["hypothesis_synthesis"] = synthesis

        if evaluation["triggered"] and persist:
            contradiction = evaluate_knowledge_contradiction(
                first_item=anchor_item,
                second_item=prior,
            )
            contradiction_persistence = None
            if contradiction["contradiction"]:
                contradiction_persistence = (
                    await repository.persist_contradiction(
                        source_knowledge_id=str(
                            anchor_item["id"]
                        ),
                        target_knowledge_id=str(prior["id"]),
                        relation_fingerprint=contradiction[
                            "relation_fingerprint"
                        ],
                        basis=_contradiction_basis(
                            contradiction
                        ),
                    )
                )
                if contradiction_persistence["reused"]:
                    contradiction_reused_count += 1
                else:
                    contradiction_persisted_count += 1

            basis = {
                "trigger_version": REEVALUATION_TRIGGER_VERSION,
                "reason_code": evaluation["reason_code"],
                "priority": evaluation["priority"],
                "concept_key": evaluation["concept_key"],
                "concept_fingerprint": evaluation[
                    "concept_fingerprint"
                ],
                "hypothesis_seed": evaluation[
                    "hypothesis_seed"
                ],
                "hypothesis_synthesis": evaluation.get(
                    "hypothesis_synthesis"
                ),
                "contradiction": evaluation[
                    "contradiction"
                ],
                "contradiction_persistence": (
                    contradiction_persistence
                ),
                "authority": _authority(),
            }
            persistence = (
                await repository.persist_reevaluation_trigger(
                    trigger_fingerprint=evaluation[
                        "trigger_fingerprint"
                    ],
                    trigger_version=REEVALUATION_TRIGGER_VERSION,
                    trigger_type=evaluation["trigger_type"],
                    anchor_knowledge_id=str(
                        anchor_item["id"]
                    ),
                    prior_knowledge_id=str(prior["id"]),
                    concept_key=str(
                        evaluation["concept_key"]
                    ),
                    concept_fingerprint=str(
                        evaluation["concept_fingerprint"]
                    ),
                    priority=str(evaluation["priority"]),
                    basis=basis,
                )
            )
            evaluation["persistence"] = persistence
            if persistence["reused"]:
                reused_count += 1
            else:
                persisted_count += 1

        evaluations.append(evaluation)

    trigger_count = sum(
        1 for row in evaluations if row["triggered"]
    )

    return {
        "trigger_version": REEVALUATION_TRIGGER_VERSION,
        "scan_complete": True,
        "reason_code": "SCAN_COMPLETE",
        "anchor_knowledge_item_id": str(
            anchor_item.get("id") or ""
        )
        or None,
        "evaluated_pair_count": len(evaluations),
        "trigger_count": trigger_count,
        "persisted_count": persisted_count,
        "reused_count": reused_count,
        "contradiction_persisted_count": (
            contradiction_persisted_count
        ),
        "contradiction_reused_count": contradiction_reused_count,
        "evaluations": evaluations,
        "retrieval": {
            "retrieval_version": retrieval[
                "retrieval_version"
            ],
            "candidate_count": retrieval["candidate_count"],
            "matched_count": retrieval["matched_count"],
            "retrieved_count": retrieval[
                "retrieved_count"
            ],
            "blocked_count": retrieval["blocked_count"],
            "candidate_scan_truncated": retrieval[
                "candidate_scan_truncated"
            ],
        },
        "authority": _authority(),
    }
