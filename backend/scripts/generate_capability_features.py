from __future__ import annotations

import argparse
import asyncio
from collections import Counter
import json

from app.config import get_settings
from app.services.capability_approval import (
    CAPABILITY_APPROVAL_GATE_VERSION,
)
from app.services.capability_feature_generator import (
    CAPABILITY_FEATURE_GENERATOR_VERSION,
    build_capability_feature_generations,
)
from app.services.research_repository import PostgresResearchRepository


async def run(
    *,
    dry_run: bool = False,
    request_fingerprint: str | None = None,
) -> dict:
    settings = get_settings()
    repository = PostgresResearchRepository(
        database_url=settings.database_url
    )
    requests = (
        await repository.list_generator_eligible_capability_approval_requests(
            gate_version=CAPABILITY_APPROVAL_GATE_VERSION
        )
    )
    target = str(request_fingerprint or "").strip()
    if target:
        requests = [
            item
            for item in requests
            if str(item.get("request_fingerprint") or "") == target
        ]
        if not requests:
            raise SystemExit(
                "No generator-eligible B2 request matches fingerprint"
            )

    generations = build_capability_feature_generations(
        requests
    )
    if generations and not dry_run:
        await repository.save_generated_research_features(
            generations=generations
        )

    status_counts = Counter(
        str(item.get("status") or "unknown")
        for item in generations
    )
    return {
        "generator_version": CAPABILITY_FEATURE_GENERATOR_VERSION,
        "dry_run": dry_run,
        "eligible_requests": len(requests),
        "generated_features": len(generations),
        "statuses": dict(sorted(status_counts.items())),
        "feature_keys": sorted(
            str(item.get("feature_key") or "")
            for item in generations
        ),
        "authority": {
            "research_feature_registry_mutation": not dry_run,
            "candidate_mutation": False,
            "strategy_mutation": False,
            "automatic_validation": False,
            "risk_guard_mutation": False,
            "paper": False,
            "live": False,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Generate verified research-only feature registry "
            "implementations from B2 AUTO_APPROVED requests."
        )
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Verify and render eligible generations without persistence.",
    )
    parser.add_argument(
        "--request-fingerprint",
        help="Optionally restrict generation to one exact B2 request.",
    )
    args = parser.parse_args()
    print(
        json.dumps(
            asyncio.run(
                run(
                    dry_run=args.dry_run,
                    request_fingerprint=args.request_fingerprint,
                )
            ),
            indent=2,
            sort_keys=True,
            default=str,
        )
    )


if __name__ == "__main__":
    main()
