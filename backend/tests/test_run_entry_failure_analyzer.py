from __future__ import annotations

import ast
from pathlib import Path


def test_entry_failure_runner_has_no_downstream_authority_imports() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    path = backend_root / "scripts/run_entry_failure_analyzer.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))

    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)

    forbidden = (
        "app.services.post_trade_candidate",
        "app.services.post_trade_experiment",
        "app.services.historical_validation",
        "app.services.evidence_policy",
        "app.services.challenger",
        "app.services.paper",
        "app.workers.colony",
    )
    assert not any(
        module.startswith(forbidden)
        for module in imported
    )


def test_entry_failure_runner_requires_frozen_loss_path_source() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    source = (
        backend_root / "scripts/run_entry_failure_analyzer.py"
    ).read_text(encoding="utf-8")

    assert "--loss-path-run-id" in source
    assert "NO_OPPORTUNITY_LOSS" in source
    assert "future_entry_features_allowed" in source
    assert '"authority": "observation_only"' in source


def test_entry_failure_runner_does_not_start_large_historical_work() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    source = (
        backend_root / "scripts/run_entry_failure_analyzer.py"
    ).read_text(encoding="utf-8")

    forbidden_calls = (
        "execute_walk_forward",
        "run_historical_validation_adapter",
        "build_post_trade_experiment_plans",
        "create_post_trade_candidate_from_analysis",
        "evaluate_learning_evidence",
        "promote",
    )
    assert not any(value in source for value in forbidden_calls)
