from __future__ import annotations

from typing import Any
from uuid import UUID

from app.services.knowledge_historical_validation import (
    PROJECTOR_NAME,
    PROJECTOR_VERSION,
    SOURCE_KIND,
    build_historical_validation_items,
)


async def project_completed_historical_validation_knowledge(
    *,
    research_repository: Any,
    knowledge_repository: Any,
    experiment_id: UUID,
) -> dict[str, Any]:
    experiment = await research_repository.get_experiment(
        experiment_id=experiment_id
    )
    if experiment is None:
        raise ValueError(
            f"Research experiment not found: {experiment_id}"
        )

    status = str(experiment.get("status") or "").strip().lower()
    if status != "completed":
        raise ValueError(
            "Historical validation knowledge projection requires "
            "a completed experiment"
        )

    windows = await research_repository.get_experiment_windows(
        experiment_id=experiment_id
    )
    source_fingerprint, run_key, items = (
        build_historical_validation_items(
            experiment=experiment,
            windows=windows,
        )
    )
    persisted = await knowledge_repository.project_items(
        run_key=run_key,
        projector_name=PROJECTOR_NAME,
        projector_version=PROJECTOR_VERSION,
        source_kind=SOURCE_KIND,
        source_id=str(experiment_id),
        source_fingerprint=source_fingerprint,
        items=items,
    )
    return {
        "research_experiment_id": str(experiment_id),
        "experiment_status": status,
        "window_count": len(windows),
        "knowledge_item_count": len(items),
        **persisted,
        "authority": {
            "candidate_creation": False,
            "automatic_test_start": False,
            "paper": False,
            "risk_guard": False,
            "promotion": False,
            "live": False,
        },
    }
