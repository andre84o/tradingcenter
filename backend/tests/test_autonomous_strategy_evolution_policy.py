from __future__ import annotations

import asyncio
from copy import deepcopy
from uuid import UUID, uuid4

import pytest

from app.services.agent_strategy import SEED_AGENT_GENOMES
from app.services.autonomous_strategy_evolution import (
    MUTATION_KIND_CATEGORICAL,
    MUTATION_KIND_NUMERIC,
    build_numeric_parameter_candidate,
    build_score_normalization_candidate,
    evaluate_paper_parent_consistency,
    process_analysis_for_strategy_evolution,
)
from app.services.strategy_baseline import get_strategy_baseline
from app.services.strategy_parameter_registry import (
    AUTONOMOUS_FORBIDDEN_PARAMETERS,
    autonomous_sweep_policy,
    is_autonomous_parameter_allowed,
)
from tests.autonomous_evolution_fixtures import (
    paper_analysis,
    paper_observations,
    robust_finding,
)


RUN_ID = UUID("11111111-1111-4111-8111-111111111111")


def _genome(lineage: str) -> dict:
    baseline = get_strategy_baseline(lineage)
    assert baseline is not None
    return deepcopy(baseline.genome)


def _numeric(lineage: str = "momentum-day", findings=None, **kwargs):
    genome = _genome(lineage)
    return build_numeric_parameter_candidate(
        analysis=paper_analysis(
            lineage=lineage,
            findings=findings
            if findings is not None
            else [robust_finding("entry_strategy_score")],
            **kwargs,
        ),
        analysis_run_id=RUN_ID,
        observations=paper_observations(genome),
        dataset_fingerprint="d" * 64,
    )


def test_robust_paper_evidence_builds_one_bounded_hypothesis() -> None:
    result = _numeric()

    assert result["status"] == "candidate"
    candidate = result["candidate"]
    block = candidate["hypothesis"]["autonomous_evolution"]
    assert block["mutation_kind"] == MUTATION_KIND_NUMERIC
    assert block["parameter"] == "entry_threshold"
    assert block["direction"] == "increase"
    assert block["parent"]["genome"] == _genome("momentum-day")
    assert len(block["parent"]["genome_fingerprint"]) == 64
    assert block["one_parameter_per_child"] is True
    assert block["live_authority"] is False
    assert block["execution_authority"] is False
    assert block["authority"]["challenger_creation"] is False
    assert block["authority"]["risk_guard_mutation"] is False
    # Values are never chosen at hypothesis stage.
    suggested = candidate["hypothesis"]["suggested_experiment"]
    assert suggested["proposed"] is None
    assert candidate["genome"] == {}
    assert block["selection"]["selection_trial_count"] >= 1


def test_hypothesis_identity_is_deterministic() -> None:
    first = _numeric()["candidate"]
    second = _numeric()["candidate"]
    assert (
        first["hypothesis_identity_fingerprint"]
        == second["hypothesis_identity_fingerprint"]
    )
    assert first["trigger_fingerprint"] == second["trigger_fingerprint"]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda f: f.update(winner_samples=3),
        lambda f: f.update(effect_size="0.05"),
        lambda f: f.update(direction_consistency="0.4"),
        lambda f: f["effectiveness"].update(rank_ic="-0.2"),
        lambda f: f["effectiveness"].update(partition_ic_count=1),
        lambda f: f["effectiveness"].update(status="insufficient_data"),
        lambda f: f.update(direction="no_difference"),
    ],
)
def test_weak_or_ambiguous_evidence_creates_nothing(mutate) -> None:
    finding = robust_finding("entry_strategy_score")
    mutate(finding)
    result = _numeric(findings=[finding])
    assert result["status"] == "skipped"
    assert result["reasons"] == ["no_robust_parameter_evidence"]


def test_insufficient_sample_fails_closed() -> None:
    result = _numeric(sample_size=12)
    assert result["status"] == "skipped"
    assert "insufficient_sample_size" in result["reasons"]


