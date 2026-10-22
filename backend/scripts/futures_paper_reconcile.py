"""Read-only reconciliation of futures PAPER state (migration 108).

docs/okx-futures-long-short.md, "Reconciliation".

    $PY scripts/futures_paper_reconcile.py [--agent-id <agent_id>]

Compares, per agent: reserved margin against the open futures positions,
each position's contracts against its fills, each position's margin against
its margin ledger entries, and closed episodes against residual margin.
Prints the discrepancies as JSON and exits 1 when there are any. It never
writes, repairs or resets anything.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any

from app.config import get_settings
from app.services.futures_paper_repository import (
    PostgresFuturesPaperRepository,
)


async def run(agent_id: str | None) -> list[dict[str, Any]]:
    settings = get_settings()
    if settings.database_backend != "postgres":
        raise SystemExit("futures PAPER reconciliation requires PostgreSQL")
    repository = PostgresFuturesPaperRepository(
        database_url=settings.database_url
    )
    return await repository.reconcile(agent_id)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--agent-id", default=None)
    args = parser.parse_args(argv)
    discrepancies = asyncio.run(run(args.agent_id))
    print(
        json.dumps(
            {"discrepancies": discrepancies, "ok": not discrepancies},
            indent=2,
            sort_keys=True,
            default=str,
        )
    )
    return 1 if discrepancies else 0


if __name__ == "__main__":
    sys.exit(main())
