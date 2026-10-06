from __future__ import annotations

import argparse
import asyncio
import json
from uuid import UUID

from app.config import get_settings
from app.services.closed_learning_loop import (
    process_projection_for_closed_learning_loop,
)
from app.services.knowledge_failure_diagnosis import (
    PROJECTOR_NAME,
    PROJECTOR_VERSION,
    SOURCE_KIND,
    build_failure_diagnosis_items,
)
from app.services.knowledge_repository import (
    PostgresKnowledgeRepository,
)
from app.services.research_repository import (
    PostgresResearchRepository,
)


async def run(args: argparse.Namespace) -> dict:
    settings = get_settings()
    research_repository = PostgresResearchRepository(
        database_url=settings.database_url
    )
    knowledge_repository = PostgresKnowledgeRepository(
        database_url=settings.database_url
    )

    candidate_id = UUID(args.candidate_id)
    candidate = await research_repository.get_strategy_candidate(
        candidate_id=candidate_id
    )
    if candidate is None:
        raise SystemExit(
            f"Strategy candidate not found: {candidate_id}"
        )

    diagnosis = (
        await research_repository.get_candidate_failure_diagnosis(
            candidate_id=candidate_id
        )
    )
    if diagnosis is None:
        raise SystemExit(
            f"Failure diagnosis not found: {candidate_id}"
        )

    source_fingerprint, run_key, items = (
        build_failure_diagnosis_items(
            diagnosis=diagnosis,
            candidate=candidate,
        )
    )
    persisted = await knowledge_repository.project_items(
        run_key=run_key,
        projector_name=PROJECTOR_NAME,
        projector_version=PROJECTOR_VERSION,
        source_kind=SOURCE_KIND,
        source_id=str(diagnosis["id"]),
        source_fingerprint=source_fingerprint,
        items=items,
    )
    closed_loop = None
    closed_loop_error = None
    try:
        closed_loop = await process_projection_for_closed_learning_loop(
            repository=knowledge_repository,
            projection_run_id=str(persisted["projection_run_id"]),
        )
    except Exception as exc:
        closed_loop_error = f"{type(exc).__name__}: {exc}"

    return {
        "projector": f"{PROJECTOR_NAME}:{PROJECTOR_VERSION}",
        "source_kind": SOURCE_KIND,
        "candidate_id": str(candidate_id),
        "diagnosis_id": str(diagnosis["id"]),
        "knowledge_item_count": len(items),
        "closed_learning_loop": closed_loop,
        "closed_learning_loop_error": closed_loop_error,
        **persisted,
        "authority": {
            "paper_mutation_allowed": False,
            "risk_guard_mutation_allowed": False,
            "promotion_allowed": False,
            "live_execution_allowed": False,
            "counterfactual_start_allowed": False,
        },
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Project one completed Research Candidate Failure "
            "Diagnosis into Knowledge Bank."
        )
    )
    parser.add_argument(
        "--candidate-id",
        required=True,
        help="Rejected strategy_candidates UUID.",
    )
    return parser.parse_args()


def main() -> None:
    payload = asyncio.run(run(parse_args()))
    print(
        json.dumps(
            payload,
            indent=2,
            sort_keys=True,
            default=str,
        )
    )


if __name__ == "__main__":
    main()
