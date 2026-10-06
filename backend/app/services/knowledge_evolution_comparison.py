from __future__ import annotations

from typing import Any

from app.services.closed_learning_loop import (
    process_projection_for_closed_learning_loop,
)
from app.services.knowledge_bank import (
    INSUFFICIENT,
    TESTED_NOT_SUPPORTED,
    TESTED_SUPPORTED,
    canonical_fingerprint,
)


PROJECTOR_NAME = "historical-parent-child-comparison"
PROJECTOR_VERSION = "v1"
SOURCE_KIND = "closed_learning_evolution"


def _scope(test_plan: dict[str, Any]) -> dict[str, Any]:
    historical = (
        test_plan.get("historical_test")
        if isinstance(test_plan.get("historical_test"), dict)
        else {}
    )
    raw = (
        historical.get("scope")
        if isinstance(historical.get("scope"), dict)
        else {}
    )
    return {
        "symbols": sorted(
            {
                str(value).strip().upper()
                for value in (raw.get("symbols") or [])
                if str(value or "").strip()
            }
        ),
        "timeframes": sorted(
            {
                str(value).strip().lower()
                for value in (raw.get("timeframes") or [])
                if str(value or "").strip()
            }
        ),
        "regimes": sorted(
            {
                str(value).strip().lower()
                for value in (raw.get("regimes") or [])
                if str(value or "").strip()
            }
        ),
        "lineage": (
            str(raw.get("lineage") or "").strip() or None
        ),
        "strategy_version": (
            str(raw.get("strategy_version") or "").strip() or None
        ),
    }


def _evidence(
    comparison: dict[str, Any],
) -> tuple[str, str, str]:
    classification = str(
        comparison.get("classification") or ""
    ).strip()
    if classification == "SUCCESS":
        return TESTED_SUPPORTED, "positive", "medium"
    if classification == "FAILED_SUCCESS_CRITERIA":
        return TESTED_NOT_SUPPORTED, "negative", "medium"
    return INSUFFICIENT, "unknown", "insufficient"


