from __future__ import annotations

import argparse
import asyncio
from collections import Counter
import json

from app.config import get_settings
from app.services.capability_approval import (
    CAPABILITY_APPROVAL_GATE_VERSION,
    build_capability_approval_requests,
)
from app.services.capability_operationalization import (
    CAPABILITY_OPERATIONALIZATION_POLICY_VERSION,
)
from app.services.research_repository import PostgresResearchRepository


async def run(*, dry_run: bool = False) -> dict:
    settings = get_settings()
    repository = PostgresResearchRepository(
        database_url=settings.database_url
    )
    decisions = (
        await repository.list_capability_operationalization_decisions(
            policy_version=(
                CAPABILITY_OPERATIONALIZATION_POLICY_VERSION
            )
        )
    )
    requests = build_capability_approval_requests(decisions)

    if requests and not dry_run:
        await repository.save_capability_approval_requests(
            requests=requests
        )

    statuses = Counter(
        str(item.get("status") or "unknown")
        for item in requests
    )
    modes = Counter(
        str(item.get("approval_mode") or "unknown")
        for item in requests
    )
    actions = Counter(
        str(item.get("requested_action") or "unknown")
        for item in requests
    )

    return {
        "gate_version": CAPABILITY_APPROVAL_GATE_VERSION,
        "dry_run": dry_run,
        "operationalization_decisions": len(decisions),
        "approval_gate_records": len(requests),
        "statuses": dict(sorted(statuses.items())),
        "approval_modes": dict(sorted(modes.items())),
        "requested_actions": dict(sorted(actions.items())),
        "pending_operator_approval": sum(
            str(item.get("status") or "")
            == "PENDING_OPERATOR_APPROVAL"
            for item in requests
        ),
        "generator_eligible": sum(
            bool(item.get("generator_eligible"))
            for item in requests
        ),
        "authority": {
            "approval_request_generation": True,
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
            "Run B2 Capability Approval Gate over current B1 "
            "operationalization decisions without building capabilities."
        )
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Evaluate the gate without persisting requests/events.",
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
