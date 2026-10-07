from __future__ import annotations

from typing import Any

from app.services.decision_grounding import build_decision_grounding


DECISION_PROVENANCE_VERSION = "decision-provenance-read-model-v5"




def _runtime_experience_recall(
    decision: dict[str, Any],
) -> dict[str, Any]:
    snapshot = decision.get("strategy_snapshot") or {}
    if not isinstance(snapshot, dict):
        return {}
    recall = snapshot.get("runtime_experience_recall") or {}
    return recall if isinstance(recall, dict) else {}


def _provenance_graph(
    *,
    decision: dict[str, Any],
    intelligence_outputs: list[dict[str, Any]],
    risk_evaluation: dict[str, Any] | None,
    trades: list[dict[str, Any]],
    outcomes: list[dict[str, Any]],
    knowledge_items: list[dict[str, Any]],
    experiment_exposures: list[dict[str, Any]],
    execution_order_events: list[dict[str, Any]],
    execution_order_aggregates: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []

    decision_id = str(decision.get("id") or "")
    decision_node = f"decision:{decision_id}"
    nodes.append(
        {
            "id": decision_node,
            "kind": "decision",
            "ref_id": decision_id,
            "label": str(decision.get("action") or "decision"),
        }
    )

    strategy_version_id = decision.get("strategy_version_id")
    strategy_node: str | None = None
    if strategy_version_id:
        strategy_node = f"strategy_version:{strategy_version_id}"
        nodes.append(
            {
                "id": strategy_node,
                "kind": "strategy_version",
                "ref_id": str(strategy_version_id),
                "label": str(
                    decision.get("strategy_version")
                    or strategy_version_id
                ),
            }
        )
        edges.append(
            {
                "source": strategy_node,
                "target": decision_node,
                "relation": "strategy_version_used_by_decision",
                "evidence": "exact_foreign_key",
            }
        )

    for item in knowledge_items:
        item_id = str(item.get("id") or "")
        if not item_id:
            continue
        node_id = f"knowledge:{item_id}"
        nodes.append(
            {
                "id": node_id,
                "kind": "knowledge",
                "ref_id": item_id,
                "label": str(
                    item.get("subject_key")
                    or item.get("knowledge_type")
                    or item_id
                ),
            }
        )
        if strategy_node is not None:
            edges.append(
                {
                    "source": node_id,
                    "target": strategy_node,
                    "relation": (
                        "shared_learning_analysis_provenance"
                    ),
                    "evidence": "exact_source_identity",
                    "causal_claim": False,
                }
            )

    experience_recall = _runtime_experience_recall(
        decision
    )
    recalled_outcomes = (
        experience_recall.get("recalled_outcomes") or []
    )
    if isinstance(recalled_outcomes, list):
        for item in recalled_outcomes:
            if not isinstance(item, dict):
                continue
            outcome_id = str(
                item.get("outcome_id") or ""
            ).strip()
            if not outcome_id:
                continue
            recall_node = f"recalled_trade_outcome:{outcome_id}"
            nodes.append(
                {
                    "id": recall_node,
                    "kind": "recalled_trade_outcome",
                    "ref_id": outcome_id,
                    "label": str(
                        item.get("outcome") or "recalled outcome"
                    ),
                    "net_return_pct": item.get(
                        "net_return_pct"
                    ),
                    "entry_primary_regime": item.get(
                        "entry_primary_regime"
                    ),
                }
            )
            edges.append(
                {
                    "source": recall_node,
                    "target": decision_node,
                    "relation": "recalled_before_decision",
                    "evidence": (
                        "exact_outcome_id_in_persisted_strategy_snapshot"
                    ),
                    "causal_claim": False,
                }
            )

    intelligence_run_id = decision.get("intelligence_run_id")
    intelligence_node: str | None = None
    if intelligence_run_id:
        intelligence_node = (
            f"intelligence_run:{intelligence_run_id}"
        )
        nodes.append(
            {
                "id": intelligence_node,
                "kind": "intelligence_run",
                "ref_id": str(intelligence_run_id),
                "label": "runtime intelligence",
            }
        )
        edges.append(
            {
                "source": intelligence_node,
                "target": decision_node,
                "relation": "intelligence_run_linked_to_decision",
                "evidence": "exact_foreign_key",
                "causal_claim": False,
            }
        )

    snapshot_id = decision.get(
        "market_intelligence_snapshot_id"
    )
    if snapshot_id and intelligence_node is not None:
        snapshot_node = f"market_intelligence_snapshot:{snapshot_id}"
        nodes.append(
            {
                "id": snapshot_node,
                "kind": "market_intelligence_snapshot",
                "ref_id": str(snapshot_id),
                "label": str(
                    decision.get(
                        "market_intelligence_snapshot_schema_version"
                    )
                    or snapshot_id
                ),
                "snapshot_fingerprint": decision.get(
                    "market_intelligence_snapshot_fingerprint"
                ),
            }
        )
        edges.append(
            {
                "source": snapshot_node,
                "target": intelligence_node,
                "relation": "market_snapshot_used_by_intelligence_run",
                "evidence": "exact_foreign_key",
                "causal_claim": True,
            }
        )

    for index, output in enumerate(intelligence_outputs):
        role = str(output.get("role") or f"output-{index}")
        output_node = (
            f"intelligence_output:{intelligence_run_id}:{role}"
        )
        nodes.append(
            {
                "id": output_node,
                "kind": "intelligence_output",
                "ref_id": role,
                "label": role,
                "provider": output.get("provider"),
                "model": output.get("model"),
            }
        )
        if intelligence_node is not None:
            edges.append(
                {
                    "source": output_node,
                    "target": intelligence_node,
                    "relation": "output_of_intelligence_run",
                    "evidence": "exact_foreign_key",
                    "causal_claim": False,
                }
            )

    if risk_evaluation is not None:
        risk_node = f"risk_evaluation:decision:{decision_id}"
        nodes.append(
            {
                "id": risk_node,
                "kind": "risk_evaluation",
                "ref_id": decision_id,
                "label": str(
                    risk_evaluation.get("reason")
                    or "risk evaluation"
                ),
            }
        )
        edges.append(
            {
                "source": decision_node,
                "target": risk_node,
                "relation": "evaluated_by_risk_guard",
                "evidence": "exact_foreign_key",
            }
        )

    for trade in trades:
        trade_id = str(trade.get("id") or "")
        if not trade_id:
            continue

        order_id = str(
            trade.get("execution_order_id") or ""
        )
        fill_id = str(
            trade.get("execution_fill_id") or ""
        )
        position_episode_id = str(
            trade.get("position_episode_id") or ""
        )

        order_node: str | None = None
        if order_id:
            order_node = f"execution_order:{order_id}"
            nodes.append(
                {
                    "id": order_node,
                    "kind": "execution_order",
                    "ref_id": order_id,
                    "label": str(
                        trade.get("execution_order_status")
                        or "execution order"
                    ),
                    "client_order_id": trade.get(
                        "client_order_id"
                    ),
                    "exchange_order_id": trade.get(
                        "exchange_order_id"
                    ),
                }
            )
            edges.append(
                {
                    "source": decision_node,
                    "target": order_node,
                    "relation": "created_execution_order",
                    "evidence": "exact_foreign_key",
                }
            )

        fill_node: str | None = None
        if fill_id:
            fill_node = f"execution_fill:{fill_id}"
            nodes.append(
                {
                    "id": fill_node,
                    "kind": "execution_fill",
                    "ref_id": fill_id,
                    "label": str(
                        trade.get("exchange_trade_id")
                        or "execution fill"
                    ),
                    "exchange_trade_id": trade.get(
                        "exchange_trade_id"
                    ),
                    "market_observation_id": trade.get(
                        "fill_market_observation_id"
                    ),
                }
            )
            edges.append(
                {
                    "source": (
                        order_node
                        if order_node is not None
                        else decision_node
                    ),
                    "target": fill_node,
                    "relation": (
                        "order_produced_fill"
                        if order_node is not None
                        else "decision_produced_fill"
                    ),
                    "evidence": "exact_foreign_key",
                }
            )

        if position_episode_id:
            episode_node = (
                f"position_episode:{position_episode_id}"
            )
            nodes.append(
                {
                    "id": episode_node,
                    "kind": "position_episode",
                    "ref_id": position_episode_id,
                    "label": "position episode",
                }
            )
            edges.append(
                {
                    "source": (
                        fill_node
                        if fill_node is not None
                        else decision_node
                    ),
                    "target": episode_node,
                    "relation": "applied_to_position_episode",
                    "evidence": "exact_foreign_key",
                }
            )

        trade_node = f"trade:{trade_id}"
        nodes.append(
            {
                "id": trade_node,
                "kind": "trade",
                "ref_id": trade_id,
                "label": str(trade.get("side") or "trade"),
            }
        )
        edges.append(
            {
                "source": (
                    fill_node
                    if fill_node is not None
                    else decision_node
                ),
                "target": trade_node,
                "relation": (
                    "fill_recorded_as_trade"
                    if fill_node is not None
                    else "generated_trade"
                ),
                "evidence": "exact_foreign_key",
            }
        )

    for aggregate in execution_order_aggregates:
        order_id = str(aggregate.get("order_id") or "").strip()
        if not order_id:
            continue
        aggregate_node = f"execution_order_aggregate:{order_id}"
        nodes.append(
            {
                "id": aggregate_node,
                "kind": "execution_order_aggregate",
                "ref_id": order_id,
                "label": str(
                    aggregate.get("status") or "order aggregate"
                ),
                "requested_quantity": aggregate.get(
                    "requested_quantity"
                ),
                "filled_quantity": aggregate.get("filled_quantity"),
                "remaining_quantity": aggregate.get(
                    "remaining_quantity"
                ),
                "average_fill_price_usd": aggregate.get(
                    "average_fill_price_usd"
                ),
                "fill_count": aggregate.get("fill_count"),
            }
        )
        edges.append(
            {
                "source": f"execution_order:{order_id}",
                "target": aggregate_node,
                "relation": "order_aggregate_derived_from_fills",
                "evidence": "derived_view_execution_order_aggregates",
                "causal_claim": False,
            }
        )

    for event in execution_order_events:
        order_id = str(event.get("order_id") or "").strip()
        if not order_id:
            continue
        event_identity = str(
            event.get("id")
            or event.get("event_sequence")
            or ""
        ).strip()
        if not event_identity:
            continue
        event_node = f"execution_order_event:{event_identity}"
        nodes.append(
            {
                "id": event_node,
                "kind": "execution_order_event",
                "ref_id": event_identity,
                "label": str(event.get("status") or "order event"),
                "order_id": order_id,
                "event_sequence": event.get("event_sequence"),
                "source": event.get("source"),
                "source_event_id": event.get("source_event_id"),
                "occurred_at": event.get("occurred_at"),
            }
        )
        edges.append(
            {
                "source": f"execution_order:{order_id}",
                "target": event_node,
                "relation": "order_lifecycle_event",
                "evidence": "append_only_execution_order_events",
                "causal_claim": False,
            }
        )

    for outcome in outcomes:
        outcome_id = str(outcome.get("id") or "")
        if not outcome_id:
            continue
        outcome_node = f"trade_outcome:{outcome_id}"
        nodes.append(
            {
                "id": outcome_node,
                "kind": "trade_outcome",
                "ref_id": outcome_id,
                "label": str(outcome.get("outcome") or "outcome"),
            }
        )
        edges.append(
            {
                "source": decision_node,
                "target": outcome_node,
                "relation": "decision_attributed_to_trade_outcome",
                "evidence": "exact_array_membership",
            }
        )

    for exposure in experiment_exposures:
        experiment_id = str(
            exposure.get("experiment_id") or ""
        )
        if not experiment_id:
            continue
        experiment_node = f"paper_experiment:{experiment_id}"
        nodes.append(
            {
                "id": experiment_node,
                "kind": "paper_experiment",
                "ref_id": experiment_id,
                "label": str(
                    exposure.get("experiment_key")
                    or experiment_id
                ),
                "variant_key": exposure.get("variant_key"),
            }
        )
        edges.append(
            {
                "source": experiment_node,
                "target": decision_node,
                "relation": "observed_decision_exposure",
                "evidence": "exact_foreign_key",
                "causal_claim": False,
            }
        )

    unique_nodes = {
        str(node["id"]): node
        for node in nodes
    }
    return {
        "nodes": list(unique_nodes.values()),
        "edges": edges,
    }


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
    execution_order_events: list[dict[str, Any]] | None = None,
    execution_order_aggregates: list[dict[str, Any]] | None = None,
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
    order_events = execution_order_events or []
    order_aggregates = execution_order_aggregates or []

    graph = _provenance_graph(
        decision=decision,
        intelligence_outputs=intelligence_outputs,
        risk_evaluation=risk_evaluation,
        trades=trades,
        outcomes=outcomes,
        knowledge_items=knowledge_items,
        experiment_exposures=experiment_exposures,
        execution_order_events=order_events,
        execution_order_aggregates=order_aggregates,
    )

    experience_recall = _runtime_experience_recall(
        decision
    )
    recalled_outcomes = (
        experience_recall.get("recalled_outcomes") or []
        if isinstance(experience_recall, dict)
        else []
    )
    if not isinstance(recalled_outcomes, list):
        recalled_outcomes = []

    grounding = build_decision_grounding(
        decision=decision,
        intelligence_outputs=intelligence_outputs,
    )

    return {
        "provenance_version": DECISION_PROVENANCE_VERSION,
        "graph": graph,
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
        "runtime_experience_recall": (
            experience_recall
            if experience_recall
            else {
                "status": "not_recorded",
                "recalled_count": 0,
                "recalled_outcomes": [],
                "authority": {
                    "decision_effect": "none",
                    "risk_guard_mutation_allowed": False,
                    "paper_mutation_allowed": False,
                    "live_authority": False,
                },
            }
        ),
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
            "market_intelligence_snapshot": {
                "id": decision.get(
                    "market_intelligence_snapshot_id"
                ),
                "schema_version": decision.get(
                    "market_intelligence_snapshot_schema_version"
                ),
                "snapshot_fingerprint": decision.get(
                    "market_intelligence_snapshot_fingerprint"
                ),
                "observed_at": decision.get(
                    "market_intelligence_snapshot_observed_at"
                ),
                "available_at": decision.get(
                    "market_intelligence_snapshot_available_at"
                ),
            }
            if decision.get("market_intelligence_snapshot_id")
            else None,
            "outputs": intelligence_outputs,
            "grounding": grounding,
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
        "execution_order_events": order_events,
        "execution_order_aggregates": order_aggregates,
        "outcomes": outcomes,
        "paper_experiments": experiment_exposures,
        "integrity": {
            "knowledge_runtime_consumption_proven": False,
            "experience_recall_recorded": bool(
                experience_recall
            ),
            "experience_recall_linked": bool(
                recalled_outcomes
            ),
            "experience_recall_decision_effect": False,
            "knowledge_strategy_provenance_proven": (
                knowledge_semantics == "strategy_provenance"
            ),
            "runtime_intelligence_linked": bool(
                decision.get("intelligence_run_id")
            ),
            "ai_grounding_linked": bool(
                grounding.get("linked_output_count")
            ),
            "market_intelligence_snapshot_linked": bool(
                decision.get("market_intelligence_snapshot_id")
            ),
            "risk_evaluation_linked": risk_evaluation is not None,
            "execution_order_linked": any(
                bool(row.get("execution_order_id"))
                for row in trades
            ),
            "execution_fill_linked": any(
                bool(row.get("execution_fill_id"))
                for row in trades
            ),
            "execution_order_events_linked": bool(order_events),
            "execution_order_aggregates_linked": bool(order_aggregates),
            "position_episode_linked": any(
                bool(row.get("position_episode_id"))
                for row in trades
            ),
            "trade_linked": bool(trades),
            "outcome_linked": bool(outcomes),
            "experiment_exposure_linked": bool(
                experiment_exposures
            ),
        },
    }
