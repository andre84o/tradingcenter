from app.services.decision_provenance import (
    build_decision_provenance,
)


def test_provenance_does_not_claim_runtime_knowledge_consumption() -> None:
    result = build_decision_provenance(
        decision={
            "id": "decision-1",
            "agent_id": "agent-1",
            "strategy_version_id": "strategy-1",
            "strategy_version": "v1",
            "strategy_type": "weighted_signal_v1",
            "source_learning_analysis_run_id": "analysis-1",
            "intelligence_run_id": "intel-1",
            "market_intelligence_snapshot_id": "snapshot-1",
            "market_intelligence_snapshot_schema_version": (
                "market-intel-snapshot-v1"
            ),
            "market_intelligence_snapshot_fingerprint": "c" * 64,
        },
        intelligence_outputs=[
            {
                "role": "quant",
                "provider": "deepseek",
            }
        ],
        risk_evaluation={"approved": True},
        trades=[
            {
                "id": "trade-1",
                "execution_order_id": "order-1",
                "execution_fill_id": "fill-1",
                "position_episode_id": "episode-1",
                "execution_order_status": "filled",
                "client_order_id": "paper-decision:decision-1",
                "exchange_order_id": None,
                "exchange_trade_id": None,
                "fill_market_observation_id": 42,
            }
        ],
        outcomes=[{"id": "outcome-1"}],
        knowledge_items=[{"id": "knowledge-1"}],
        knowledge_relations=[],
        experiment_exposures=[],
        execution_order_events=[
            {
                "id": "event-1",
                "event_sequence": 1,
                "order_id": "order-1",
                "status": "submitted",
                "source": "paper_execution",
                "source_event_id": "paper-decision:decision-1:submitted",
                "details": {"simulated": True},
                "occurred_at": "2026-10-07T16:00:00+00:00",
            },
            {
                "id": "event-2",
                "event_sequence": 2,
                "order_id": "order-1",
                "status": "filled",
                "source": "paper_execution",
                "source_event_id": "paper-decision:decision-1:filled",
                "details": {"simulated": True},
                "occurred_at": "2026-10-07T16:00:01+00:00",
            },
        ],
        execution_order_aggregates=[
            {
                "order_id": "order-1",
                "status": "filled",
                "requested_quantity": "1",
                "filled_quantity": "1",
                "remaining_quantity": "0",
                "average_fill_price_usd": "100",
                "fill_count": 1,
            }
        ],
    )

    assert (
        result["strategy_provenance"]["knowledge_usage_semantics"]
        == "strategy_provenance"
    )
    assert (
        result["integrity"]["knowledge_strategy_provenance_proven"]
        is True
    )
    assert (
        result["integrity"]["knowledge_runtime_consumption_proven"]
        is False
    )
    assert result["integrity"]["runtime_intelligence_linked"] is True
    assert (
        result["integrity"]["market_intelligence_snapshot_linked"]
        is True
    )
    assert result["integrity"]["execution_order_linked"] is True
    assert result["integrity"]["execution_fill_linked"] is True
    assert result["integrity"]["execution_order_events_linked"] is True
    assert result["integrity"]["execution_order_aggregates_linked"] is True
    assert result["integrity"]["position_episode_linked"] is True
    assert [
        row["status"]
        for row in result["execution_order_events"]
    ] == ["submitted", "filled"]
    assert result["execution_order_aggregates"][0]["fill_count"] == 1
    assert result["integrity"]["trade_linked"] is True
    assert result["integrity"]["outcome_linked"] is True

    relations = {
        edge["relation"]
        for edge in result["graph"]["edges"]
    }
    assert "strategy_version_used_by_decision" in relations
    assert "shared_learning_analysis_provenance" in relations
    assert "intelligence_run_linked_to_decision" in relations
    assert "market_snapshot_used_by_intelligence_run" in relations
    assert "created_execution_order" in relations
    assert "order_produced_fill" in relations
    assert "order_lifecycle_event" in relations
    assert "order_aggregate_derived_from_fills" in relations
    assert "applied_to_position_episode" in relations
    assert "fill_recorded_as_trade" in relations
    assert "decision_attributed_to_trade_outcome" in relations

    knowledge_nodes = {
        node["id"]
        for node in result["graph"]["nodes"]
        if node["kind"] == "knowledge"
    }
    ai_nodes = {
        node["id"]
        for node in result["graph"]["nodes"]
        if node["kind"] in {
            "intelligence_run",
            "intelligence_output",
        }
    }
    assert not any(
        edge["source"] in knowledge_nodes
        and edge["target"] in ai_nodes
        for edge in result["graph"]["edges"]
    )


def test_legacy_decision_fails_closed_on_knowledge_link() -> None:
    result = build_decision_provenance(
        decision={
            "id": "decision-legacy",
            "agent_id": "agent-1",
            "strategy_version_id": None,
            "intelligence_run_id": None,
        },
        intelligence_outputs=[],
        risk_evaluation=None,
        trades=[],
        outcomes=[],
        knowledge_items=[],
        knowledge_relations=[],
        experiment_exposures=[],
    )

    assert (
        result["strategy_provenance"]["knowledge_usage_semantics"]
        == "not_recorded_for_runtime_decision"
    )
    assert not any(
        (
            result["integrity"]["knowledge_runtime_consumption_proven"],
            result["integrity"]["knowledge_strategy_provenance_proven"],
            result["integrity"]["runtime_intelligence_linked"],
            result["integrity"]["trade_linked"],
            result["integrity"]["outcome_linked"],
        )
    )

    assert {
        node["kind"]
        for node in result["graph"]["nodes"]
    } == {"decision"}
    assert result["graph"]["edges"] == []


def test_provenance_records_exact_runtime_experience_recall() -> None:
    result = build_decision_provenance(
        decision={
            "id": "decision-recall",
            "agent_id": "agent-1",
            "strategy_version_id": None,
            "intelligence_run_id": "intel-1",
            "strategy_snapshot": {
                "runtime_experience_recall": {
                    "version": "runtime-experience-recall-v1",
                    "status": "ready",
                    "recalled_count": 1,
                    "recalled_outcomes": [
                        {
                            "outcome_id": "outcome-old-1",
                            "outcome": "loss",
                            "net_return_pct": "-1.2",
                            "entry_primary_regime": "trend_up",
                        }
                    ],
                    "authority": {
                        "decision_effect": (
                            "none_observational_v1"
                        ),
                        "paper_mutation_allowed": False,
                        "live_authority": False,
                    },
                }
            },
        },
        intelligence_outputs=[],
        risk_evaluation=None,
        trades=[],
        outcomes=[],
        knowledge_items=[],
        knowledge_relations=[],
        experiment_exposures=[],
    )

    assert (
        result["provenance_version"]
        == "decision-provenance-read-model-v5"
    )
    recall = result["runtime_experience_recall"]
    assert recall["status"] == "ready"
    assert recall["recalled_count"] == 1
    assert result["integrity"]["experience_recall_recorded"] is True
    assert result["integrity"]["experience_recall_linked"] is True
    assert (
        result["integrity"]["experience_recall_decision_effect"]
        is False
    )

    recalled_nodes = [
        node
        for node in result["graph"]["nodes"]
        if node["kind"] == "recalled_trade_outcome"
    ]
    assert [node["ref_id"] for node in recalled_nodes] == [
        "outcome-old-1"
    ]
    recall_edges = [
        edge
        for edge in result["graph"]["edges"]
        if edge["relation"] == "recalled_before_decision"
    ]
    assert len(recall_edges) == 1
    assert recall_edges[0]["causal_claim"] is False
