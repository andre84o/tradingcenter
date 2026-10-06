from __future__ import annotations

import argparse
import asyncio
import json

from app.config import get_settings
from app.services.knowledge_forward_repository import (
    PostgresKnowledgeForwardRepository,
)
from app.services.knowledge_paper_trades import (
    PROJECTOR_NAME,
    PROJECTOR_VERSION,
    SOURCE_KIND,
    build_paper_trade_items,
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

    rows = await forward.get_paper_trade_outcomes(
        lineage=args.lineage,
        symbol=args.symbol,
    )
    if not rows:
        raise SystemExit(
            "No PAPER trade learning outcomes found for "
            f"lineage={args.lineage!r} symbol={args.symbol!r}"
        )

    (
        source_id,
        source_fingerprint,
        run_key,
        items,
    ) = build_paper_trade_items(
        lineage=args.lineage,
        symbol=args.symbol,
        rows=rows,
    )
    persisted = await knowledge.project_snapshot_items(
        run_key=run_key,
        projector_name=PROJECTOR_NAME,
        projector_version=PROJECTOR_VERSION,
        source_kind=SOURCE_KIND,
        source_id=source_id,
        source_fingerprint=source_fingerprint,
        items=items,
    )

    return {
        "projector": f"{PROJECTOR_NAME}:{PROJECTOR_VERSION}",
        "source_kind": SOURCE_KIND,
        "source_id": source_id,
        "lineage": args.lineage,
        "symbol": args.symbol,
        "trade_count": len(rows),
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
            "Project one lineage+symbol PAPER trade snapshot "
            "into Knowledge Bank."
        )
    )
    parser.add_argument("--lineage", required=True)
    parser.add_argument("--symbol", required=True)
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
