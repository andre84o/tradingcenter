from __future__ import annotations

from pathlib import Path


def test_rule_decision_runner_only_persists_research_metadata() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    source = (
        backend_root
        / "scripts"
        / "run_research_candidate_counterfactual_rule_decision.py"
    ).read_text(encoding="utf-8")

    assert (
        "update_strategy_candidate_validation"
        in source
    )
    assert 'status="rejected"' in source
    assert "create_candidate" not in source
    assert "paper_mutation" not in source
    assert "risk_guard_mutation" not in source
    assert "promotion_allowed" not in source
    assert "live_execution" not in source
