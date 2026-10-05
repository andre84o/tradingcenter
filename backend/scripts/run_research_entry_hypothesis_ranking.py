import argparse
import asyncio
import json
from uuid import UUID

from app.config import get_settings
from app.services.research_entry_hypothesis_ranking import (
    build_entry_failure_hypothesis_ranking,
)
from app.services.research_repository import (
    PostgresResearchRepository,
)


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Rank coverage-gated entry-failure hypotheses from a "
            "completed Research Entry Context Backfill run."
        )
    )
    parser.add_argument("--candidate-id", required=True)
    args = parser.parse_args()

    settings = get_settings()
    candidate_id = UUID(args.candidate_id)
    repository = PostgresResearchRepository(
        database_url=settings.database_url
    )
    backfill = await repository.get_entry_context_backfill(
        candidate_id=candidate_id
    )
    if backfill is None:
        raise SystemExit(
            f"No Research Entry Context Backfill for candidate: "
            f"{candidate_id}"
        )

    result = build_entry_failure_hypothesis_ranking(
        backfill=backfill
    )
    ranking_run_id = (
        await repository.save_entry_failure_hypothesis_ranking(
            result=result
        )
    )
    print(
        json.dumps(
            {
                "ranking_run_id": str(ranking_run_id),
                "candidate_id": str(candidate_id),
                "selected_hypothesis": result[
                    "selected_hypothesis"
                ],
                "summary": result["summary"],
                "rankings": result["rankings"],
                "paper_execution_authority": False,
                "live_execution_authority": False,
            },
            indent=2,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
