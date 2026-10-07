from __future__ import annotations

from copy import deepcopy
from typing import Any

from app.services.hypothesis_combination_policy import (
    evaluate_knowledge_combination,
)
from app.services.hypothesis_complexity_budget import (
    evaluate_hypothesis_complexity,
)
from app.services.hypothesis_history import (
    evaluate_hypothesis_history_gate,
    prior_hypothesis_record,
)
from app.services.hypothesis_ranking import rank_hypotheses
from app.services.knowledge_bank import canonical_fingerprint
from app.services.knowledge_update import (
    process_knowledge_item_update,
)


CLOSED_LOOP_SYNTHESIS_VERSION = (
    "closed-learning-hypothesis-synthesis-v1"
)
SYNTHESIS_PARTNER_LIMIT = 20


def _authority() -> dict[str, bool]:
    return {
        "candidate_creation": False,
        "automatic_test_start": False,
        "historical_test_start": False,
        "paper_mutation": False,
        "risk_guard_mutation": False,
        "promotion": False,
        "live_execution": False,
    }


def build_trigger_hypothesis_synthesis(
    *,
    anchor_item: dict[str, Any],
    prior_item: dict[str, Any],
    evaluation: dict[str, Any],
    retrieval: dict[str, Any],
    prior_hypotheses: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if evaluation.get("triggered") is not True:
        raise ValueError(
            "Hypothesis synthesis requires a triggered C4 evaluation"
        )
    if retrieval.get("retrieval_complete") is not True:
        raise ValueError(
            "Hypothesis synthesis requires complete C2 retrieval"
        )

    anchor_id = str(anchor_item.get("id") or "").strip()
    prior_id = str(prior_item.get("id") or "").strip()
    trigger_fingerprint = str(
        evaluation.get("trigger_fingerprint") or ""
    ).strip()
    if not anchor_id or not prior_id or not trigger_fingerprint:
        raise ValueError(
            "Hypothesis synthesis requires persisted trigger provenance"
        )

    partners: dict[str, dict[str, Any]] = {}
    for row in (retrieval.get("items") or [])[:SYNTHESIS_PARTNER_LIMIT]:
        if not isinstance(row, dict):
            continue
        if row.get("retrieval_role") not in {
            "direct_evidence",
            "strategy_context",
        }:
            continue
        item = row.get("knowledge_item")
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "").strip()
        if not item_id or item_id == anchor_id:
            continue
        partners[item_id] = dict(item)

    if prior_id not in partners:
        partners[prior_id] = dict(prior_item)

    candidates: list[dict[str, Any]] = []
    attempts: list[dict[str, Any]] = []

    for partner_id, partner in sorted(partners.items()):
        combination = evaluate_knowledge_combination(
            items=[dict(anchor_item), dict(partner)],
            relations=[],
        )
        complexity = evaluate_hypothesis_complexity(
            combination=combination
        )
        candidate_key = canonical_fingerprint(
            {
                "synthesis_version": CLOSED_LOOP_SYNTHESIS_VERSION,
                "trigger_fingerprint": trigger_fingerprint,
                "anchor_knowledge_item_id": anchor_id,
                "partner_knowledge_item_id": partner_id,
                "combination_fingerprint": combination.get(
                    "combination_fingerprint"
                ),
                "complexity_fingerprint": complexity.get(
                    "complexity_fingerprint"
                ),
            }
        )
        candidates.append(
            {
                "candidate_key": candidate_key,
                "combination": combination,
                "complexity": complexity,
            }
        )
        attempts.append(
            {
                "candidate_key": candidate_key,
                "partner_knowledge_item_id": partner_id,
                "partner_knowledge_type": str(
                    partner.get("knowledge_type") or ""
                ),
                "d1_eligible": combination.get("eligible") is True,
                "d1_decision": combination.get("decision"),
                "d1_blocks": deepcopy(
                    combination.get("blocks") or []
                ),
                "d2_eligible": complexity.get("eligible") is True,
                "d2_decision": complexity.get("decision"),
                "d2_blocks": deepcopy(
                    complexity.get("blocks") or []
                ),
            }
        )

    ranking = rank_hypotheses(
        candidates=candidates,
        prior_hypotheses=prior_hypotheses or [],
    )
    selected = None
    selected_key = ranking.get("selected_candidate_key")
    if selected_key:
        for row in ranking.get("rows") or []:
            if (
                isinstance(row, dict)
                and row.get("candidate_key") == selected_key
            ):
                selected = deepcopy(row)
                break

    history_gate = evaluate_hypothesis_history_gate(
        selected_hypothesis=selected,
        prior_hypotheses=prior_hypotheses or [],
    )

    core = {
        "synthesis_version": CLOSED_LOOP_SYNTHESIS_VERSION,
        "trigger_fingerprint": trigger_fingerprint,
        "trigger_type": evaluation.get("trigger_type"),
        "anchor_knowledge_item_id": anchor_id,
        "prior_knowledge_item_id": prior_id,
        "partner_limit": SYNTHESIS_PARTNER_LIMIT,
        "candidate_attempts": attempts,
        "ranking": ranking,
        "selected_hypothesis": selected,
        "hypothesis_history_gate": history_gate,
        "prior_hypothesis_registry_used": False,
        "prior_hypothesis_history_used": (
            prior_hypotheses is not None
        ),
    }
    return {
        **core,
        "synthesis_fingerprint": canonical_fingerprint(core),
        "next_stage": (
            "test_plan_generation"
            if (
                selected is not None
                and history_gate.get("allow_evolution") is True
            )
            else "stop"
        ),
        "automatic_test_plan_generation": False,
        "authority": _authority(),
        "warnings": [
            (
                "F4 loops C4-triggered evidence through D1-D3 only. "
                "It does not create D4 plans, candidates or executions."
            ),
            (
                "Synthesis is bounded to the top 20 C2 retrieval partners."
            ),
            (
                "Novelty and duplicate/retest handling consult persisted "
                "C4/evolution history; no parallel hypothesis registry "
                "is introduced."
            ),
        ],
    }


