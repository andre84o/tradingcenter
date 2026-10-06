from __future__ import annotations

import argparse
import asyncio
import json

from app.config import get_settings
from app.services.champion_rollback import (
    PostgresChampionRollbackRepository,
)


async def _run(*, apply: bool) -> dict:
    settings = get_settings()
    if apply and not settings.paper_champion_auto_rollback_enabled:
        raise SystemExit(
            "PAPER_CHAMPION_AUTO_ROLLBACK_ENABLED must be true "
            "before --apply is allowed"
        )

    repository = PostgresChampionRollbackRepository(
        database_url=settings.database_url
    )
    return await repository.evaluate_next(apply=apply)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--apply",
        action="store_true",
        help=(
            "Register an eligible rollback. Without this flag the "
            "command is read-only."
        ),
    )
    args = parser.parse_args()
    result = asyncio.run(_run(apply=args.apply))
    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()
