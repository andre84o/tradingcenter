from __future__ import annotations

import argparse
import asyncio
import json

from app.config import get_settings
from app.services.knowledge_forward_repository import (
    PostgresKnowledgeForwardRepository,
)
from app.services.knowledge_paper_trade_projection import (
    project_paper_trade_snapshot_knowledge,
)
from app.services.knowledge_repository import (
    PostgresKnowledgeRepository,
)


async def run(args: argparse.Namespace) -> dict:
    settings = get_settings()
    forward = PostgresKnowledgeForwardRepository(
        database_url=settings.database_url
    )
    knowledge = PostgresKnowledgeRepository(
        database_url=settings.database_url
    )

    try:
        return await project_paper_trade_snapshot_knowledge(
            forward_repository=forward,
            knowledge_repository=knowledge,
            lineage=args.lineage,
            symbol=args.symbol,
            queue_evolution=False,
        )
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Project one lineage+symbol PAPER trade snapshot "
            "into Knowledge Bank."
        )
    )
    parser.add_argument("--lineage", required=True)
    parser.add_argument("--symbol", required=True)
    return parser.parse_args()


def main() -> None:
    print(
        json.dumps(
            asyncio.run(run(parse_args())),
            indent=2,
            sort_keys=True,
            default=str,
        )
    )


if __name__ == "__main__":
    main()
