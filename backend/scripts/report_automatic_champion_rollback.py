from __future__ import annotations

import asyncio
import json

from app.config import get_settings
from app.services.automatic_champion_rollback import (
    PostgresAutomaticChampionRollbackRepository,
)


async def _run() -> dict:
    settings = get_settings()
    repository = PostgresAutomaticChampionRollbackRepository(
        database_url=settings.database_url
    )
    return {
        "mode": "dry_run",
        "automatic_rollback_enabled": (
            settings.paper_automatic_rollback_enabled
        ),
        "result": await repository.evaluate_current(apply=False),
    }


def main() -> None:
    print(
        json.dumps(
            asyncio.run(_run()),
            indent=2,
            default=str,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
