from __future__ import annotations

import argparse
import asyncio
import json

from app.config import get_settings
from app.services.capability_approval import (
    approve_capability_approval_request,
    reject_capability_approval_request,
)
from app.services.research_repository import PostgresResearchRepository


async def run(args: argparse.Namespace) -> dict:
    settings = get_settings()
    repository = PostgresResearchRepository(
        database_url=settings.database_url
    )
    request = await repository.get_capability_approval_request(
        request_fingerprint=args.request_fingerprint
    )
    if request is None:
        raise SystemExit(
            "Unknown capability approval request fingerprint"
        )

    if args.approve:
        reviewed = approve_capability_approval_request(
            request=request,
            approved_request_fingerprint=args.request_fingerprint,
            operator=args.operator,
        )
    else:
        reviewed = reject_capability_approval_request(
            request=request,
            rejected_request_fingerprint=args.request_fingerprint,
            operator=args.operator,
            reason=args.reason,
        )

    persisted = await repository.apply_capability_approval_review(
        reviewed=reviewed
    )
    return {
        "request_fingerprint": persisted["request_fingerprint"],
        "decision_fingerprint": persisted["decision_fingerprint"],
        "candidate_id": str(persisted["candidate_id"]),
        "feature_key": persisted["normalized_feature_key"],
        "status": persisted["status"],
        "requested_action": persisted["requested_action"],
        "next_stage_authorized": bool(
            persisted["next_stage_authorized"]
        ),
        "generator_eligible": bool(
            persisted["generator_eligible"]
        ),
        "capability_building": False,
        "paper": False,
        "live": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Explicitly approve or reject one B2 operator-gated "
            "capability request by exact request fingerprint."
        )
    )
    parser.add_argument(
        "--request-fingerprint",
        required=True,
    )
    parser.add_argument(
        "--operator",
        required=True,
        help="Auditable operator identity/name.",
    )
    decision = parser.add_mutually_exclusive_group(required=True)
    decision.add_argument(
        "--approve",
        action="store_true",
    )
    decision.add_argument(
        "--reject",
        action="store_true",
    )
    parser.add_argument(
        "--reason",
        default="",
        help="Required when rejecting.",
    )
    args = parser.parse_args()

    if args.reject and not str(args.reason or "").strip():
        parser.error("--reason is required with --reject")

    print(
        json.dumps(
            asyncio.run(run(args)),
            indent=2,
            sort_keys=True,
            default=str,
        )
    )


if __name__ == "__main__":
    main()
