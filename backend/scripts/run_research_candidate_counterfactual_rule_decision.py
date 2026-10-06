from __future__ import annotations

import argparse
import asyncio
from uuid import UUID

from app.config import get_settings
from app.services.script_output import write_sorted_json_output
from app.services.knowledge_counterfactual_rule_projection import (
    project_persisted_counterfactual_rule_decision_knowledge,
)
from app.services.knowledge_repository import (
    PostgresKnowledgeRepository,
)
from app.services.repository_factory import (
    create_backtest_repository,
)
from app.services.research_candidate_counterfactual_review import (
    build_counterfactual_result_review,
)
from app.services.research_candidate_counterfactual_rule_decision import (
    ANALYZER_VERSION,
    build_counterfactual_rule_decision,
)
from app.services.research_candidate_entry_counterfactual import (
    run_research_candidate_entry_counterfactual,
)
from app.services.research_repository import (
    PostgresResearchRepository,
)


DECISION_SUMMARY_KEY = (
    "counterfactual_rule_decision_v1"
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
    if str(candidate.get("status") or "") != "rejected":
        raise SystemExit(
            "Counterfactual rule decision requires an "
            "already-rejected Research candidate"
        )

    validation = (
        candidate.get("validation_summary")
        if isinstance(
            candidate.get("validation_summary"),
            dict,
        )
        else {}
    )
    checkpointing = (
        validation.get("checkpointing")
        if isinstance(
            validation.get("checkpointing"),
            dict,
        )
        else {}
    )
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
    decision = build_counterfactual_rule_decision(
        review=review
    )

    updated_validation = dict(validation)
    updated_validation[DECISION_SUMMARY_KEY] = decision

    await repository.update_strategy_candidate_validation(
        candidate_id=candidate_id,
        status="rejected",
        validation_summary=updated_validation,
    )

    knowledge_projection: dict
    try:
        projected = (
            await project_persisted_counterfactual_rule_decision_knowledge(
                research_repository=repository,
                knowledge_repository=PostgresKnowledgeRepository(
                    database_url=settings.database_url
                ),
                candidate_id=candidate_id,
            )
        )
        knowledge_projection = {
            "status": "projected",
            **projected,
        }
        print(
            "counterfactual_rule_knowledge_projected "
            f"candidate_id={candidate_id} "
            f"items={projected['knowledge_item_count']} "
            f"projection_run_id="
            f"{projected['projection_run_id']} "
            f"reused={bool(projected.get('reused'))} "
            "automatic_hypothesis_creation=false "
            "automatic_test_start=false "
            "execution_authority=false",
            flush=True,
        )
    except Exception as exc:
        knowledge_projection = {
            "status": "error",
            "error_type": type(exc).__name__,
            "message": str(exc),
            "decision_preserved": True,
            "repair_path": (
                "backfill_knowledge_counterfactual_rule_decision"
            ),
        }
        print(
            "counterfactual_rule_knowledge_error "
            f"candidate_id={candidate_id} "
            f"error={type(exc).__name__}: {exc} "
            "decision_preserved=true "
            "repair_path="
            "backfill_knowledge_counterfactual_rule_decision "
            "execution_authority=false",
            flush=True,
        )

    payload = {
        "decision": decision,
        "persisted": {
            "candidate_id": str(candidate_id),
            "candidate_status": "rejected",
            "validation_summary_key": (
                DECISION_SUMMARY_KEY
            ),
        },
        "knowledge_projection": knowledge_projection,
    }
    write_sorted_json_output(payload, args.output)
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Recompute the frozen 0.10% resistance-room "
            "review, make the fail-closed global BTC+ETH "
            "rule decision, and persist only that Research "
            "decision into the rejected candidate metadata."
        )
    )
    parser.add_argument(
        "--candidate-id",
        required=True,
    )
    parser.add_argument("--output")
    args = parser.parse_args()

    payload = asyncio.run(run(args))
    decision = payload["decision"]
    evidence = decision["evidence_snapshot"]

    print(
        "=== RESEARCH CANDIDATE "
        "COUNTERFACTUAL RULE DECISION V1 ==="
    )
    print(
        f"analyzer_version={ANALYZER_VERSION}"
    )
    print(
        f"candidate_id={decision['candidate_id']}"
    )
    print(
        f"scope={decision['scope']}"
    )
    print(
        f"rule_family={decision['rule_family']}"
    )
    print(
        f"threshold_pct={decision['threshold_pct']}"
    )
    print(
        "final_rule_evidence_status="
        f"{decision['final_rule_evidence_status']}"
    )
    print(
        f"disposition={decision['disposition']}"
    )
    print(
        f"reasons={decision['reasons']}"
    )
    print(
        "cross_symbol_status="
        f"{evidence['cross_symbol_status']}"
    )
    print(
        "beneficial_symbols="
        f"{evidence['beneficial_symbols']}"
    )
    print(
        "not_beneficial_symbols="
        f"{evidence['not_beneficial_symbols']}"
    )
    print(
        f"window_status={evidence['window_status']}"
    )
    print(
        "windows="
        f"{evidence['window_groups']} "
        "beneficial="
        f"{evidence['beneficial_windows']} "
        "not_beneficial="
        f"{evidence['not_beneficial_windows']} "
        "insufficient="
        f"{evidence['insufficient_windows']}"
    )
    print(
        "candidate_status_after_decision="
        f"{decision['candidate_status_after_decision']}"
    )
    print(
        "eth_symbol_specific_signal_observed="
        f"{decision['eth_symbol_specific_signal_observed']}"
    )
    print(
        "eth_symbol_specific_candidate_created="
        f"{decision['eth_symbol_specific_candidate_created']}"
    )
    print(
        f"next_stage={decision['next_stage']}"
    )
    print("persisted=true")


if __name__ == "__main__":
    main()
