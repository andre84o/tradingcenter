from __future__ import annotations

import argparse
import asyncio
import json

from app.config import get_settings
from app.services.knowledge_normalization import (
    build_normalization_report,
)
from app.services.knowledge_repository import (
    PostgresKnowledgeRepository,
)


async def run(args: argparse.Namespace) -> dict:
    settings = get_settings()
    repository = PostgresKnowledgeRepository(
        database_url=settings.database_url
    )
    items = await repository.list_items(
        limit=args.limit,
        include_superseded=args.include_superseded,
    )
    report = build_normalization_report(items)
    report["retrieval_limit"] = args.limit
    report["include_superseded"] = args.include_superseded
    report["limit_reached"] = len(items) >= args.limit
    return report


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Audit persisted Knowledge Bank items against "
            "Knowledge Normalization v1."
        )
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=10000,
    )
    parser.add_argument(
        "--include-superseded",
        action="store_true",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.limit < 1:
        raise SystemExit("--limit must be at least 1")
    result = asyncio.run(run(args))
    print(
        json.dumps(
            result,
            indent=2,
            sort_keys=True,
            default=str,
        )
    )
    if result["blocked_count"] > 0:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
