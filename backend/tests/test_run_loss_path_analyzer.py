from __future__ import annotations

import ast
from pathlib import Path


def test_loss_path_runner_has_no_candidate_or_execution_authority_imports() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    path = backend_root / "scripts/run_loss_path_analyzer.py"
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
        "app.services.execution",
        "app.services.paper",
        "app.workers.colony",
    )
    assert not any(
        module.startswith(forbidden)
        for module in imported
    )


def test_loss_path_runner_does_not_auto_start_downstream_stages() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    source = (
        backend_root / "scripts/run_loss_path_analyzer.py"
    ).read_text(encoding="utf-8")

    forbidden_calls = (
        "create_post_trade_candidate_from_analysis",
        "build_post_trade_experiment_plans",
        "run_historical_validation_adapter",
        "evaluate_learning_evidence",
    )
    assert not any(value in source for value in forbidden_calls)
