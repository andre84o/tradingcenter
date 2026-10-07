from __future__ import annotations

from typing import Any


DECISION_PROVENANCE_VERSION = "decision-provenance-read-model-v1"


def build_decision_provenance(
    *,
    decision: dict[str, Any],
    intelligence_outputs: list[dict[str, Any]],
    risk_evaluation: dict[str, Any] | None,
    trades: list[dict[str, Any]],
    outcomes: list[dict[str, Any]],
    knowledge_items: list[dict[str, Any]],
    knowledge_relations: list[dict[str, Any]],
    experiment_exposures: list[dict[str, Any]],
) -> dict[str, Any]:
    strategy_version_id = decision.get("strategy_version_id")
    source_analysis_id = decision.get(
        "source_learning_analysis_run_id"
    )
    knowledge_semantics = (
        "strategy_provenance"
        if source_analysis_id and knowledge_items
        else "not_recorded_for_runtime_decision"
    )

    return {
        "provenance_version": DECISION_PROVENANCE_VERSION,
        "strategy_provenance": {
            "strategy_version": {
                "id": strategy_version_id,
                "version": decision.get("strategy_version"),
                "strategy_type": decision.get("strategy_type"),
                "source_candidate_id": decision.get(
                    "source_candidate_id"
                ),
                "source_learning_analysis_run_id": (
                    source_analysis_id
                ),
                "provenance": decision.get(
                    "strategy_version_provenance"
                )
                or {},
            }
            if strategy_version_id
            else None,
            "knowledge_usage_semantics": knowledge_semantics,
            "knowledge_items": knowledge_items,
            "knowledge_relations": knowledge_relations,
        },
        "runtime_intelligence": {
            "run": {
                "id": decision.get("intelligence_run_id"),
                "status": decision.get("intelligence_status"),
                "started_at": decision.get(
                    "intelligence_started_at"
                ),
                "completed_at": decision.get(
                    "intelligence_completed_at"
                ),
                "total_ai_cost_usd": decision.get(
                    "intelligence_total_ai_cost_usd"
                ),
            }
            if decision.get("intelligence_run_id")
            else None,
            "outputs": intelligence_outputs,
        },
        "decision": {
            "id": decision.get("id"),
            "agent_id": decision.get("agent_id"),
            "agent_number": decision.get("agent_number"),
            "lineage": decision.get("lineage"),
            "symbol": decision.get("symbol"),
            "action": decision.get("action"),
            "confidence": decision.get("confidence"),
            "strategy_score": decision.get("strategy_score"),
            "rationale_summary": decision.get(
                "rationale_summary"
            ),
            "market_snapshot": decision.get("market_snapshot")
            or {},
            "strategy_snapshot": decision.get(
                "strategy_snapshot"
            )
            or {},
            "genome_fingerprint": decision.get(
                "genome_fingerprint"
            ),
            "created_at": decision.get("created_at"),
        },
        "risk": risk_evaluation,
        "trades": trades,
        "outcomes": outcomes,
        "paper_experiments": experiment_exposures,
        "integrity": {
            "knowledge_runtime_consumption_proven": False,
            "knowledge_strategy_provenance_proven": (
                knowledge_semantics == "strategy_provenance"
            ),
            "runtime_intelligence_linked": bool(
                decision.get("intelligence_run_id")
            ),
            "risk_evaluation_linked": risk_evaluation is not None,
            "trade_linked": bool(trades),
            "outcome_linked": bool(outcomes),
            "experiment_exposure_linked": bool(
                experiment_exposures
            ),
        },
    }
