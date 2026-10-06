from __future__ import annotations

import argparse
import asyncio
import json

from app.config import get_settings
from app.services.capability_requirements import (
    build_observation_exit_report,
)
from app.services.research_repository import (
    PostgresResearchRepository,
)


async def run(*, human_audit_passed: bool) -> dict:
    settings = get_settings()
    repository = PostgresResearchRepository(
        database_url=settings.database_url
    )
    rows = await repository.list_capability_gap_observation_rows()
    return build_observation_exit_report(
        rows,
        human_audit_passed=human_audit_passed,
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Report Capability Gap observation-phase exit criteria."
        )
    )
    parser.add_argument(
        "--human-audit-passed",
        action="store_true",
        help=(
            "Mark the separate 20-item human audit as passed. "
            "Without this flag the observation phase cannot complete."
        ),
    )
    args = parser.parse_args()
    result = asyncio.run(
        run(
            human_audit_passed=args.human_audit_passed,
        )
    )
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
