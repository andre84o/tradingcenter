from __future__ import annotations

import ast
from pathlib import Path
from uuid import UUID

from app.services.post_trade_candidate import (
    build_post_trade_candidate,
)


RUN_ID = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")


def _analysis(*, source: str = "paper") -> dict:
    return {
        "analyzer_version": "learning-analyzer-v1",
        "analysis_policy_version": "descriptive-v1",
        "feature_registry_version": "decision-features-v1",
        "strategy_version": "trend-pullback-v1",
        "data_source": source,
        "lineage": "trend-pullback-v1",
        "symbol": "BTC/USD",
        "observation_start": "2026-09-01T00:00:00+00:00",
        "observation_end": "2026-10-01T00:00:00+00:00",
        "sample_size": 32,
        "winner_count": 13,
        "loser_count": 19,
        "evidence_quality": "weak",
        "feature_findings": [
            {
                "feature": "entry_confidence",
                "status": "unscored",
                "winner_samples": 13,
                "loser_samples": 19,
                "winner_mean": "0.61",
                "loser_mean": "0.56",
                "effect_size": "0.20",
                "direction": "higher_in_wins",
                "direction_consistency": "0.60",
                "partitions_observed": 5,
            },
            {
                "feature": "support_15m_strength",
                "status": "unscored",
                "winner_samples": 13,
                "loser_samples": 19,
                "winner_mean": "82.4",
                "loser_mean": "67.2",
                "effect_size": "0.71",
                "direction": "higher_in_wins",
                "direction_consistency": "0.75",
                "partitions_observed": 8,
            },
        ],
    }


def test_paper_analysis_builds_structured_draft_proposal() -> None:
    candidate = build_post_trade_candidate(
        analysis=_analysis(),
        analysis_run_id=RUN_ID,
    )

    assert candidate is not None
    assert candidate["lineage"] == "trend-pullback-v1"
    assert candidate["genome"] == {}

    hypothesis = candidate["hypothesis"]
    assert hypothesis["hypothesis_type"] == "feature_direction"
    assert hypothesis["feature"] == "support_15m_strength"
    assert hypothesis["direction"] == "higher_in_wins"
    assert hypothesis["observed_effect_size"] == "0.71"
    assert hypothesis["observed_consistency"] == "0.75"
    assert hypothesis["sample_size"] == 32
    assert hypothesis["authority_level"] == "none"

    experiment = hypothesis["suggested_experiment"]
    assert experiment["experiment_type"] == "parameter_sensitivity"
    assert experiment["parameter"] == (
        "trend_pullback.min_support_strength"
    )
    assert experiment["baseline"] is None
    assert experiment["proposed"] is None
    assert experiment["validation_required"] is True
    assert experiment["parameter_value_policy"] == (
        "not_selected_at_hypothesis_stage"
    )

    evidence = candidate["evidence"]
    assert evidence["source_analysis_run_id"] == str(RUN_ID)
    assert evidence["data_source"] == "paper"
    assert evidence["evidence_quality"] == "weak"
    assert evidence["provenance"]["execution_authority"] is False
    assert evidence["provenance"]["paper_mutation_allowed"] is False


def test_non_paper_analysis_cannot_build_post_trade_candidate() -> None:
    candidate = build_post_trade_candidate(
        analysis=_analysis(source="historical_validation"),
        analysis_run_id=RUN_ID,
    )
    assert candidate is None


def test_analysis_without_comparable_effect_skips_candidate() -> None:
    analysis = _analysis()
    analysis["feature_findings"] = [
        {
            "feature": "support_15m_strength",
            "winner_samples": 13,
            "loser_samples": 19,
            "effect_size": None,
            "direction": "higher_in_wins",
        }
    ]

    candidate = build_post_trade_candidate(
        analysis=analysis,
        analysis_run_id=RUN_ID,
    )
    assert candidate is None


def test_candidate_layer_has_no_execution_imports() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    paths = [
        backend_root / "app/services/post_trade_candidate.py",
        backend_root / "app/services/strategy_candidate_repository.py",
    ]
    forbidden_prefixes = (
        "app.services.execution",
        "app.services.paper",
        "app.services.colony_repository",
        "app.workers.colony",
    )

    imported: set[str] = set()
    for path in paths:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)

    assert not any(
        module.startswith(forbidden_prefixes)
        for module in imported
    )
