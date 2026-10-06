from __future__ import annotations

import argparse
import asyncio
from collections import Counter
import json

from app.config import get_settings
from app.services.capability_operationalization import (
    CAPABILITY_OPERATIONALIZATION_POLICY_VERSION,
    build_capability_operationalization_decisions,
)
from app.services.research_repository import PostgresResearchRepository


async def run(*, dry_run: bool = False) -> dict:
    settings = get_settings()
    repository = PostgresResearchRepository(
        database_url=settings.database_url
    )
    rows = await repository.list_capability_gap_observation_rows()
    decisions = build_capability_operationalization_decisions(rows)

    if decisions and not dry_run:
        await repository.save_capability_operationalization_decisions(
            decisions=decisions
        )

    dispositions = Counter(
        str(item.get("build_disposition") or "unknown")
        for item in decisions
    )
    actions = Counter(
        str(item.get("next_action") or "unknown")
        for item in decisions
    )
    dependencies = Counter(
        str(item.get("dependency_class") or "unknown")
        for item in decisions
    )

    return {
        "policy_version": (
            CAPABILITY_OPERATIONALIZATION_POLICY_VERSION
        ),
        "dry_run": dry_run,
        "observed_gap_rows": len(rows),
        "decisions": len(decisions),
        "auto_build_eligible": sum(
            bool(item.get("auto_build_eligible"))
            for item in decisions
        ),
        "operator_required": sum(
            bool(item.get("operator_required"))
            for item in decisions
        ),
        "dispositions": dict(sorted(dispositions.items())),
        "next_actions": dict(sorted(actions.items())),
        "dependency_classes": dict(sorted(dependencies.items())),
        "authority": {
            "policy_decision_generation": True,
            "proposal_generation": False,
            "capability_building": False,
            "strategy_mutation": False,
            "risk_guard_mutation": False,
            "paper": False,
            "live": False,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Classify current capability gaps through the B1 "
            "operationalization policy without building capabilities."
        )
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Generate policy decisions without persisting them.",
    )
    args = parser.parse_args()
    print(
        json.dumps(
            asyncio.run(run(dry_run=args.dry_run)),
            indent=2,
            sort_keys=True,
            default=str,
        )
    )


if __name__ == "__main__":
    main()
