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
from app.services.research_candidate_counterfactual_review import (
    ANALYZER_VERSION,
    build_counterfactual_result_review,
)
from app.services.research_candidate_entry_counterfactual import (
    run_research_candidate_entry_counterfactual,
)
from app.services.research_repository import (
    PostgresResearchRepository,
)


def _write_output(
    payload: dict,
    output: str | None,
) -> None:
    if not output:
        return
    Path(output).write_text(
        json.dumps(
            payload,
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
    counterfactual = (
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
    review = build_counterfactual_result_review(
        source_result=counterfactual
    )
    payload = {
        "counterfactual": counterfactual,
        "review": review,
    }
    _write_output(payload, args.output)
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Review the frozen 0.10% resistance-room "
            "counterfactual separately by BTC/ETH and "
            "walk-forward window."
        )
    )
    parser.add_argument(
        "--candidate-id",
        required=True,
    )
    parser.add_argument("--output")
    args = parser.parse_args()

    payload = asyncio.run(run(args))
    review = payload["review"]
    aggregate = review["aggregate"]

    print(
        "=== RESEARCH CANDIDATE "
        "COUNTERFACTUAL RESULT REVIEW V1 ==="
    )
    print(
        f"analyzer_version={ANALYZER_VERSION}"
    )
    print(
        f"candidate_id={review['candidate_id']}"
    )
    print(
        "review_threshold_pct="
        f"{review['review_threshold_pct']}"
    )
    print(
        "aggregate_status="
        f"{aggregate['rule_evidence_status']}"
    )
    print(
        "aggregate_tradeoff_edge="
        f"{aggregate['tradeoff_edge']}"
    )
    print(
        "cross_symbol_status="
        f"{review['cross_symbol_summary']['status']}"
    )
    for row in review["per_symbol"]:
        print(
            "symbol="
            f"{row['symbol']} "
            f"status={row['rule_evidence_status']} "
            f"trades={row['evaluated_entries']} "
            f"blocked_losers={row['blocked_losers']} "
            f"blocked_winners={row['blocked_winners']} "
            f"tradeoff_edge={row['tradeoff_edge']} "
            "counterfactual_delta_sum="
            f"{row['counterfactual_delta_sum_pct_points']}"
        )

    window_summary = review["window_summary"]
    print(
        "window_status="
        f"{window_summary['status']}"
    )
    print(
        "windows="
        f"{window_summary['window_groups']} "
        "evaluable="
        f"{window_summary['evaluable_windows']} "
        "beneficial="
        f"{window_summary['beneficial_windows']} "
        "not_beneficial="
        f"{window_summary['not_beneficial_windows']} "
        "insufficient="
        f"{window_summary['insufficient_windows']}"
    )
    print(
        "top_1_positive_window_share="
        f"{window_summary['top_1_positive_window_share']}"
    )
    print(
        "top_3_positive_window_share="
        f"{window_summary['top_3_positive_window_share']}"
    )
    for row in review["per_window"]:
        print(
            "window="
            f"{row['symbol']}:{row['window_index']} "
            f"status={row['rule_evidence_status']} "
            f"trades={row['evaluated_entries']} "
            f"blocked_losers={row['blocked_losers']} "
            f"blocked_winners={row['blocked_winners']} "
            f"tradeoff_edge={row['tradeoff_edge']} "
            "counterfactual_delta_sum="
            f"{row['counterfactual_delta_sum_pct_points']}"
        )

    print(
        "integrity_checks="
        f"{review['integrity_checks']['status']}"
    )
    print(
        f"review_status={review['review_status']}"
    )
    print(
        f"next_stage={review['next_stage']}"
    )


if __name__ == "__main__":
    main()
