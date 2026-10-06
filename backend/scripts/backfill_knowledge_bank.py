from __future__ import annotations

import argparse
import asyncio
import json
from typing import Any
from uuid import UUID

from app.config import get_settings
from app.services.knowledge_bank import (
    PROJECTOR_NAME,
    PROJECTOR_VERSION,
    SOURCE_KIND,
    build_learning_analysis_items,
)
from app.services.knowledge_repository import (
    PostgresKnowledgeRepository,
)
from app.services.learning_analysis_repository import (
    PostgresLearningAnalysisRepository,
)


async def _project_run(
    *,
    learning_repository: PostgresLearningAnalysisRepository,
    knowledge_repository: PostgresKnowledgeRepository,
    run: dict[str, Any],
) -> dict[str, Any]:
    run_id = UUID(str(run["id"]))
    findings = await learning_repository.get_analysis_findings(
        run_id=run_id
    )
    source_fingerprint, run_key, items = (
        build_learning_analysis_items(
            run=run,
            findings=findings,
        )
    )
    persisted = await knowledge_repository.project_items(
        run_key=run_key,
        projector_name=PROJECTOR_NAME,
        projector_version=PROJECTOR_VERSION,
        source_kind=SOURCE_KIND,
        source_id=str(run_id),
        source_fingerprint=source_fingerprint,
        items=items,
    )
    return {
        "learning_analysis_run_id": str(run_id),
        "finding_count": len(findings),
        **persisted,
    }


async def run(args: argparse.Namespace) -> dict[str, Any]:
    settings = get_settings()
    learning_repository = PostgresLearningAnalysisRepository(
        database_url=settings.database_url
    )
    knowledge_repository = PostgresKnowledgeRepository(
        database_url=settings.database_url
    )

    if args.run_id:
        detail = await learning_repository.get_analysis_run(
            run_id=UUID(args.run_id)
        )
        runs = [detail] if detail is not None else []
    else:
        runs = await learning_repository.get_analysis_runs(
            data_source=args.data_source,
            limit=args.limit,
        )

    results = []
    for row in runs:
        if row is None:
            continue
        results.append(
            await _project_run(
                learning_repository=learning_repository,
                knowledge_repository=knowledge_repository,
                run=row,
            )
        )

    return {
        "projector": f"{PROJECTOR_NAME}:{PROJECTOR_VERSION}",
        "source_kind": SOURCE_KIND,
        "requested_run_id": args.run_id,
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
            "Project existing Learning Analysis findings into "
            "Knowledge Bank v1."
        )
    )
    parser.add_argument(
        "--run-id",
        help="Project one learning_analysis_runs UUID.",
    )
    parser.add_argument(
        "--data-source",
        choices=(
            "historical_discovery",
            "historical_validation",
            "paper",
        ),
        help="Optional Learning Analysis data_source filter.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=50,
        help="Maximum runs for a bounded backfill. Default: 50.",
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
