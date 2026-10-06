from __future__ import annotations

import argparse
import asyncio
import json

from app.config import get_settings
from app.services.knowledge_maintenance import (
    run_daily_consolidation,
    run_weekly_reevaluation,
)
from app.services.knowledge_repository import (
    PostgresKnowledgeRepository,
)


async def run(mode: str) -> dict:
    settings = get_settings()
    repository = PostgresKnowledgeRepository(
        database_url=settings.database_url
    )
    if mode == "daily":
        return await run_daily_consolidation(
            repository=repository
        )
    if mode == "weekly":
        return await run_weekly_reevaluation(
            repository=repository
        )
    raise ValueError(f"unsupported knowledge maintenance mode: {mode}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--mode",
        choices=("daily", "weekly"),
        required=True,
    )
    args = parser.parse_args()
    result = asyncio.run(run(args.mode))
    print(
        json.dumps(
            result,
            sort_keys=True,
            default=str,
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
