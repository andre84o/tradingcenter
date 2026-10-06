from __future__ import annotations

import argparse
import asyncio
import json
from uuid import UUID

from app.config import get_settings
from app.services.knowledge_counterfactual_rule_decision import (
    DECISION_SUMMARY_KEY,
    PROJECTOR_NAME,
    PROJECTOR_VERSION,
    SOURCE_KIND,
    build_counterfactual_decision_items,
)
from app.services.knowledge_repository import (
    PostgresKnowledgeRepository,
)
from app.services.research_repository import (
    PostgresResearchRepository,
)


async def run(args: argparse.Namespace) -> dict:
    settings = get_settings()
    candidate_id = UUID(args.candidate_id)
    research_repository = PostgresResearchRepository(
        database_url=settings.database_url
    )
    knowledge_repository = PostgresKnowledgeRepository(
        database_url=settings.database_url
    )

    candidate = await research_repository.get_strategy_candidate(
        candidate_id=candidate_id
    )
    if candidate is None:
        raise SystemExit(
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
        raise SystemExit(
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

    return {
        "projector": f"{PROJECTOR_NAME}:{PROJECTOR_VERSION}",
        "source_kind": SOURCE_KIND,
        "candidate_id": str(candidate_id),
        "knowledge_item_count": len(items),
        **persisted,
        "authority": {
            "counterfactual_recompute_allowed": False,
            "paper_mutation_allowed": False,
            "risk_guard_mutation_allowed": False,
            "promotion_allowed": False,
            "live_execution_allowed": False,
            "candidate_creation_allowed": False,
        },
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Project one already-persisted Counterfactual "
            "Rule Decision into Knowledge Bank without "
            "recomputing research."
        )
    )
    parser.add_argument(
        "--candidate-id",
        required=True,
        help=(
            "Rejected strategy_candidates UUID with a persisted "
            "counterfactual_rule_decision_v1."
        ),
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