def test_paper_genome_must_match_frozen_parent() -> None:
    genome = _genome("momentum-day")
    drifted = deepcopy(genome)
    drifted["entry_threshold"] = 0.99
    consistency = evaluate_paper_parent_consistency(
        observations=paper_observations(drifted),
        parent_genome=genome,
    )
    assert consistency["consistent"] is False
    assert consistency["mismatched_parent_keys"] == ["entry_threshold"]

    result = build_numeric_parameter_candidate(
        analysis=paper_analysis(
            findings=[robust_finding("entry_strategy_score")]
        ),
        analysis_run_id=RUN_ID,
        observations=paper_observations(drifted),
    )
    assert result["status"] == "skipped"
    assert result["reasons"] == ["paper_genome_parent_mismatch"]


def test_component_weight_maps_only_to_reconstructable_quant() -> None:
    quant = _numeric(findings=[robust_finding("quant_component")])
    assert quant["status"] == "candidate"
    block = quant["candidate"]["hypothesis"]["autonomous_evolution"]
    assert block["parameter"] == "weights.quant"

    for feature in ("news_component", "macro_component"):
        result = _numeric(findings=[robust_finding(feature)])
        assert result["status"] == "skipped"
        rejected = result["evaluations"][0]
        assert (
            "historical_component_not_reconstructable"
            in rejected["reasons"]
        )


def test_timeframe_weight_requires_existing_runtime_key() -> None:
    momentum = _numeric(findings=[robust_finding("timeframe_score_5m")])
    assert (
        momentum["candidate"]["hypothesis"]["autonomous_evolution"][
            "parameter"
        ]
        == "timeframe_weights.5"
    )

    macro_swing = _numeric(
        lineage="macro-swing",
        findings=[robust_finding("timeframe_score_1m")],
    )
    assert macro_swing["status"] == "skipped"
    assert (
        "parameter_not_in_parent_genome"
        in macro_swing["evaluations"][0]["reasons"]
    )


def test_risk_parameters_are_never_autonomously_optimizable() -> None:
    for parameter in (
        "risk_per_trade_pct",
        "entry_cash_pct",
        "max_position_pct",
        "max_drawdown_pct",
    ):
        assert parameter in AUTONOMOUS_FORBIDDEN_PARAMETERS
        assert is_autonomous_parameter_allowed(parameter) is False
        assert autonomous_sweep_policy(parameter) is None
    # Unknown wildcard members and new keys are refused too.
    assert autonomous_sweep_policy("weights.sentiment") is None
    assert autonomous_sweep_policy("timeframe_weights.abc") is None
    assert autonomous_sweep_policy("weights.*") is None


def test_strategy_parameters_use_canonical_registry_bounds() -> None:
    for parameter, low, high in (
        ("entry_threshold", "0.05", "0.95"),
        ("min_confidence", "0.05", "0.95"),
        ("weights.quant", "0.10", "3.00"),
        ("timeframe_weights.15", "0.01", "1.00"),
        ("stop_loss_pct", "0.005", "0.15"),
        ("take_profit_rr", "1.0", "5.0"),
        ("cooldown_minutes", "5", "240"),
    ):
        policy = autonomous_sweep_policy(parameter)
        assert policy is not None
        assert str(policy["hard_min"]) == low
        assert str(policy["hard_max"]) == high


def test_score_normalization_candidate_only_for_replayable_contracts() -> None:
    momentum = build_score_normalization_candidate(
        analysis=paper_analysis(lineage="momentum-day"),
        analysis_run_id=RUN_ID,
        observations=paper_observations(_genome("momentum-day")),
    )
    assert momentum["status"] == "candidate"
    block = momentum["candidate"]["hypothesis"]["autonomous_evolution"]
    assert block["mutation_kind"] == MUTATION_KIND_CATEGORICAL
    assert block["direction"] == "active-contributors-v2"

    for lineage in ("balanced-day", "conservative-day", "macro-swing"):
        blocked = build_score_normalization_candidate(
            analysis=paper_analysis(lineage=lineage),
            analysis_run_id=RUN_ID,
            observations=paper_observations(_genome(lineage)),
        )
        assert blocked["status"] == "skipped"
        assert (
            "historical_replay_cannot_satisfy_required_components"
            in blocked["reasons"]
        )

    undiluted = build_score_normalization_candidate(
        analysis=paper_analysis(lineage="momentum-day"),
        analysis_run_id=RUN_ID,
        observations=paper_observations(
            _genome("momentum-day"),
            diluted=False,
        ),
    )
    assert undiluted["status"] == "skipped"
    assert "denominator_dilution_not_persistent" in undiluted["reasons"]