async def process_projection_for_closed_learning_loop(
    *,
    repository: Any,
    projection_run_id: str,
    candidate_limit: int = 500,
    evolution_repository: Any | None = None,
    queue_evolution: bool = False,
) -> dict[str, Any]:
    if candidate_limit < 1:
        raise ValueError("candidate_limit must be at least 1")

    if evolution_repository is None and queue_evolution:
        database_url = str(
            getattr(repository, "database_url", "") or ""
        ).strip()
        if database_url:
            from app.services.closed_learning_evolution_repository import (
                PostgresClosedLearningEvolutionRepository,
            )

            evolution_repository = (
                PostgresClosedLearningEvolutionRepository(
                    database_url=database_url
                )
            )

    items = await repository.get_projection_items(
        projection_run_id=projection_run_id
    )
    scans: list[dict[str, Any]] = []
    relation_scans: list[dict[str, Any]] = []
    prior_hypotheses: list[dict[str, Any]] = []
    if (
        evolution_repository is not None
        and hasattr(evolution_repository, "get_prior_hypotheses")
    ):
        prior_hypotheses = list(
            await evolution_repository.get_prior_hypotheses()
        )

    def synthesis_builder(**kwargs: Any) -> dict[str, Any]:
        return build_trigger_hypothesis_synthesis(
            **kwargs,
            prior_hypotheses=prior_hypotheses,
        )

    for anchor in items:
        update = await process_knowledge_item_update(
            repository=repository,
            anchor_item=anchor,
            candidate_limit=candidate_limit,
            persist=True,
            hypothesis_synthesis_builder=synthesis_builder,
        )
        scan = dict(update["reevaluation"])
        scans.append(scan)
        relation_scans.append(dict(update["relations"]))

        for evaluation in scan.get("evaluations") or []:
            if not isinstance(evaluation, dict):
                continue
            synthesis = evaluation.get("hypothesis_synthesis")
            if not isinstance(synthesis, dict):
                continue
            selected = synthesis.get("selected_hypothesis")
            gate = synthesis.get("hypothesis_history_gate")
            if (
                not isinstance(selected, dict)
                or not isinstance(gate, dict)
                or gate.get("allow_evolution") is not True
            ):
                continue
            prior_hypotheses.append(
                prior_hypothesis_record(
                    selected_hypothesis=selected,
                    trigger_fingerprint=str(
                        evaluation.get("trigger_fingerprint") or ""
                    )
                    or None,
                    synthesis_fingerprint=str(
                        synthesis.get("synthesis_fingerprint") or ""
                    )
                    or None,
                )
            )

    relation_count = sum(
        int(scan.get("relation_count") or 0)
        for scan in relation_scans
    )
    persisted_relation_count = sum(
        int(scan.get("persisted_count") or 0)
        for scan in relation_scans
    )
    reused_relation_count = sum(
        int(scan.get("reused_count") or 0)
        for scan in relation_scans
    )
    trigger_count = sum(
        int(scan.get("trigger_count") or 0)
        for scan in scans
    )
    persisted_count = sum(
        int(scan.get("persisted_count") or 0)
        for scan in scans
    )
    reused_count = sum(
        int(scan.get("reused_count") or 0)
        for scan in scans
    )
    selected_hypothesis_count = 0
    evolution_eligible_count = 0
    duplicate_noop_count = 0
    retest_eligible_count = 0
    queued_evolution_count = 0
    reused_evolution_count = 0
    for scan in scans:
        for evaluation in scan.get("evaluations") or []:
            if not isinstance(evaluation, dict):
                continue
            synthesis = evaluation.get("hypothesis_synthesis")
            selected = (
                synthesis.get("selected_hypothesis")
                if isinstance(synthesis, dict)
                else None
            )
            if not isinstance(selected, dict):
                continue

            selected_hypothesis_count += 1
            history_gate = synthesis.get("hypothesis_history_gate") or {}
            if (
                isinstance(history_gate, dict)
                and history_gate.get("decision") == "DUPLICATE_NOOP"
            ):
                duplicate_noop_count += 1
                evaluation["evolution_queue"] = {
                    "status": "skipped",
                    "reason": "duplicate_hypothesis_same_evidence",
                    "history_gate": history_gate,
                }
                continue
            if (
                isinstance(history_gate, dict)
                and history_gate.get("decision") == "RETEST_ELIGIBLE"
            ):
                retest_eligible_count += 1
            evolution_eligible_count += 1
            persistence = evaluation.get("persistence")
            if (
                evolution_repository is None
                or not isinstance(persistence, dict)
            ):
                continue

            seed = selected.get("hypothesis_seed")
            seed = seed if isinstance(seed, dict) else {}
            identity = str(
                seed.get("hypothesis_identity_fingerprint") or ""
            ).strip()
            synthesis_fingerprint = str(
                synthesis.get("synthesis_fingerprint") or ""
            ).strip()
            trigger_fingerprint = str(
                evaluation.get("trigger_fingerprint") or ""
            ).strip()
            trigger_id = persistence.get("trigger_id")
            if (
                not identity
                or not synthesis_fingerprint
                or not trigger_fingerprint
                or trigger_id is None
            ):
                raise ValueError(
                    "Closed learning evolution queue requires complete "
                    "persisted F4 provenance"
                )

            queued = await evolution_repository.enqueue(
                trigger_id=int(trigger_id),
                trigger_fingerprint=trigger_fingerprint,
                synthesis_fingerprint=synthesis_fingerprint,
                hypothesis_identity_fingerprint=identity,
            )
            evaluation["evolution_queue"] = {
                "run_id": str(queued["id"]),
                "status": str(queued["status"]),
                "reused": bool(queued.get("reused")),
            }
            if queued.get("reused"):
                reused_evolution_count += 1
            else:
                queued_evolution_count += 1

    result = {
        "synthesis_version": CLOSED_LOOP_SYNTHESIS_VERSION,
        "projection_run_id": str(projection_run_id),
        "knowledge_item_count": len(items),
        "scan_count": len(scans),
        "relation_scan_count": len(relation_scans),
        "relation_count": relation_count,
        "persisted_relation_count": persisted_relation_count,
        "reused_relation_count": reused_relation_count,
        "relation_scans": relation_scans,
        "trigger_count": trigger_count,
        "persisted_trigger_count": persisted_count,
        "reused_trigger_count": reused_count,
        "selected_hypothesis_count": selected_hypothesis_count,
        "evolution_eligible_count": evolution_eligible_count,
        "duplicate_noop_count": duplicate_noop_count,
        "retest_eligible_count": retest_eligible_count,
        "queued_evolution_count": queued_evolution_count,
        "reused_evolution_count": reused_evolution_count,
        "scans": scans,
        "next_stage": (
            "closed_learning_evolution_queue"
            if (
                evolution_eligible_count > 0
                and evolution_repository is not None
            )
            else (
                "test_plan_generation"
                if evolution_eligible_count > 0
                else "stop"
            )
        ),
        "authority": _authority(),
    }
    result["result_fingerprint"] = canonical_fingerprint(
        {
            key: value
            for key, value in result.items()
            if key != "result_fingerprint"
        }
    )
    return result


__all__ = [
    "CLOSED_LOOP_SYNTHESIS_VERSION",
    "SYNTHESIS_PARTNER_LIMIT",
    "build_trigger_hypothesis_synthesis",
    "process_projection_for_closed_learning_loop",
]
