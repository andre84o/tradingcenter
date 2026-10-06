from __future__ import annotations

import argparse
import asyncio
import json

from app.config import get_settings
from app.services.knowledge_contradiction_detection import (
    CONTRADICTION_DETECTOR_VERSION,
    detect_contradictions_for_item,
)
from app.services.knowledge_repository import (
    PostgresKnowledgeRepository,
)


async def run(args: argparse.Namespace) -> dict:
    settings = get_settings()
    repository = PostgresKnowledgeRepository(
        database_url=settings.database_url
    )
    items = await repository.list_items(
        limit=args.limit,
        include_superseded=False,
    )
    limit_reached = len(items) >= args.limit
    if limit_reached:
        return {
            "detector_version": CONTRADICTION_DETECTOR_VERSION,
            "scan_complete": False,
            "reason_code": "ANCHOR_SCAN_LIMIT_REACHED",
            "anchor_count": len(items),
            "anchor_limit": args.limit,
            "candidate_limit": args.candidate_limit,
            "persist": args.persist,
            "unique_contradiction_count": 0,
            "persisted_count": 0,
            "reused_count": 0,
            "incomplete_anchor_ids": [],
        }

    fingerprints: set[str] = set()
    persisted_count = 0
    reused_count = 0
    incomplete_anchor_ids: list[str] = []

    for item in items:
        result = await detect_contradictions_for_item(
            repository=repository,
            anchor_item=item,
            candidate_limit=args.candidate_limit,
            persist=args.persist,
        )
        if result["scan_complete"] is not True:
            incomplete_anchor_ids.append(
                str(item.get("id") or "")
            )
            continue

        persisted_count += int(
            result["persisted_count"]
        )
        reused_count += int(result["reused_count"])
        for evaluation in result["evaluations"]:
            fingerprint = evaluation.get(
                "relation_fingerprint"
            )
            if (
                evaluation.get("contradiction") is True
                and fingerprint
            ):
                fingerprints.add(str(fingerprint))

    scan_complete = not incomplete_anchor_ids
    return {
        "detector_version": CONTRADICTION_DETECTOR_VERSION,
        "scan_complete": scan_complete,
        "reason_code": (
            "SCAN_COMPLETE"
            if scan_complete
            else "ONE_OR_MORE_ANCHOR_SCANS_INCOMPLETE"
        ),
        "anchor_count": len(items),
        "anchor_limit": args.limit,
        "candidate_limit": args.candidate_limit,
        "persist": args.persist,
        "unique_contradiction_count": len(fingerprints),
        "persisted_count": persisted_count,
        "reused_count": reused_count,
        "incomplete_anchor_ids": sorted(
            value
            for value in incomplete_anchor_ids
            if value
        ),
        "authority": {
            "candidate_creation": False,
            "automatic_test_start": False,
            "paper": False,
            "risk_guard": False,
            "promotion": False,
            "live": False,
        },
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Audit current Knowledge Bank items with "
            "Contradiction Detection v1."
        )
    )
    parser.add_argument("--limit", type=int, default=10000)
    parser.add_argument(
        "--candidate-limit",
        type=int,
        default=500,
    )
    parser.add_argument(
        "--persist",
        action="store_true",
        help="Persist detected CONTRADICTS relations.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.limit < 1:
        raise SystemExit("--limit must be at least 1")
    if args.candidate_limit < 1:
        raise SystemExit(
            "--candidate-limit must be at least 1"
        )

    result = asyncio.run(run(args))
    print(
        json.dumps(
            result,
            indent=2,
            sort_keys=True,
            default=str,
        )
    )
    if result["scan_complete"] is not True:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
