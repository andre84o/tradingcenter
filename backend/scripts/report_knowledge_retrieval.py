from __future__ import annotations

import argparse
import asyncio
import json

from app.config import get_settings
from app.services.knowledge_repository import (
    PostgresKnowledgeRepository,
)
from app.services.knowledge_retrieval import (
    retrieve_relevant_knowledge,
)


async def run(args: argparse.Namespace) -> dict:
    settings = get_settings()
    repository = PostgresKnowledgeRepository(
        database_url=settings.database_url
    )
    anchor = await repository.get_item(
        item_id=args.anchor_id,
        include_superseded=False,
    )
    if anchor is None:
        raise SystemExit(
            "Anchor knowledge item was not found or is superseded"
        )

    result = await retrieve_relevant_knowledge(
        repository=repository,
        anchor_item=anchor,
        limit=args.limit,
        candidate_limit=args.candidate_limit,
    )
    return {
        "retrieval_version": result["retrieval_version"],
        "query": result["query"],
        "candidate_count": result["candidate_count"],
        "candidate_limit": result["candidate_limit"],
        "candidate_scan_truncated": (
            result["candidate_scan_truncated"]
        ),
        "matched_count": result["matched_count"],
        "retrieved_count": result["retrieved_count"],
        "retrieval_complete": result["retrieval_complete"],
        "eligible_for_downstream_reasoning": (
            result["eligible_for_downstream_reasoning"]
        ),
        "blocked": result["blocked"],
        "blocked_count": result["blocked_count"],
        "ranking_policy": result["ranking_policy"],
        "authority": result["authority"],
        "results": [
            {
                "rank": index,
                "knowledge_item_id": row[
                    "normalized"
                ]["knowledge_item_id"],
                "knowledge_type": row[
                    "normalized"
                ]["knowledge_type"],
                "concept_key": row[
                    "normalized"
                ]["concept_key"],
                "retrieval_role": row["retrieval_role"],
                "relevance_score": row["relevance_score"],
                "reason_codes": row["reason_codes"],
                "symbols": row["normalized"]["symbols"],
                "timeframes": row[
                    "normalized"
                ]["timeframes"],
                "regimes": row["normalized"]["regimes"],
                "lineage": row["normalized"]["lineage"],
                "evidence": row["normalized"]["evidence"],
                "source_kind": row[
                    "normalized"
                ]["provenance"]["source_kind"],
                "source_id": row[
                    "normalized"
                ]["provenance"]["source_id"],
            }
            for index, row in enumerate(
                result["items"],
                start=1,
            )
        ],
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Retrieve structurally relevant current Knowledge Bank "
            "items for one persisted anchor item."
        )
    )
    parser.add_argument(
        "--anchor-id",
        required=True,
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=20,
    )
    parser.add_argument(
        "--candidate-limit",
        type=int,
        default=500,
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.limit < 1:
        raise SystemExit("--limit must be at least 1")
    if args.candidate_limit < args.limit:
        raise SystemExit(
            "--candidate-limit must be >= --limit"
        )

    result = asyncio.run(run(args))
    print(
        json.dumps(
            result,
            indent=2,
            sort_keys=True,
            default=str,
        )
    )
    if not result["retrieval_complete"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
