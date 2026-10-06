from __future__ import annotations

import argparse
import asyncio
import json
from typing import Any
from uuid import UUID

from app.config import get_settings
from app.services.knowledge_historical_validation import (
    PROJECTOR_NAME,
    PROJECTOR_VERSION,
    SOURCE_KIND,
    build_historical_validation_items,
)
from app.services.knowledge_repository import (
    PostgresKnowledgeRepository,
)
from app.services.research_results_repository import (
    PostgresResearchResultsRepository,
)


async def _project_experiment(
    *,
    research_repository: PostgresResearchResultsRepository,
    knowledge_repository: PostgresKnowledgeRepository,
    experiment: dict[str, Any],
) -> dict[str, Any]:
    experiment_id = UUID(str(experiment["id"]))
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
        "window_count": len(windows),
        "knowledge_item_count": len(items),
        **persisted,
    }


async def run(args: argparse.Namespace) -> dict[str, Any]:
    settings = get_settings()
    research_repository = PostgresResearchResultsRepository(
        database_url=settings.database_url
    )
    knowledge_repository = PostgresKnowledgeRepository(
        database_url=settings.database_url
    )

    if args.experiment_id:
        detail = await research_repository.get_experiment(
            experiment_id=UUID(args.experiment_id)
        )
        experiments = [detail] if detail is not None else []
    else:
        experiments = await research_repository.get_experiments(
            lineage=args.lineage,
            symbol=args.symbol,
            experiment_type=args.experiment_type,
            status="completed",
            limit=args.limit,
        )

    results = []
    for experiment in experiments:
        if experiment is None:
            continue
        results.append(
            await _project_experiment(
                research_repository=research_repository,
                knowledge_repository=knowledge_repository,
                experiment=experiment,
            )
        )

    return {
        "projector": f"{PROJECTOR_NAME}:{PROJECTOR_VERSION}",
        "source_kind": SOURCE_KIND,
        "requested_experiment_id": args.experiment_id,
        "run_count": len(results),
        "results": results,
        "authority": {
            "paper_mutation_allowed": False,
            "risk_guard_mutation_allowed": False,
            "promotion_allowed": False,
            "live_execution_allowed": False,
        },
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Project completed historical research experiments "
            "into Knowledge Bank."
        )
    )
    parser.add_argument(
        "--experiment-id",
        help="Project one research_experiments UUID.",
    )
    parser.add_argument(
        "--lineage",
        help="Optional lineage filter for bounded backfill.",
    )
    parser.add_argument(
        "--symbol",
        help="Optional symbol filter for bounded backfill.",
    )
    parser.add_argument(
        "--experiment-type",
        choices=(
            "walk_forward",
            "historical_backtest",
            "strategy_experiment",
        ),
        help="Optional experiment type filter.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=20,
        help="Maximum completed experiments. Default: 20.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.limit <= 0:
        raise SystemExit("--limit must be > 0")
    payload = asyncio.run(run(args))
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
