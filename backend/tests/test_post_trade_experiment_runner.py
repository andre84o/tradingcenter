from __future__ import annotations

import ast
import asyncio
import inspect
from pathlib import Path
from uuid import UUID

import pytest

from app.services.agent_strategy import SEED_AGENT_GENOMES
from app.services.post_trade_experiment_policy import (
    build_post_trade_experiment_plans,
)
from app.services.post_trade_experiment_runner import (
    ExperimentIdentityMismatch,
    verify_experiment_identity,
)
from app.services.walk_forward_runner import (
    _evaluate_window_job,
    build_feature_profile,
    execute_walk_forward,
    persist_research_window,
)


class _FailingRepository:
    async def upsert_window(self, **kwargs):
        raise ValueError("db write failed")


def test_walk_forward_worker_uses_frozen_genome() -> None:
    source = inspect.getsource(_evaluate_window_job)

    assert "load_research_timeframe_candles(" in source
    assert 'payload.get("genome")' in source
    assert "_resolve_genome" not in source
    assert 'execution_protocol["fee_bps"]' in source
    assert 'execution_protocol["history_candles"]' in source


def test_weighted_signal_require_profile_skips_persisted_structure() -> None:
    profile, skip_structure, skip_price_action = build_feature_profile(
        genome=SEED_AGENT_GENOMES[0],
        structure_cache_mode="require",
    )

    assert skip_structure == {15, 60}
    assert skip_price_action == set()
    assert profile == (
        "weighted_signal_v1:skip_ms=15,60:skip_pa="
    )


def test_weighted_signal_off_profile_keeps_full_structure() -> None:
    profile, skip_structure, skip_price_action = build_feature_profile(
        genome=SEED_AGENT_GENOMES[0],
        structure_cache_mode="off",
    )

    assert skip_structure == set()
    assert skip_price_action == set()
    assert profile == (
        "weighted_signal_v1:skip_ms=:skip_pa="
    )


def test_strict_persistence_raises() -> None:
    async def exercise() -> None:
        with pytest.raises(ValueError, match="db write failed"):
            await persist_research_window(
                _FailingRepository(),
                UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
                {"window": {"index": 1}},
                strict_persistence=True,
            )

    asyncio.run(exercise())


def test_best_effort_persistence_keeps_cli_behavior() -> None:
    async def exercise() -> None:
        await persist_research_window(
            _FailingRepository(),
            UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
            {"window": {"index": 1}},
            strict_persistence=False,
        )

    asyncio.run(exercise())


def test_cli_is_thin_and_does_not_duplicate_execution_engine() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    script = (
        backend_root / "scripts/run_walk_forward_benchmark.py"
    ).read_text(encoding="utf-8")

    assert "execute_walk_forward(" in script
    assert "ProcessPoolExecutor" not in script
    assert "prepare_multitimeframe_backtest" not in script
    assert "evaluate_walk_forward_window" not in script


def test_orchestrator_keeps_authority_boundary() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    path = (
        backend_root
        / "app/services/post_trade_experiment_runner.py"
    )
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)

    forbidden = (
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


def test_experiment_identity_verification_rejects_tampering() -> None:
    from app.config import Settings

    candidate = {
        "id": UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
        "origin_type": "post_trade",
        "status": "draft",
        "lineage": "trend-pullback-v1",
        "hypothesis": {
            "direction": "higher_in_wins",
            "suggested_experiment": {
                "parameter": (
                    "trend_pullback.min_support_strength"
                ),
            },
        },
        "evidence": {
            "symbol": "BTC/USD",
            "data_source": "paper",
        },
    }
    plan = build_post_trade_experiment_plans(
        candidate=candidate,
        settings=Settings(),
    )[1]
    experiment = {
        "config_snapshot": dict(plan["config_snapshot"]),
    }

    verify_experiment_identity(
        experiment=experiment,
        plan=plan,
    )

    experiment["config_snapshot"] = dict(
        experiment["config_snapshot"]
    )
    experiment["config_snapshot"]["experiment_fingerprint"] = (
        "0" * 64
    )
    with pytest.raises(ExperimentIdentityMismatch):
        verify_experiment_identity(
            experiment=experiment,
            plan=plan,
        )


def test_shared_runner_accepts_explicit_backtest_mode() -> None:
    source = inspect.getsource(execute_walk_forward)

    assert "backtest_mode: BacktestMode | str" in source
    assert "BacktestMode(str(backtest_mode))" in source


def test_post_trade_orchestrator_uses_frozen_experiment_mode() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    source = (
        backend_root
        / "app/services/post_trade_experiment_runner.py"
    ).read_text(encoding="utf-8")

    assert 'backtest_mode=str(experiment["mode"])' in source
    assert "selection_trial_count=max(1, len(plans))" in source
