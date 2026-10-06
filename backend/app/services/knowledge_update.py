from __future__ import annotations

from typing import Any, Callable

from app.services.knowledge_relation_inference import (
    infer_relations_for_item,
)
from app.services.knowledge_reevaluation import (
    scan_reevaluation_triggers_for_item,
)
from app.services.knowledge_retrieval import (
    retrieve_relevant_knowledge,
)


KNOWLEDGE_UPDATE_VERSION = "knowledge-update-v1"


def _authority() -> dict[str, bool]:
    return {
        "candidate_creation": False,
        "automatic_test_start": False,
        "paper": False,
        "risk_guard": False,
        "promotion": False,
        "live": False,
    }


async def process_knowledge_item_update(
    *,
    repository: Any,
    anchor_item: dict[str, Any],
    candidate_limit: int = 500,
    persist: bool = True,
    hypothesis_synthesis_builder: (
        Callable[..., dict[str, Any]] | None
    ) = None,
) -> dict[str, Any]:
    retrieval = await retrieve_relevant_knowledge(
        repository=repository,
        anchor_item=anchor_item,
        limit=candidate_limit,
        candidate_limit=candidate_limit,
    )

    relations = await infer_relations_for_item(
        repository=repository,
        anchor_item=anchor_item,
        candidate_limit=candidate_limit,
        persist=persist,
        retrieval=retrieval,
    )
    reevaluation = await scan_reevaluation_triggers_for_item(
        repository=repository,
        anchor_item=anchor_item,
        candidate_limit=candidate_limit,
        persist=persist,
        hypothesis_synthesis_builder=hypothesis_synthesis_builder,
        retrieval=retrieval,
    )

    return {
        "update_version": KNOWLEDGE_UPDATE_VERSION,
        "anchor_knowledge_item_id": str(
            anchor_item.get("id") or ""
        )
        or None,
        "retrieval": retrieval,
        "relations": relations,
        "reevaluation": reevaluation,
        "authority": _authority(),
    }


__all__ = [
    "KNOWLEDGE_UPDATE_VERSION",
    "process_knowledge_item_update",
]
