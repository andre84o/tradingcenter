import asyncio

import app.services.knowledge_evolution_comparison as projection

from app.services.knowledge_evolution_comparison import (
    build_evolution_comparison_items,
)
from app.services.knowledge_normalization import (
    normalize_knowledge_item,
)


def _payloads(classification: str = "SUCCESS"):
    evolution_run = {
        "id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        "trigger_fingerprint": "1" * 64,
    }
    test_plan = {
        "plan_fingerprint": "2" * 64,
        "mutation_contract": {
            "rule_subject_key": "feature:macd_histogram",
            "effect_direction": "positive",
        },
        "historical_test": {
            "scope": {
                "symbols": ["BTC/USD", "ETH/USD"],
                "timeframes": ["15m"],
                "regimes": [],
                "lineage": "momentum-day",
                "strategy_version": "momentum-day-v1",
            },
            "validation_protocols": [
                {
                    "evaluation_start": "2025-01-01T00:00:00+00:00",
                    "evaluation_end": "2026-01-01T00:00:00+00:00",
                }
            ],
        },
    }
    parent_binding = {
        "parent_binding_fingerprint": "3" * 64,
        "parent": {
            "strategy_version_id": (
                "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
            ),
            "strategy_version": "momentum-day-v1",
            "lineage": "momentum-day",
            "strategy_type": "weighted_signal_v1",
        },
    }
    child_candidate = {
        "child_candidate_fingerprint": "4" * 64,
    }
    execution_report = {
        "execution_report_fingerprint": "5" * 64,
    }
    comparison = {
        "comparison_fingerprint": "6" * 64,
        "classification": classification,
        "decision": (
            "CHILD_OUTPERFORMED_PARENT_AND_BENCHMARKS"
            if classification == "SUCCESS"
            else "CHILD_DID_NOT_CLEAR_ALL_GATES"
        ),
        "parent_improvement": {
            "paired_windows": 12,
            "mean_child_minus_parent_return_pct": "0.2",
        },
    }
    return (
        evolution_run,
        test_plan,
        parent_binding,
        child_candidate,
        execution_report,
        comparison,
    )


def test_e4_success_projects_normalizable_strategy_knowledge() -> None:
    (
        evolution_run,
        test_plan,
        parent_binding,
        child_candidate,
        execution_report,
        comparison,
    ) = _payloads()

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

    assert len(run_key) == 64
    assert len(source_fingerprint) == 64
    assert len(items) == 1
    item = items[0]
    assert item["evidence_state"] == "TESTED_SUPPORTED"
    assert item["effect_direction"] == "positive"
    assert item["sample_size"] == 12

    normalized = normalize_knowledge_item(item)
    assert normalized["concept_key"] == "strategy:momentum-day"
    assert normalized["evidence"]["state"] == "TESTED_SUPPORTED"


def test_e4_failed_comparison_is_negative_tested_evidence() -> None:
    payloads = _payloads("FAILED_SUCCESS_CRITERIA")

    _, _, items = build_evolution_comparison_items(
        evolution_run=payloads[0],
        test_plan=payloads[1],
        parent_binding=payloads[2],
        child_candidate=payloads[3],
        execution_report=payloads[4],
        comparison=payloads[5],
    )

    assert items[0]["evidence_state"] == "TESTED_NOT_SUPPORTED"
    assert items[0]["effect_direction"] == "negative"


class _ProjectionRepository:
    async def project_items(self, **kwargs):
        return {
            "projection_run_id": (
                "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
            ),
            "item_count": 1,
            "reused": False,
        }


def test_new_e4_projection_can_continue_closed_loop(
    monkeypatch,
) -> None:
    captured: dict = {}

    async def fake_closed_loop(**kwargs):
        captured.update(kwargs)
        return {"next_stage": "stop"}

    monkeypatch.setattr(
        projection,
        "process_projection_for_closed_learning_loop",
        fake_closed_loop,
    )
    payloads = _payloads()

    result = asyncio.run(
        projection.project_evolution_comparison_knowledge(
            knowledge_repository=_ProjectionRepository(),
            evolution_run=payloads[0],
            test_plan=payloads[1],
            parent_binding=payloads[2],
            child_candidate=payloads[3],
            execution_report=payloads[4],
            comparison=payloads[5],
        )
    )

    assert result["projection_run_id"] == (
        "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
    )
    assert captured["queue_evolution"] is True
