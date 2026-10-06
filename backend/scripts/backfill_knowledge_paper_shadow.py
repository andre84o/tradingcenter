from __future__ import annotations

import argparse
import asyncio
import json

from app.config import get_settings
from app.services.knowledge_forward_repository import (
    PostgresKnowledgeForwardRepository,
)
from app.services.knowledge_paper_shadow import (
    PROJECTOR_NAME,
    PROJECTOR_VERSION,
    SOURCE_KIND,
    build_shadow_result_items,
)
from app.services.knowledge_repository import (
    PostgresKnowledgeRepository,
)


async def run(args: argparse.Namespace) -> dict:
    settings = get_settings()
    forward = PostgresKnowledgeForwardRepository(
        database_url=settings.database_url
    )
    knowledge = PostgresKnowledgeRepository(
        database_url=settings.database_url
    )

    result = await forward.get_shadow_result(
        result_id=args.result_id
    )
    if result is None:
        raise SystemExit(
            f"PAPER Shadow result not found: {args.result_id}"
        )

    source_fingerprint, run_key, items = (
        build_shadow_result_items(result=result)
    )
    persisted = await knowledge.project_items(
        run_key=run_key,
        projector_name=PROJECTOR_NAME,
        projector_version=PROJECTOR_VERSION,
        source_kind=SOURCE_KIND,
        source_id=str(result["id"]),
        source_fingerprint=source_fingerprint,
        items=items,
    )

    return {
        "projector": f"{PROJECTOR_NAME}:{PROJECTOR_VERSION}",
        "source_kind": SOURCE_KIND,
        "paper_shadow_result_id": int(result["id"]),
        "paper_shadow_run_id": str(
            result["paper_shadow_run_id"]
        ),
        "knowledge_item_count": len(items),
        **persisted,
        "authority": {
            "paper_mutation_allowed": False,
            "risk_guard_mutation_allowed": False,
            "promotion_allowed": False,
            "live_execution_allowed": False,
        },
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Project one persisted PAPER Shadow result into "
            "Knowledge Bank without recomputing Shadow."
        )
    )
    parser.add_argument(
        "--result-id",
        required=True,
        type=int,
    )
    return parser.parse_args()


def main() -> None:
    print(
        json.dumps(
            asyncio.run(run(parse_args())),
            indent=2,
            sort_keys=True,
            default=str,
        )
    )


if __name__ == "__main__":
    main()
