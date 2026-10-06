from __future__ import annotations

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


CONTRADICTION_DETECTOR_VERSION = (
    "knowledge-contradiction-detection-v1"
)
_ACTIONABLE_DIRECTIONS = {"positive", "negative"}


class KnowledgeContradictionError(ValueError):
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
        raise KnowledgeContradictionError(
            f"knowledge normalization failed: {exc}"
        ) from exc

    item_id = str(
        normalized.get("knowledge_item_id") or ""
    ).strip()
    if not item_id:
        raise KnowledgeContradictionError(
            "persisted knowledge item id is required"
        )
    return normalized


def _relation_fingerprint(
    *,
    first_id: str,
    second_id: str,
    semantic_fingerprint: str,
) -> str:
    return canonical_fingerprint(
        {
            "detector_version": CONTRADICTION_DETECTOR_VERSION,
            "relation_type": "CONTRADICTS",
            "knowledge_item_ids": sorted(
                [first_id, second_id]
            ),
            "semantic_fingerprint": semantic_fingerprint,
        }
    )


def evaluate_knowledge_contradiction(
    *,
    first_item: dict[str, Any],
    second_item: dict[str, Any],
) -> dict[str, Any]:
    first = _normalized(first_item)
    second = _normalized(second_item)

    first_id = str(first["knowledge_item_id"])
    second_id = str(second["knowledge_item_id"])
    if first_id == second_id:
        raise KnowledgeContradictionError(
            "cannot compare a knowledge item with itself"
        )

    reason_code = "NO_CONTRADICTION"
    contradiction = False

    if first["concept_key"] != second["concept_key"]:
        reason_code = "DIFFERENT_CONCEPT"
    elif (
        first["concept_fingerprint"]
        != second["concept_fingerprint"]
    ):
        reason_code = "DIFFERENT_CONCEPT_SEMANTICS"
    elif (
        first["semantic_fingerprint"]
        != second["semantic_fingerprint"]
    ):
        reason_code = "DIFFERENT_SCOPE_OR_STRATEGY_CONTEXT"
    else:
        first_evidence = dict(first.get("evidence") or {})
        second_evidence = dict(second.get("evidence") or {})
        first_state = str(
            first_evidence.get("state") or ""
        ).strip()
        second_state = str(
            second_evidence.get("state") or ""
        ).strip()
        first_direction = str(
            first_evidence.get("effect_direction") or ""
        ).strip().lower()
        second_direction = str(
            second_evidence.get("effect_direction") or ""
        ).strip().lower()

        if (
            first_state == INSUFFICIENT
            or second_state == INSUFFICIENT
        ):
            reason_code = "INSUFFICIENT_EVIDENCE"
        elif (
            first_direction not in _ACTIONABLE_DIRECTIONS
            or second_direction not in _ACTIONABLE_DIRECTIONS
        ):
            reason_code = "NON_ACTIONABLE_EFFECT_DIRECTION"
        elif first_direction == second_direction:
            reason_code = "EFFECT_DIRECTION_AGREES"
        else:
            contradiction = True
            reason_code = "OPPOSING_EFFECT_DIRECTION"

    relation_fingerprint = None
    if contradiction:
        relation_fingerprint = _relation_fingerprint(
            first_id=first_id,
            second_id=second_id,
            semantic_fingerprint=str(
                first["semantic_fingerprint"]
            ),
        )

    result = {
        "detector_version": CONTRADICTION_DETECTOR_VERSION,
        "contradiction": contradiction,
        "decision": (
            "CONTRADICTION"
            if contradiction
            else "NO_CONTRADICTION"
        ),
        "reason_code": reason_code,
        "knowledge_item_ids": sorted(
            [first_id, second_id]
        ),
        "concept_key": first.get("concept_key"),
        "concept_fingerprint": first.get(
            "concept_fingerprint"
        ),
        "semantic_fingerprint": (
            first.get("semantic_fingerprint")
            if contradiction
            else None
        ),
        "effect_directions": {
            first_id: (
                first.get("evidence") or {}
            ).get("effect_direction"),
            second_id: (
                second.get("evidence") or {}
            ).get("effect_direction"),
        },
        "evidence_states": {
            first_id: (
                first.get("evidence") or {}
            ).get("state"),
            second_id: (
                second.get("evidence") or {}
            ).get("state"),
        },
        "relation_fingerprint": relation_fingerprint,
        "authority": _authority(),
    }
    result["evaluation_fingerprint"] = canonical_fingerprint(
        {
            key: value
            for key, value in result.items()
            if key != "evaluation_fingerprint"
        }
    )
    return result


async def detect_contradictions_for_item(
    *,
    repository: Any,
    anchor_item: dict[str, Any],
    candidate_limit: int = 500,
    persist: bool = True,
) -> dict[str, Any]:
    if candidate_limit < 1:
        raise KnowledgeContradictionError(
            "candidate_limit must be at least 1"
        )

    retrieval = await retrieve_relevant_knowledge(
        repository=repository,
        anchor_item=anchor_item,
        limit=candidate_limit,
        candidate_limit=candidate_limit,
    )

    if retrieval.get("retrieval_complete") is not True:
        return {
            "detector_version": CONTRADICTION_DETECTOR_VERSION,
            "scan_complete": False,
            "eligible_for_persistence": False,
            "reason_code": "RETRIEVAL_INCOMPLETE",
            "anchor_knowledge_item_id": str(
                anchor_item.get("id") or ""
            )
            or None,
            "evaluated_pair_count": 0,
            "contradiction_count": 0,
            "persisted_count": 0,
            "reused_count": 0,
            "evaluations": [],
            "retrieval": retrieval,
            "authority": _authority(),
        }

    evaluations: list[dict[str, Any]] = []
    persisted_count = 0
    reused_count = 0

    for row in retrieval.get("items") or []:
        if row.get("retrieval_role") != "direct_evidence":
            continue

        candidate = row.get("knowledge_item")
        if not isinstance(candidate, dict):
            raise KnowledgeContradictionError(
                "retrieval returned invalid knowledge item"
            )

        evaluation = evaluate_knowledge_contradiction(
            first_item=anchor_item,
            second_item=candidate,
        )

        if evaluation["contradiction"] and persist:
            anchor_id = str(anchor_item.get("id") or "")
            candidate_id = str(candidate.get("id") or "")
            basis = {
                "detector_version": (
                    CONTRADICTION_DETECTOR_VERSION
                ),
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
            persisted = await repository.persist_contradiction(
                source_knowledge_id=anchor_id,
                target_knowledge_id=candidate_id,
                relation_fingerprint=evaluation[
                    "relation_fingerprint"
                ],
                basis=basis,
            )
            evaluation["persistence"] = persisted
            if persisted["reused"]:
                reused_count += 1
            else:
                persisted_count += 1

        evaluations.append(evaluation)

    contradiction_count = sum(
        1
        for row in evaluations
        if row["contradiction"]
    )

    return {
        "detector_version": CONTRADICTION_DETECTOR_VERSION,
        "scan_complete": True,
        "eligible_for_persistence": True,
        "reason_code": "SCAN_COMPLETE",
        "anchor_knowledge_item_id": str(
            anchor_item.get("id") or ""
        )
        or None,
        "evaluated_pair_count": len(evaluations),
        "contradiction_count": contradiction_count,
        "persisted_count": persisted_count,
        "reused_count": reused_count,
        "evaluations": evaluations,
        "retrieval": {
            "retrieval_version": retrieval[
                "retrieval_version"
            ],
            "candidate_count": retrieval[
                "candidate_count"
            ],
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
