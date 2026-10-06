from __future__ import annotations

from pathlib import Path


def test_rule_decision_runner_persists_metadata_before_knowledge() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    source = (
        backend_root
        / "scripts"
        / "run_research_candidate_counterfactual_rule_decision.py"
    ).read_text(encoding="utf-8")

    metadata_persist = source.index(
        "update_strategy_candidate_validation"
    )
    knowledge_projection = source.index(
        "project_persisted_counterfactual_rule_decision_knowledge",
        metadata_persist,
    )

    assert metadata_persist < knowledge_projection
    assert 'status="rejected"' in source
    assert "decision_preserved=true" in source
    assert (
        "backfill_knowledge_counterfactual_rule_decision"
        in source
    )
    assert "automatic_hypothesis_creation=false" in source
    assert "automatic_test_start=false" in source
    assert "execution_authority=false" in source
    assert "create_candidate" not in source
    assert "paper_mutation" not in source
    assert "risk_guard_mutation" not in source
    assert "promotion_allowed" not in source
    assert "live_execution" not in source
