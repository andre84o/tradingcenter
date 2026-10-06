from __future__ import annotations

from typing import Any

from app.services.closed_learning_loop import (
    process_projection_for_closed_learning_loop,
)
from app.services.knowledge_paper_trades import (
    PROJECTOR_NAME,
    PROJECTOR_VERSION,
    SOURCE_KIND,
    build_paper_trade_items,
)


async def project_paper_trade_snapshot_knowledge(
    *,
    forward_repository: Any,
    knowledge_repository: Any,
    lineage: str,
    symbol: str,
    queue_evolution: bool = False,
) -> dict[str, Any]:
    normalized_lineage = str(lineage or "").strip()
    normalized_symbol = str(symbol or "").strip()
    if not normalized_lineage or not normalized_symbol:
        raise ValueError(
            "PAPER trade knowledge projection requires lineage and symbol"
        )

    rows = await forward_repository.get_paper_trade_outcomes(
        lineage=normalized_lineage,
        symbol=normalized_symbol,
    )
    if not rows:
        raise ValueError(
            "No PAPER trade learning outcomes found for "
            f"lineage={normalized_lineage!r} "
            f"symbol={normalized_symbol!r}"
        )

    (
        source_id,
        source_fingerprint,
        run_key,
        items,
    ) = build_paper_trade_items(
        lineage=normalized_lineage,
        symbol=normalized_symbol,
        rows=rows,
    )
    persisted = await knowledge_repository.project_snapshot_items(
        run_key=run_key,
        projector_name=PROJECTOR_NAME,
        projector_version=PROJECTOR_VERSION,
        source_kind=SOURCE_KIND,
        source_id=source_id,
        source_fingerprint=source_fingerprint,
        items=items,
    )

    closed_loop = None
    closed_loop_error = None
    try:
        closed_loop = await process_projection_for_closed_learning_loop(
            repository=knowledge_repository,
            projection_run_id=str(persisted["projection_run_id"]),
            queue_evolution=(
                queue_evolution
                and not bool(persisted.get("reused"))
            ),
        )
    except Exception as exc:
        closed_loop_error = f"{type(exc).__name__}: {exc}"

    return {
        "projector": f"{PROJECTOR_NAME}:{PROJECTOR_VERSION}",
        "source_kind": SOURCE_KIND,
        "source_id": source_id,
        "lineage": normalized_lineage,
        "symbol": normalized_symbol,
        "trade_count": len(rows),
        "knowledge_item_count": len(items),
        "closed_learning_loop": closed_loop,
        "closed_learning_loop_error": closed_loop_error,
        **persisted,
        "authority": {
            "candidate_creation": False,
            "automatic_test_start": False,
            "paper": False,
            "risk_guard": False,
            "promotion": False,
            "live": False,
        },
    }


__all__ = ["project_paper_trade_snapshot_knowledge"]
