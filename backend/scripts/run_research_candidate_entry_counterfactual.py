from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from uuid import UUID

from app.config import get_settings
from app.services.repository_factory import (
    create_backtest_repository,
)
from app.services.research_candidate_entry_counterfactual import (
    ANALYZER_VERSION,
    run_research_candidate_entry_counterfactual,
)
from app.services.research_repository import (
    PostgresResearchRepository,
)


def _write_output(
    result: dict,
    output: str | None,
) -> None:
    if not output:
        return
    Path(output).write_text(
        json.dumps(
            result,
            indent=2,
            sort_keys=True,
            default=str,
        )
        + "\n",
        encoding="utf-8",
    )


async def run(
    args: argparse.Namespace,
) -> dict:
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

    validation = candidate.get(
        "validation_summary"
    ) or {}
    checkpointing = validation.get(
        "checkpointing"
    ) or {}
    fingerprint = str(
        checkpointing.get("fingerprint") or ""
    )
    if not fingerprint:
        raise SystemExit(
            "Candidate has no validation "
            "checkpoint fingerprint"
        )

    ranking = (
        await repository
        .get_entry_failure_hypothesis_ranking(
            candidate_id=candidate_id
        )
    )
    if ranking is None:
        raise SystemExit(
            "Candidate has no completed Entry "
            "Failure Hypothesis Ranking"
        )

    checkpoints = (
        await repository.get_validation_checkpoints(
            candidate_id=candidate_id,
            validation_fingerprint=fingerprint,
        )
    )
    result = (
        await run_research_candidate_entry_counterfactual(
            candidate=candidate,
            checkpoint_rows=checkpoints,
            ranking=ranking,
            backtest_repository=(
                create_backtest_repository(settings)
            ),
            exchange=(
                settings.market_data_provider.lower()
            ),
            history_candles=(
                settings.quant_history_candles
            ),
            min_candles=settings.quant_min_candles,
            fee_bps=settings.paper_fee_bps,
            slippage_bps=settings.paper_slippage_bps,
        )
    )
    _write_output(result, args.output)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Evaluate the rank-1 Research candidate "
            "resistance-room hypothesis against all "
            "comparable validation trades."
        )
    )
    parser.add_argument(
        "--candidate-id",
        required=True,
    )
    parser.add_argument("--output")
    args = parser.parse_args()

    result = asyncio.run(run(args))
    print(
        "=== RESEARCH CANDIDATE ENTRY "
        "COUNTERFACTUAL V1 ==="
    )
    print(
        f"analyzer_version={ANALYZER_VERSION}"
    )
    print(
        f"candidate_id={result['candidate_id']}"
    )
    print(
        f"ranking_run_id={result['ranking_run_id']}"
    )
    print(
        f"rule_family={result['rule_family']}"
    )
    print(
        f"sample_size={result['sample_size']}"
    )
    print(
        f"winner_count={result['winner_count']}"
    )
    print(
        f"loser_count={result['loser_count']}"
    )
    print(
        "context_coverage_rate="
        f"{result['universe']['context_coverage_rate']}"
    )
    for row in result["variants"]:
        print(
            "variant="
            f"{row['variant_id']} "
            f"status={row['rule_evidence_status']} "
            "blocked_losers="
            f"{row['blocked_losers']} "
            "blocked_winners="
            f"{row['blocked_winners']} "
            "loss_avoidance_rate="
            f"{row['loss_avoidance_rate']} "
            "false_positive_block_rate="
            f"{row['false_positive_block_rate']} "
            "mean_accepted="
            f"{row['mean_net_return_accepted']}"
        )
    print(
        "integrity_checks="
        f"{result['integrity_checks']['status']}"
    )
    print(
        f"next_stage={result['next_stage']}"
    )


if __name__ == "__main__":
    main()