class _CandidateRepository:
    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}
        self.status_updates: list[dict] = []

    async def create_post_trade_candidate(self, **kwargs):
        key = str(kwargs["source_analysis_run_id"])
        if key in self.rows:
            return self.rows[key], False
        row = {
            "id": kwargs["candidate_id"],
            "status": "draft",
            "origin_type": "post_trade",
            "hypothesis": kwargs["hypothesis"],
            "evidence": kwargs["evidence"],
            "lineage": kwargs["lineage"],
        }
        self.rows[key] = row
        return row, True

    async def update_candidate_status(self, **kwargs):
        self.status_updates.append(kwargs)
        return None


class _EvolutionRepository:
    def __init__(self) -> None:
        self.runs: dict[str, dict] = {}

    async def get_parameter_hypothesis_run(
        self,
        *,
        hypothesis_identity_fingerprint,
    ):
        return self.runs.get(hypothesis_identity_fingerprint)

    async def enqueue_parameter_run(self, **kwargs):
        identity = kwargs["hypothesis_identity_fingerprint"]
        if identity in self.runs:
            return {**self.runs[identity], "reused": True}
        run = {
            "id": uuid4(),
            "status": "queued",
            "source_candidate_id": kwargs["source_candidate_id"],
            "evolution_track": "parameter_genome",
            **kwargs,
        }
        self.runs[identity] = run
        return {**run, "reused": False}


def _process(analysis_run_id, candidates, evolutions):
    genome = _genome("momentum-day")
    return asyncio.run(
        process_analysis_for_strategy_evolution(
            analysis=paper_analysis(
                findings=[robust_finding("entry_strategy_score")]
            ),
            analysis_run_id=analysis_run_id,
            observations=paper_observations(genome),
            dataset_fingerprint="e" * 64,
            candidate_repository=candidates,
            evolution_repository=evolutions,
        )
    )


def test_eligible_analysis_creates_exactly_one_candidate_and_run() -> None:
    candidates = _CandidateRepository()
    evolutions = _EvolutionRepository()

    first = _process(RUN_ID, candidates, evolutions)
    assert first["status"] == "queued"
    assert first["candidate_created"] is True
    assert first["live_authority"] is False
    assert len(candidates.rows) == 1
    assert len(evolutions.runs) == 1

    # Same analysis run again (restart / second worker cycle).
    again = _process(RUN_ID, candidates, evolutions)
    assert again["status"] == "duplicate_hypothesis"
    assert len(candidates.rows) == 1
    assert len(evolutions.runs) == 1

    # A *new* PAPER dataset repeating the same finding is a duplicate
    # hypothesis: no new candidate, no new historical run.
    newer = _process(uuid4(), candidates, evolutions)
    assert newer["status"] == "duplicate_hypothesis"
    assert len(candidates.rows) == 1
    assert len(evolutions.runs) == 1


def test_concurrent_duplicate_hypothesis_draft_is_archived() -> None:
    candidates = _CandidateRepository()
    evolutions = _EvolutionRepository()
    original = _process(RUN_ID, candidates, evolutions)
    assert original["status"] == "queued"

    # Simulate a race: the pre-check missed the queued run.
    async def race_lookup(**kwargs):
        return None

    evolutions.get_parameter_hypothesis_run = race_lookup
    raced = _process(uuid4(), candidates, evolutions)

    assert raced["status"] == "duplicate_hypothesis"
    assert len(evolutions.runs) == 1
    assert candidates.status_updates[-1]["status"] == "archived"


def test_seed_genomes_are_never_mutated_by_hypothesis_building() -> None:
    before = deepcopy(SEED_AGENT_GENOMES)
    for feature in (
        "entry_strategy_score",
        "quant_component",
        "timeframe_score_15m",
    ):
        _numeric(findings=[robust_finding(feature)])
    build_score_normalization_candidate(
        analysis=paper_analysis(lineage="momentum-day"),
        analysis_run_id=RUN_ID,
        observations=paper_observations(_genome("momentum-day")),
    )
    assert SEED_AGENT_GENOMES == before
