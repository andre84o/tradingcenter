"""Append-only equity snapshots (S1-lite, migration 116).

docs/self-improving-system-plan.md, "S1. Oföränderlig mätning". One row per
agent (every status) and per benchmark price into ``equity_snapshots``,
whose database trigger computes the hash chain and refuses UPDATE, DELETE
and TRUNCATE. Started hourly by ``tradingcenter-equity-snapshot.timer``
with ``--apply``.

Dry-run by default: it builds and counts the rows, writes nothing.
``--apply`` inserts (a rerun in the same hour writes nothing). ``--verify``
recomputes every chain and prints the newest hash per subject.

Exit codes: 0 ok; 3 a benchmark price was refused (agent rows were still
written); 4 ``--verify`` found a broken chain.

    python scripts/snapshot_equity.py            # dry-run
    python scripts/snapshot_equity.py --apply
    python scripts/snapshot_equity.py --verify
"""
from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime, timezone
from typing import Any

from app.config import get_settings
from app.services.equity_snapshots import run_snapshot


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else value


async def verify(repository: Any) -> dict[str, Any]:
    chains = await repository.chain_status()
    return {
        "chains": [{key: _iso(value) for key, value in chain.items()} for chain in chains],
        "rows": sum(int(chain["rows"]) for chain in chains),
        "broken": sum(int(chain["broken"]) for chain in chains),
    }


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    mode = result.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="write (default: dry-run)")
    mode.add_argument("--verify", action="store_true", help="recompute every hash chain")
    return result


async def main() -> None:
    args = parser().parse_args()
    settings = get_settings()
    if settings.database_backend != "postgres":
        raise SystemExit("equity snapshots require DATABASE_BACKEND=postgres")
    from app.services.postgres_repositories import (
        PostgresColonyRepository,
        PostgresEquitySnapshotRepository,
    )

    repository = PostgresEquitySnapshotRepository(database_url=settings.database_url)
    if args.verify:
        report = await verify(repository)
        print(json.dumps(report, sort_keys=True))
        if report["broken"]:
            raise SystemExit(4)
        return
    colony = PostgresColonyRepository(database_url=settings.database_url)
    venue = settings.market_data_provider.lower()

    async def latest_reference(symbol: str) -> dict[str, Any]:
        return await colony.get_latest_market_reference(exchange=venue, symbol=symbol)

    report = await run_snapshot(
        agents=await repository.snapshot_agents(),
        latest_reference=latest_reference,
        repository=repository,
        venue=venue,
        now=datetime.now(timezone.utc),
        apply=args.apply,
    )
    print(json.dumps(report, sort_keys=True))
    if not report["ok"]:
        raise SystemExit(3)


if __name__ == "__main__":
    asyncio.run(main())
