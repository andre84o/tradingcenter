from __future__ import annotations

import argparse
import asyncio
import json
from collections import Counter

from app.config import get_settings
from app.services.capability_registry import build_capability_registry
from app.services.capability_requirements import (
    build_capability_gap_backfill_observations,
)
from app.services.research_repository import PostgresResearchRepository


BACKFILL_VERSION = "capability-gap-backfill-v1"


async def run(*, dry_run: bool = False) -> dict:
    settings = get_settings()
    repository = PostgresResearchRepository(
        database_url=settings.database_url
    )

    feature_registry_entries = await repository.list_feature_registry()
    historical_coverage = (
        await repository.list_historical_capability_coverage()
    )
    registry_snapshot = build_capability_registry(
        settings=settings,
        feature_registry_entries=feature_registry_entries,
        historical_coverage=historical_coverage,
    )
    await repository.sync_capability_registry(
        snapshot=registry_snapshot
    )

    rows = (
        await repository.list_feature_gaps_for_capability_observation(
            registry_fingerprint=registry_snapshot[
                "registry_fingerprint"
            ],
        )
    )
    observations = build_capability_gap_backfill_observations(
        rows=rows,
        registry_snapshot=registry_snapshot,
    )

    if observations and not dry_run:
        await repository.sync_capability_gap_observations(
            observations=observations
        )

    domains = Counter(
        str(item.get("gap_domain") or "unknown")
        for item in observations
    )
    codes = Counter(
        str(item.get("gap_code") or "unknown")
        for item in observations
    )
    return {
        "backfill_version": BACKFILL_VERSION,
        "dry_run": dry_run,
        "registry_fingerprint": registry_snapshot[
            "registry_fingerprint"
        ],
        "stale_gap_rows": len(rows),
        "observations": len(observations),
        "domains": dict(sorted(domains.items())),
        "codes": dict(sorted(codes.items())),
        "candidate_status_mutation": False,
        "historical_validation_rerun": False,
        "proposal_generation": False,
        "capability_building": False,
        "paper_authority": False,
        "live_authority": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Backfill existing research feature gaps against the current "
            "Capability Registry without reopening candidates."
        )
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Classify stale gaps without persisting observations.",
    )
    args = parser.parse_args()
    result = asyncio.run(run(dry_run=args.dry_run))
    print(
        json.dumps(
            result,
            indent=2,
            sort_keys=True,
            default=str,
        )
    )


if __name__ == "__main__":
    main()
