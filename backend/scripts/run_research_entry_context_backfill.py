import argparse
import asyncio
import json
from decimal import Decimal
from uuid import UUID

from app.config import get_settings
from app.services.repository_factory import create_backtest_repository
from app.services.research_entry_context_backfill import (
    build_research_entry_context_backfill,
)
from app.services.research_repository import (
    PostgresResearchRepository,
)


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Reconstruct point-in-time entry context for a rejected "
            "Research candidate without rerunning walk-forward."
        )
    )
    parser.add_argument("--candidate-id", required=True)
    args = parser.parse_args()

    settings = get_settings()
    candidate_id = UUID(args.candidate_id)
    repository = PostgresResearchRepository(
        database_url=settings.database_url
    )
    candidate = await repository.get_strategy_candidate(
        candidate_id=candidate_id
    )
    if candidate is None:
        raise SystemExit(
            f"Unknown strategy candidate: {candidate_id}"
        )

    validation = candidate.get("validation_summary") or {}
    checkpointing = validation.get("checkpointing") or {}
    fingerprint = str(
        checkpointing.get("fingerprint") or ""
    )
    if not fingerprint:
        raise SystemExit(
            "Candidate has no validation checkpoint fingerprint"
        )

    checkpoints = await repository.get_validation_checkpoints(
        candidate_id=candidate_id,
        validation_fingerprint=fingerprint,
    )
    result = await build_research_entry_context_backfill(
        candidate=candidate,
        checkpoint_rows=checkpoints,
        backtest_repository=create_backtest_repository(
            settings
        ),
        exchange=settings.market_data_provider.lower(),
        history_candles=settings.quant_history_candles,
        min_candles=settings.quant_min_candles,
        fee_bps=settings.paper_fee_bps,
        slippage_bps=settings.paper_slippage_bps,
        minimum_family_coverage=Decimal(
            str(
                settings
                .research_entry_backfill_min_family_coverage
            )
        ),
    )
    run_id = await repository.save_entry_context_backfill(
        result=result
    )
    print(
        json.dumps(
            {
                "backfill_run_id": str(run_id),
                "candidate_id": str(candidate_id),
                "validation_fingerprint": fingerprint,
                "input_fingerprint": result["run"][
                    "input_fingerprint"
                ],
                "summary": result["summary"],
                "paper_execution_authority": False,
                "live_execution_authority": False,
            },
            indent=2,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
