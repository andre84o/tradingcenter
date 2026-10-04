from __future__ import annotations

import ast
from pathlib import Path


def test_entry_baseline_exclusion_audit_runner_has_no_downstream_authority_imports() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    path = (
        backend_root
        / "scripts/run_entry_baseline_exclusion_audit.py"
    )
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
        "app.services.replay_take_profit_historical_runner",
    )
    assert not any(
        module.startswith(forbidden)
        for module in imported
    )


def test_entry_baseline_exclusion_audit_runner_requires_counterfactual_provenance() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    source = (
        backend_root
        / "scripts/run_entry_baseline_exclusion_audit.py"
    ).read_text(encoding="utf-8")

    assert "--entry-counterfactual-run-id" in source
    assert "Entry Counterfactual Research v1" in source
    assert "automatic_historical_run_allowed" in source


def test_entry_baseline_exclusion_audit_runner_does_not_start_downstream_work() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    source = (
        backend_root
        / "scripts/run_entry_baseline_exclusion_audit.py"
    ).read_text(encoding="utf-8")

    forbidden_calls = (
        "execute_walk_forward",
        "run_historical_validation_adapter",
        "create_post_trade_candidate_from_analysis",
        "build_post_trade_experiment_plans",
        "evaluate_learning_evidence",
        "promote",
    )
    assert not any(value in source for value in forbidden_calls)