def build_evolution_comparison_items(
    *,
    evolution_run: dict[str, Any],
    test_plan: dict[str, Any],
    parent_binding: dict[str, Any],
    child_candidate: dict[str, Any],
    execution_report: dict[str, Any],
    comparison: dict[str, Any],
) -> tuple[str, str, list[dict[str, Any]]]:
    source_id = str(evolution_run.get("id") or "").strip()
    if not source_id:
        raise ValueError("closed learning evolution run id is required")

    source_fingerprint = canonical_fingerprint(
        {
            "trigger_fingerprint": evolution_run.get(
                "trigger_fingerprint"
            ),
            "plan_fingerprint": test_plan.get(
                "plan_fingerprint"
            ),
            "parent_binding_fingerprint": parent_binding.get(
                "parent_binding_fingerprint"
            ),
            "child_candidate_fingerprint": child_candidate.get(
                "child_candidate_fingerprint"
            ),
            "execution_report_fingerprint": execution_report.get(
                "execution_report_fingerprint"
            ),
            "comparison_fingerprint": comparison.get(
                "comparison_fingerprint"
            ),
        }
    )
    run_key = canonical_fingerprint(
        {
            "projector_name": PROJECTOR_NAME,
            "projector_version": PROJECTOR_VERSION,
            "source_kind": SOURCE_KIND,
            "source_id": source_id,
            "source_fingerprint": source_fingerprint,
        }
    )

    parent = (
        parent_binding.get("parent")
        if isinstance(parent_binding.get("parent"), dict)
        else {}
    )
    lineage = str(parent.get("lineage") or "").strip()
    if not lineage:
        raise ValueError("E4 knowledge requires parent lineage")

    scope = _scope(test_plan)
    scope["lineage"] = lineage
    scope["strategy_version"] = (
        str(parent.get("strategy_version") or "").strip()
        or scope.get("strategy_version")
    )

    mutation = (
        test_plan.get("mutation_contract")
        if isinstance(test_plan.get("mutation_contract"), dict)
        else {}
    )
    rule_subject_key = str(
        mutation.get("rule_subject_key") or ""
    ).strip()
    if not rule_subject_key:
        raise ValueError(
            "E4 knowledge requires the frozen mutation subject"
        )

    state, direction, quality = _evidence(comparison)
    subject = {
        "kind": "strategy",
        "lineage": lineage,
        "strategy_type": parent.get("strategy_type"),
        "mutation_rule_subject_key": rule_subject_key,
    }
    claim = {
        "predicate": "historical_parent_child_comparison",
        "classification": comparison.get("classification"),
        "decision": comparison.get("decision"),
        "rule_subject_key": rule_subject_key,
        "tested_effect_direction": mutation.get(
            "effect_direction"
        ),
    }
    claim_fingerprint = canonical_fingerprint(
        {
            "subject": subject,
            "claim": claim,
            "scope": scope,
        }
    )

    protocols = (
        test_plan.get("historical_test", {}).get(
            "validation_protocols"
        )
        if isinstance(test_plan.get("historical_test"), dict)
        else []
    )
    protocols = (
        protocols if isinstance(protocols, list) else []
    )
    starts = [
        row.get("evaluation_start")
        for row in protocols
        if isinstance(row, dict)
        and row.get("evaluation_start") is not None
    ]
    ends = [
        row.get("evaluation_end")
        for row in protocols
        if isinstance(row, dict)
        and row.get("evaluation_end") is not None
    ]

    parent_improvement = (
        comparison.get("parent_improvement")
        if isinstance(comparison.get("parent_improvement"), dict)
        else {}
    )
    sample_size = max(
        int(parent_improvement.get("paired_windows") or 0),
        0,
    )

    item = {
        "knowledge_type": "STRATEGY_HISTORICAL_VALIDATION",
        "subject_key": f"strategy:{lineage}",
        "subject": subject,
        "claim": claim,
        "scope": scope,
        "symbol_scope": scope["symbols"],
        "timeframe_scope": scope["timeframes"],
        "regime_scope": scope["regimes"],
        "lineage": lineage,
        "strategy_version": scope["strategy_version"],
        "strategy_version_id": parent.get(
            "strategy_version_id"
        ),
        "evidence_state": state,
        "evidence_type": "historical_validation",
        "effect_direction": direction,
        "evidence_quality": quality,
        "sample_size": sample_size,
        "metrics": {
            "comparison": comparison,
            "mutation": {
                "rule_subject_key": rule_subject_key,
                "effect_direction": mutation.get(
                    "effect_direction"
                ),
            },
        },
        "evidence_period_start": (
            min(starts, key=str) if starts else None
        ),
        "evidence_period_end": (
            max(ends, key=str) if ends else None
        ),
        "source_kind": SOURCE_KIND,
        "source_id": source_id,
        "source_fingerprint": source_fingerprint,
        "claim_fingerprint": claim_fingerprint,
        "projector_name": PROJECTOR_NAME,
        "projector_version": PROJECTOR_VERSION,
        "provenance": {
            "closed_learning_evolution_run_id": source_id,
            "trigger_fingerprint": evolution_run.get(
                "trigger_fingerprint"
            ),
            "plan_fingerprint": test_plan.get(
                "plan_fingerprint"
            ),
            "parent_binding_fingerprint": parent_binding.get(
                "parent_binding_fingerprint"
            ),
            "child_candidate_fingerprint": child_candidate.get(
                "child_candidate_fingerprint"
            ),
            "execution_report_fingerprint": execution_report.get(
                "execution_report_fingerprint"
            ),
            "comparison_fingerprint": comparison.get(
                "comparison_fingerprint"
            ),
            "paper_authority": False,
            "live_authority": False,
        },
    }
    return run_key, source_fingerprint, [item]


async def project_evolution_comparison_knowledge(
    *,
    knowledge_repository: Any,
    evolution_run: dict[str, Any],
    test_plan: dict[str, Any],
    parent_binding: dict[str, Any],
    child_candidate: dict[str, Any],
    execution_report: dict[str, Any],
    comparison: dict[str, Any],
) -> dict[str, Any]:
    run_key, source_fingerprint, items = (
        build_evolution_comparison_items(
            evolution_run=evolution_run,
            test_plan=test_plan,
            parent_binding=parent_binding,
            child_candidate=child_candidate,
            execution_report=execution_report,
            comparison=comparison,
        )
    )
    source_id = str(evolution_run["id"])
    persisted = await knowledge_repository.project_items(
        run_key=run_key,
        projector_name=PROJECTOR_NAME,
        projector_version=PROJECTOR_VERSION,
        source_kind=SOURCE_KIND,
        source_id=source_id,
        source_fingerprint=source_fingerprint,
        items=items,
    )
    closed_loop = await process_projection_for_closed_learning_loop(
        repository=knowledge_repository,
        projection_run_id=str(persisted["projection_run_id"]),
        queue_evolution=not bool(persisted.get("reused")),
    )
    return {
        **persisted,
        "source_id": source_id,
        "source_fingerprint": source_fingerprint,
        "closed_learning_loop": closed_loop,
        "authority": {
            "candidate_creation": False,
            "paper": False,
            "risk_guard": False,
            "promotion": False,
            "live": False,
        },
    }
