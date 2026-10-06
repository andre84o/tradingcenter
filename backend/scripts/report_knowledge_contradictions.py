from __future__ import annotations

import argparse
import asyncio
import json

from app.config import get_settings
from app.services.knowledge_contradiction import (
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
    scan_truncated = len(items) >= args.limit

    relations_by_fingerprint: dict[str, dict] = {}
    blocked: list[dict] = []
    direct_evidence_count = 0

    for item in items:
        result = await detect_contradictions_for_item(
            repository=repository,
            anchor_item=item,
            candidate_limit=args.candidate_limit,
            persist=False,
        )
        direct_evidence_count += int(
            result.get(
                "considered_direct_evidence_count"
            )
            or 0
        )
        if result.get("status") != "COMPLETE":
            blocked.append(
                {
                    "knowledge_item_id": str(
                        item.get("id") or ""
                    ),
                    "status": result.get("status"),
                }
            )
            continue

        for relation in result.get("relations") or []:
            fingerprint = str(
                relation.get("relation_fingerprint") or ""
            )
            if fingerprint:
                relations_by_fingerprint[
                    fingerprint
                ] = relation

    relations = [
        relations_by_fingerprint[key]
        for key in sorted(relations_by_fingerprint)
    ]
    scan_complete = not scan_truncated and not blocked

    persistence = {
        "requested": bool(args.persist),
        "inserted_count": 0,
        "existing_count": 0,
    }
    if args.persist and scan_complete and relations:
        persistence.update(
            await repository.append_relations(
                relations=relations
            )
        )

    return {
        "detector_version": CONTRADICTION_DETECTOR_VERSION,
        "knowledge_item_count": len(items),
        "scan_limit": args.limit,
        "scan_truncated": scan_truncated,
        "candidate_limit": args.candidate_limit,
        "scan_complete": scan_complete,
        "blocked_count": len(blocked),
        "blocked": blocked,
        "considered_direct_evidence_count": (
            direct_evidence_count
        ),
        "contradiction_count": len(relations),
        "relations": relations,
        "persistence": persistence,
        "authority": {
            "candidate_creation": False,
            "automatic_test_start": False,
            "paper_mutation": False,
            "promotion": False,
            "live_execution": False,
        },
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Audit current Knowledge Bank items for deterministic "
            "C3 contradictions."
        )
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=10000,
    )
    parser.add_argument(
        "--candidate-limit",
        type=int,
        default=500,
    )
    parser.add_argument(
        "--persist",
        action="store_true",
        help=(
            "Persist canonical CONTRADICTS relations only when the "
            "entire bounded scan completes."
        ),
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.limit < 1:
        raise SystemExit("--limit must be at least 1")
    if args.candidate_limit < 1:
        raise SystemExit("--candidate-limit must be at least 1")

    result = asyncio.run(run(args))
    print(
        json.dumps(
            result,
            indent=2,
            sort_keys=True,
            default=str,
        )
    )
    if not result["scan_complete"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
