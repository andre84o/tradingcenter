from __future__ import annotations

import asyncio
from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.config import Settings
from app.domain.models import BacktestMode
from app.services.agent_strategy import SEED_AGENT_GENOMES
from app.services.autonomous_parameter_evolution import (
    AutonomousParameterEvolutionBlocked,
    build_experiment_plan,
    build_parameter_evolution_plan,
    changed_leaf_paths,
    numeric_sweep_values,
    run_parameter_evolution,
)
from app.services.autonomous_strategy_evolution import (
    build_numeric_parameter_candidate,
    build_score_normalization_candidate,
)
from app.services.knowledge_bank import canonical_fingerprint
from app.services.strategy_baseline import get_strategy_baseline
from app.services.strategy_parameter_registry import (
    AUTONOMOUS_MAX_SWEEP_VARIANTS,
    autonomous_sweep_policy,
)
from tests.autonomous_evolution_fixtures import (
    FakeResearchResultsRepository,
    genome_returns_executor,
    paper_analysis,
    paper_observations,
    robust_finding,
    walk_forward_summary,
)


def _settings(**overrides) -> Settings:
    values = {
        "database_backend": "postgres",
        "database_url": "postgresql://example/test",
        "market_data_symbols": "BTC/USD,ETH/USD",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def _genome(lineage: str) -> dict:
    baseline = get_strategy_baseline(lineage)
    assert baseline is not None
    return deepcopy(baseline.genome)


def _candidate(feature="entry_strategy_score", lineage="momentum-day"):
    if feature == "normalization":
        built = build_score_normalization_candidate(
            analysis=paper_analysis(lineage=lineage),
            analysis_run_id=uuid4(),
            observations=paper_observations(_genome(lineage)),
        )
    else:
        built = build_numeric_parameter_candidate(
            analysis=paper_analysis(
                lineage=lineage,
                findings=[robust_finding(feature)],
            ),
            analysis_run_id=uuid4(),
            observations=paper_observations(_genome(lineage)),
        )
    assert built["status"] == "candidate", built
    payload = built["candidate"]
    return {
        "id": payload["id"],
        "origin_type": "post_trade",
        "status": "draft",
        "lineage": payload["lineage"],
        "strategy_type": payload["strategy_type"],
        "hypothesis": payload["hypothesis"],
        "evidence": payload["evidence"],
        "genome": {},
    }


def test_numeric_sweep_is_registry_bounded_and_capped() -> None:
    for parameter, baseline, direction in (
        ("entry_threshold", Decimal("0.26"), "increase"),
        ("entry_threshold", Decimal("0.93"), "increase"),
        ("min_confidence", Decimal("0.06"), "decrease"),
        ("weights.quant", Decimal("2.95"), "increase"),
        ("timeframe_weights.1", Decimal("0.02"), "decrease"),
        ("cooldown_minutes", Decimal("20"), "increase"),
    ):
        policy = autonomous_sweep_policy(parameter)
        sweep = numeric_sweep_values(
            parameter=parameter,
            baseline=baseline,
            direction=direction,
            integer=parameter == "cooldown_minutes",
        )
        values = sweep["values"]
        assert values, parameter
        assert len(values) <= AUTONOMOUS_MAX_SWEEP_VARIANTS
        assert baseline not in values
        assert all(
            Decimal(str(policy["hard_min"]))
            <= value
            <= Decimal(str(policy["hard_max"]))
            for value in values
        ), parameter


def test_sweep_prefers_evidence_direction_with_one_control() -> None:
    sweep = numeric_sweep_values(
        parameter="entry_threshold",
        baseline=Decimal("0.26"),
        direction="increase",
    )
    values = sweep["values"]
    assert sum(1 for value in values if value > Decimal("0.26")) == 3
    assert sum(1 for value in values if value < Decimal("0.26")) == 1


def test_risk_parameter_sweep_is_refused() -> None:
    for parameter in (
        "risk_per_trade_pct",
        "entry_cash_pct",
        "max_position_pct",
        "max_drawdown_pct",
    ):
        with pytest.raises(AutonomousParameterEvolutionBlocked):
            numeric_sweep_values(
                parameter=parameter,
                baseline=Decimal("0.05"),
                direction="increase",
            )


@pytest.mark.parametrize(
    "feature,parameter",
    [
        ("entry_strategy_score", "entry_threshold"),
        ("entry_confidence", "min_confidence"),
        ("quant_component", "weights.quant"),
        ("timeframe_score_5m", "timeframe_weights.5"),
    ],
)
def test_every_child_changes_exactly_one_parameter(feature, parameter):
    seeds_before = deepcopy(SEED_AGENT_GENOMES)
    plan = build_parameter_evolution_plan(
        candidate=_candidate(feature),
        settings=_settings(),
    )
    parent = plan["parent"]["genome"]
    assert plan["variants"]
    for variant in plan["variants"]:
        assert changed_leaf_paths(parent, variant["genome"]) == [parameter]
        assert variant["mutation"]["changed_paths"] == [parameter]
        assert variant["genome_fingerprint"] != plan["parent"][
            "genome_fingerprint"
        ]
    # Parent and seeds stay immutable.
    assert canonical_fingerprint(parent) == plan["parent"][
        "genome_fingerprint"
    ]
    assert SEED_AGENT_GENOMES == seeds_before
    assert plan["authority"]["seed_genome_mutation"] is False
    assert plan["authority"]["live_authority"] is False
    assert plan["backtest_mode"] == "faithful"


def test_weight_mutation_changes_only_selected_weight() -> None:
    plan = build_parameter_evolution_plan(
        candidate=_candidate("quant_component"),
        settings=_settings(),
    )
    parent = plan["parent"]["genome"]
    for variant in plan["variants"]:
        child = variant["genome"]
        assert child["weights"]["quant"] != parent["weights"]["quant"]
        for key in ("news", "macro", "chief"):
            assert child["weights"][key] == parent["weights"][key]
        assert child["timeframe_weights"] == parent["timeframe_weights"]
        assert all(value > 0 for value in child["weights"].values())


def test_timeframe_weight_mutation_changes_only_selected_timeframe() -> None:
    plan = build_parameter_evolution_plan(
        candidate=_candidate("timeframe_score_15m"),
        settings=_settings(),
    )
    parent = plan["parent"]["genome"]
    for variant in plan["variants"]:
        child = variant["genome"]["timeframe_weights"]
        assert child["15"] != parent["timeframe_weights"]["15"]
        for key in ("1", "5", "60"):
            assert child[key] == parent["timeframe_weights"][key]
        assert set(child) == set(parent["timeframe_weights"])
        assert all(value > 0 for value in child.values())


def test_categorical_normalization_candidate_keeps_required_gate() -> None:
    plan = build_parameter_evolution_plan(
        candidate=_candidate("normalization"),
        settings=_settings(),
    )
    assert len(plan["variants"]) == 1
    variant = plan["variants"][0]
    assert changed_leaf_paths(
        plan["parent"]["genome"],
        variant["genome"],
    ) == ["score_normalization_policy"]
    assert (
        variant["genome"]["score_normalization_policy"]
        == "active-contributors-v2"
    )
    assert plan["mutation"]["required_component_gate"] == (
        "required-component-gate-v1"
    )


def test_categorical_candidate_refuses_macro_or_news_required_lineage() -> None:
    candidate = _candidate("normalization")
    block = candidate["hypothesis"]["autonomous_evolution"]
    baseline = get_strategy_baseline("balanced-day")
    block["parent"]["lineage"] = "balanced-day"
    block["parent"]["genome"] = deepcopy(baseline.genome)
    block["parent"]["genome_fingerprint"] = canonical_fingerprint(
        baseline.genome
    )
    candidate["lineage"] = "balanced-day"
    with pytest.raises(
        AutonomousParameterEvolutionBlocked,
        match="required-component",
    ):
        build_parameter_evolution_plan(
            candidate=candidate,
            settings=_settings(),
        )


def test_parent_drift_after_hypothesis_fails_closed() -> None:
    candidate = _candidate()
    block = candidate["hypothesis"]["autonomous_evolution"]
    block["parent"]["genome_fingerprint"] = "0" * 64
    with pytest.raises(AutonomousParameterEvolutionBlocked, match="drift"):
        build_parameter_evolution_plan(
            candidate=candidate,
            settings=_settings(),
        )


def test_discovery_and_holdout_halves_do_not_overlap() -> None:
    plan = build_parameter_evolution_plan(
        candidate=_candidate(),
        settings=_settings(),
    )
    discovery = plan["periods"]["discovery"]
    holdout = plan["periods"]["holdout"]
    assert discovery["evaluation_end"] == holdout["evaluation_start"]
    assert discovery["evaluation_start"] < discovery["evaluation_end"]
    for stage in ("discovery", "holdout"):
        for protocol in plan["validation_protocols"][stage].values():
            assert protocol["purge_minutes"] > 0
            assert protocol["embargo_days"] > 0


def test_experiment_identity_reuses_parent_baseline_across_candidates() -> None:
    first = build_parameter_evolution_plan(
        candidate=_candidate("entry_strategy_score"),
        settings=_settings(),
    )
    second = build_parameter_evolution_plan(
        candidate=_candidate("quant_component"),
        settings=_settings(),
    )
    one = build_experiment_plan(
        plan=first,
        stage="discovery",
        symbol="BTC/USD",
        variant=None,
        selection_trial_count=1,
    )
    two = build_experiment_plan(
        plan=second,
        stage="discovery",
        symbol="BTC/USD",
        variant=None,
        selection_trial_count=1,
    )
    assert one["experiment_fingerprint"] == two["experiment_fingerprint"]
    assert one["candidate_id"] is None
    assert one["experiment_type"] == "autonomous_parameter_evolution"


class _EvolutionRepository:
    def __init__(self) -> None:
        self.artifacts: dict[str, dict] = {}
        self.completed: list[dict] = []

    async def save_artifact(self, **kwargs):
        self.artifacts[kwargs["artifact_key"]] = deepcopy(kwargs["artifact"])
        return {}

    async def complete(self, **kwargs):
        self.completed.append(kwargs)
        return {}


class _CandidateRepository:
    def __init__(self, candidate) -> None:
        self.candidate = candidate
        self.updates: list[dict] = []

    async def get_candidate(self, *, candidate_id):
        return deepcopy(self.candidate)

    async def update_candidate_status(self, **kwargs):
        self.updates.append(kwargs)
        self.candidate["status"] = kwargs["status"]
        return self.candidate


def _returns_for(child_better: bool, *, broken_holdout: bool = False):
    parent_fp = canonical_fingerprint(_genome("momentum-day"))

    def returns_for(*, genome, symbol, evaluation_start):
        is_parent = canonical_fingerprint(genome) == parent_fp
        holdout = evaluation_start.year >= 2022
        base = ["0.5", "0.4", "0.6", "0.3", "0.5", "0.2"]
        if is_parent or not child_better:
            values = base if is_parent else [
                str(Decimal(v) - Decimal("0.3")) for v in base
            ]
        else:
            values = [str(Decimal(v) + Decimal("0.2")) for v in base]
        if broken_holdout and holdout and not is_parent:
            return walk_forward_summary(returns=values[:5])
        return walk_forward_summary(returns=values)

    return returns_for


def _run(candidate, returns_for, research=None, calls=None):
    research = research or FakeResearchResultsRepository()
    calls = calls if calls is not None else []
    evolution = _EvolutionRepository()
    candidates = _CandidateRepository(candidate)
    identity = candidate["hypothesis"]["autonomous_evolution"][
        "hypothesis_identity_fingerprint"
    ]
    result = asyncio.run(
        run_parameter_evolution(
            evolution_run={
                "id": uuid4(),
                "source_candidate_id": candidate["id"],
                "hypothesis_identity_fingerprint": identity,
            },
            settings=_settings(),
            worker_id="ci-research-runner",
            evolution_repository=evolution,
            candidate_repository=candidates,
            research_results_repository=research,
            learning_repository=SimpleNamespace(),
            evidence_repository=SimpleNamespace(),
            executor=genome_returns_executor(
                research_repository=research,
                returns_for=returns_for,
                calls=calls,
            ),
        )
    )
    return result, evolution, candidates, research, calls


def test_successful_sweep_confirms_child_on_holdout(monkeypatch) -> None:
    import app.services.autonomous_parameter_evolution as module

    async def fake_evidence(**kwargs):
        return {"status": "EVIDENCE_SUPPORTED", "evaluation_id": "1"}

    monkeypatch.setattr(module, "connect_evidence_policy", fake_evidence)
    candidate = _candidate()
    result, evolution, candidates, research, calls = _run(
        candidate,
        _returns_for(child_better=True),
    )

    assert result["classification"] == "SUCCESS"
    comparison = evolution.artifacts["p5_comparison"]
    assert comparison["decision"] == (
        "CHILD_CONFIRMED_ON_HOLDOUT_AGAINST_PARENT"
    )
    assert set(comparison["holdout_per_symbol"]) == {"BTC/USD", "ETH/USD"}
    assert comparison["regime_paired_deltas"]
    assert comparison["authority"]["challenger_creation"] is False
    assert comparison["authority"]["live_authority"] is False
    assert "p6_evidence_policy" in evolution.artifacts
    assert candidates.updates[-1]["status"] == "validated"
    summary = candidates.updates[-1]["validation_summary"]
    assert summary["final_status"] == "validated"
    assert set(summary["per_symbol"]) == {"BTC/USD", "ETH/USD"}
    assert all(call["backtest_mode"] == BacktestMode.FAITHFUL for call in calls)
    assert all(call["purge_minutes"] > 0 for call in calls)
    plan = evolution.artifacts["p1_plan"]
    variants = len(plan["variants"])
    # discovery: (parent + variants) per symbol; holdout: parent + winner.
    assert len(calls) == 2 * (1 + variants) + 2 * 2
    assert evolution.completed[-1]["projection_run_id"] is None


def test_failed_children_create_no_evidence_or_challenger_path() -> None:
    candidate = _candidate()
    result, evolution, candidates, _, _ = _run(
        candidate,
        _returns_for(child_better=False),
    )
    assert result["classification"] == "FAILED_SUCCESS_CRITERIA"
    assert evolution.artifacts["p3_selection"]["selected_variant_key"] is None
    assert "p4_holdout" not in evolution.artifacts
    assert "p6_evidence_policy" not in evolution.artifacts
    assert candidates.updates[-1]["status"] == "rejected"


def test_holdout_integrity_problem_is_inconclusive() -> None:
    candidate = _candidate()
    result, evolution, candidates, _, _ = _run(
        candidate,
        _returns_for(child_better=True, broken_holdout=True),
    )
    assert result["classification"] == "INCONCLUSIVE"
    assert "p6_evidence_policy" not in evolution.artifacts
    assert candidates.updates[-1]["status"] == "rejected"


def test_restart_reuses_completed_experiments(monkeypatch) -> None:
    import app.services.autonomous_parameter_evolution as module

    async def fake_evidence(**kwargs):
        return {"status": "NOT_ENOUGH_EVIDENCE"}

    monkeypatch.setattr(module, "connect_evidence_policy", fake_evidence)
    research = FakeResearchResultsRepository()
    calls: list[dict] = []
    first_candidate = _candidate()
    _run(
        deepcopy(first_candidate),
        _returns_for(child_better=True),
        research=research,
        calls=calls,
    )
    executed = len(calls)
    experiments = len(research.experiments)

    # Same run again after a restart: every experiment is reused.
    _run(
        deepcopy(first_candidate),
        _returns_for(child_better=True),
        research=research,
        calls=calls,
    )
    assert len(calls) == executed
    assert len(research.experiments) == experiments

    # A different hypothesis for the same lineage reuses the parent
    # baseline experiments instead of re-running history.
    _run(
        _candidate("quant_component"),
        _returns_for(child_better=False),
        research=research,
        calls=calls,
    )
    new_parent_runs = [
        call
        for call in calls[executed:]
        if call["genome_fingerprint"]
        == canonical_fingerprint(_genome("momentum-day"))
    ]
    assert new_parent_runs == []
