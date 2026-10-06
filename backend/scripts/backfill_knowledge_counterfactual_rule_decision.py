from __future__ import annotations

import argparse
import asyncio
import json
from uuid import UUID

from app.config import get_settings
from app.services.knowledge_counterfactual_rule_projection import (
    project_persisted_counterfactual_rule_decision_knowledge,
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

    return await project_persisted_counterfactual_rule_decision_knowledge(
        research_repository=research_repository,
        knowledge_repository=knowledge_repository,
        candidate_id=candidate_id,
    )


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
