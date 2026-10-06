from __future__ import annotations

import argparse
import asyncio
import json

from app.config import get_settings
from app.services.knowledge_reevaluation import (
    scan_reevaluation_triggers_for_item,
)
from app.services.knowledge_repository import (
    PostgresKnowledgeRepository,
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

    result = await scan_reevaluation_triggers_for_item(
        repository=repository,
        anchor_item=anchor,
        candidate_limit=args.candidate_limit,
        persist=args.persist,
    )
    return result


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Evaluate C4 Knowledge Re-evaluation Triggers for one "
            "current persisted Knowledge Bank item."
        )
    )
    parser.add_argument("--anchor-id", required=True)
    parser.add_argument(
        "--candidate-limit",
        type=int,
        default=500,
    )
    parser.add_argument(
        "--persist",
        action="store_true",
        help=(
            "Persist eligible append-only re-evaluation triggers and "
            "any exact C3 contradiction relation."
        ),
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.candidate_limit < 1:
        raise SystemExit(
            "--candidate-limit must be at least 1"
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
    if not result["scan_complete"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
