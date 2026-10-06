from __future__ import annotations

from typing import Any
from uuid import UUID

from app.services.closed_learning_loop import (
    process_projection_for_closed_learning_loop,
)
from app.services.knowledge_counterfactual_rule_decision import (
    DECISION_SUMMARY_KEY,
    PROJECTOR_NAME,
    PROJECTOR_VERSION,
    SOURCE_KIND,
    build_counterfactual_decision_items,
)


async def project_persisted_counterfactual_rule_decision_knowledge(
    *,
    research_repository: Any,
    knowledge_repository: Any,
    candidate_id: UUID,
) -> dict[str, Any]:
    candidate = await research_repository.get_strategy_candidate(
        candidate_id=candidate_id
    )
    if candidate is None:
        raise ValueError(
            f"Strategy candidate not found: {candidate_id}"
        )

    validation = (
        candidate.get("validation_summary")
        if isinstance(
            candidate.get("validation_summary"),
            dict,
        )
        else {}
    )
    decision = validation.get(DECISION_SUMMARY_KEY)
    if not isinstance(decision, dict):
        raise ValueError(
            "Candidate has no persisted "
            f"{DECISION_SUMMARY_KEY} decision"
        )

    source_fingerprint, run_key, items = (
        build_counterfactual_decision_items(
            decision=decision,
            candidate=candidate,
        )
    )
    persisted = await knowledge_repository.project_items(
        run_key=run_key,
        projector_name=PROJECTOR_NAME,
        projector_version=PROJECTOR_VERSION,
        source_kind=SOURCE_KIND,
        source_id=str(candidate_id),
        source_fingerprint=source_fingerprint,
        items=items,
    )
    closed_loop = None
    closed_loop_error = None
    try:
        closed_loop = await process_projection_for_closed_learning_loop(
            repository=knowledge_repository,
            projection_run_id=str(persisted["projection_run_id"]),
            queue_evolution=not bool(persisted.get("reused")),
        )
    except Exception as exc:
        closed_loop_error = f"{type(exc).__name__}: {exc}"

    return {
        "projector": f"{PROJECTOR_NAME}:{PROJECTOR_VERSION}",
        "source_kind": SOURCE_KIND,
        "candidate_id": str(candidate_id),
        "knowledge_item_count": len(items),
        "closed_learning_loop": closed_loop,
        "closed_learning_loop_error": closed_loop_error,
        **persisted,
        "authority": {
            "counterfactual_recompute": False,
            "candidate_creation": False,
            "automatic_test_start": False,
            "paper": False,
            "risk_guard": False,
            "promotion": False,
            "live": False,
        },
    }
