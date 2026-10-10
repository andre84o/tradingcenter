"""Unattended loss research cannot replay 2019-2026 with three workers.

The production evidence floors are left intact; these are plan-only tests,
not historical experiments. No broker, database or network calls.
"""
from __future__ import annotations

import asyncio
from datetime import date
from uuid import uuid4

import pytest

from app.config import Settings
from app.services.autonomous_parameter_evolution import (
    AutonomousParameterEvolutionBlocked,
    _run_experiment,
    build_parameter_evolution_plan,
)
from app.services.autonomous_strategy_evolution import (
    build_loss_only_parameter_candidate,
)
from tests.autonomous_evolution_fixtures import walk_forward_summary
from tests.test_autonomous_loss_research import _analysis, _loss_sample


def _settings(**overrides):
    kwargs = dict(
        database_backend="postgres",
        database_url="postgresql://example/test",
        learning_enabled=True,
        learning_auto_paper_analysis_enabled=True,
        learning_auto_strategy_evolution_enabled=True,
        learning_auto_loss_research_enabled=True,
        research_walk_forward_workers=3,
        research_validation_start_date="2019-01-01",
        research_validation_end_date="2026-07-01",
        research_walk_forward_train_days=365,
        research_walk_forward_test_days=90,
        research_challenger_min_windows=4,
    )
    kwargs.update(overrides)
    return Settings(_env_file=None, **kwargs)


def _candidate():
    built = build_loss_only_parameter_candidate(
        analysis=_analysis(),
        analysis_run_id=uuid4(),
        observations=_loss_sample(count=23),
        dataset_fingerprint="same-23-losses",
    )
    assert built["status"] == "candidate"
    return {
        **built["candidate"],
        "origin_type": "post_trade",
        "status": "draft",
    }


def test_loss_research_does_not_use_seven_year_window_or_three_workers():
    settings = _settings()
    plan = build_parameter_evolution_plan(candidate=_candidate(), settings=settings)
    budget = plan["research_budget"]
    assert budget["max_variants"] == 1
    assert budget["max_walk_forward_workers"] == 1
    assert plan["selection_trial_count"] == len(plan["variants"]) == 1
    assert len(plan["mutation"]["values"]) == 1
    assert plan["mutation"]["budget_selection_rule"] == (
        "first_in_bounds_observed_direction_variant"
    )
    assert len(plan["symbols"]) == 2  # no cherry-picking just BTC
    assert plan["research_trigger"] == "loss_only_cost_aware_entry_quality_v1"
    minimum_days_per_stage = 365 + 90 * 4
    first = date.fromisoformat(plan["periods"]["discovery"]["evaluation_start"][:10])
    mid = date.fromisoformat(plan["periods"]["discovery"]["evaluation_end"][:10])
    holdout_start = date.fromisoformat(plan["periods"]["holdout"]["evaluation_start"][:10])
    end = date.fromisoformat(plan["periods"]["holdout"]["evaluation_end"][:10])
    assert first >= date(2022, 1, 1)
    assert end == date(2026, 7, 1)
    assert holdout_start == mid
    assert (mid - first).days >= minimum_days_per_stage
    assert (end - mid).days >= minimum_days_per_stage
    assert settings.research_validation_start_date == "2019-01-01"
    assert settings.research_walk_forward_workers == 3


def test_loss_research_requires_separate_enabled_flag():
    candidate = _candidate()
    with pytest.raises(AutonomousParameterEvolutionBlocked, match="loss_only_research_disabled"):
        build_parameter_evolution_plan(
            candidate=candidate,
            settings=_settings(learning_auto_loss_research_enabled=False),
        )


def test_too_short_loss_history_fails_closed_without_lifting_evidence_floor():
    with pytest.raises(
        AutonomousParameterEvolutionBlocked,
        match="loss_only_bounded_window_cannot_meet_unchanged_evidence_floors",
    ):
        build_parameter_evolution_plan(
            candidate=_candidate(),
            settings=_settings(research_validation_start_date="2025-01-01"),
        )


def test_bounded_loss_only_experiment_uses_one_worker(monkeypatch):
    import app.services.autonomous_parameter_evolution as module

    plan = build_parameter_evolution_plan(candidate=_candidate(), settings=_settings())
    calls = []

    async def fake_execute(**kwargs):
        calls.append(kwargs)
        return {
            "summary": walk_forward_summary(returns=["0.5"] * 4),
            "persisted_experiment": {"experiment_id": str(uuid4()), "reused": False},
        }

    async def unused_executor(**kwargs):
        raise AssertionError("runner should use persisted wrapper")

    monkeypatch.setattr(module, "execute_persisted_experiment_plan", fake_execute)
    result = asyncio.run(_run_experiment(
        plan=plan, stage="discovery", symbol="BTC/USD", variant=None,
        selection_trial_count=1, settings=_settings(),
        research_results_repository=object(), executor=unused_executor,
    ))
    assert result["summary"]
    assert len(calls) == 1
    assert calls[0]["execution_kwargs"]["workers"] == 1
