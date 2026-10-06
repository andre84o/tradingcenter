from __future__ import annotations

from pathlib import Path


def test_manual_candidate_runner_requires_explicit_fingerprint_for_creation() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    source = (
        backend_root
        / "scripts"
        / "run_manual_research_candidate_design.py"
    ).read_text(encoding="utf-8")

    assert "--approve-design-fingerprint" in source
    assert "build_manual_research_candidate_design" in source
    assert "approve_manual_research_candidate_design" in source
    assert "create_manual_research_candidate" in source
    assert "candidate_created" in source
    assert "automatic_validation_started" in source
    assert '"rejected"' in source
    assert '"draft"' not in source
    assert "paper_execution_authority" in source
    assert "live_execution_authority" in source


def test_manual_candidate_runner_does_not_start_validation_or_promotion() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    source = (
        backend_root
        / "scripts"
        / "run_manual_research_candidate_design.py"
    ).read_text(encoding="utf-8")

    assert "validate_strategy_candidate(" not in source
    assert "create_next_validated_candidate(" not in source
    assert "activate" not in source.lower()
    assert "promote" not in source.lower()
