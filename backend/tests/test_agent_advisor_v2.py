import asyncio
import copy
import os
from uuid import uuid4
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

from fastapi.testclient import TestClient

import app.main as main_module
from app.ai.catalog import estimate_cost_usd, get_model_spec
from app.ai.providers import ProviderResult, anthropic_request_body
from app.config import Settings
from app.dependencies.auth import require_authenticated_user
from app.main import app
from app.services.agent_advisor import build_agent_advisor_report
from app.services.agent_advisor_ai import (
    AdvisorSynthesisError,
    SYNTHESIS_VERSION,
    build_synthesis_prompt,
    semantic_fingerprint,
    synthesize_advisor_report,
    validate_synthesis,
)
from app.services.agent_advisor_queue import (
    AdvisorQueueBlocked,
    queue_recommendation_validation,
)
from app.services.agent_advisor_statistics import (
    TIER_INDICATIVE,
    TIER_OBSERVATION,
    TIER_SUPPORTED,
    mean_test,
    proportion_test,
)
from app.services.agent_root_cause import (
    MATHEMATICALLY_UNREACHABLE,
    MISSING_AI_COMPONENT,
    NEUTRAL_MARKET_SIGNAL,
    RISK_GUARD_BLOCK,
    SAFETY_FILTER_BLOCK,
    WEAK_SIGNAL,
    analyze_agent_root_cause,
    compare_normalization,
)
from app.services.agent_strategy import SEED_AGENT_GENOMES
from app.services.autonomous_strategy_evolution import (
    ADVISOR_CANDIDATE_CREATED_BY,
    MUTATION_KIND_NUMERIC,
    build_advisor_parameter_candidate,
    genome_fingerprint,
    hypothesis_identity,
)
from app.services.autonomous_parameter_evolution import (
    build_parameter_evolution_plan,
)
from app.services.strategy_baseline import get_strategy_baseline

from tests.test_agent_advisor import (
    AGENT_ID,
    ALL_FLAGS_ON,
    NOW,
    _agent,
    _evidence,
    _outcome,
)


SEED = next(g for g in SEED_AGENT_GENOMES if g["lineage"] == "momentum-day")


def _seed_agent(**overrides):
    genome = {k: v for k, v in SEED.items() if k != "lineage"}
    agent = _agent(
        genome=genome,
        entry_threshold=genome["entry_threshold"],
        min_confidence=genome["min_confidence"],
        stop_loss_pct=genome["stop_loss_pct"],
        take_profit_rr=genome["take_profit_rr"],
        exit_threshold=genome["exit_threshold"],
    )
    agent.update(overrides)
    return agent


def _hold_rows(n: int):
    return [
        {
            "agent_id": AGENT_ID,
            "symbol": "BTC/USD",
            "requested_action": "hold",
            "approved": False,
            "reason": "strategy_hold",
            "n": n,
            "last_at": NOW,
        }
    ]


def _decision_rows(*, decisions: int, max_score: str, p90: str, buy_signals: int = 0, htf: int = 0, critic: int = 0):
    return [
        {
            "agent_id": AGENT_ID,
            "symbol": "BTC/USD",
            "decisions": decisions,
            "buy_signals": buy_signals,
            "max_score": Decimal(max_score),
            "p90_score": Decimal(p90),
            "critic_vetoes": critic,
            "higher_timeframe_vetoes": htf,
            "required_component_vetoes": 0,
        }
    ]


def _buckets(distribution: dict[str, int]):
    return [
        {"agent_id": AGENT_ID, "score": Decimal(score), "n": count}
        for score, count in distribution.items()
    ]


def _policy_rows(*, legacy_max: str, v2_max: str, threshold: str, missing: list[str] | None = None):
    missing = missing or []
    return {
        "legacy_retained_v1": {
            "max_reachable_buy_score": float(legacy_max),
            "threshold_margin": float(Decimal(legacy_max) - Decimal(threshold)),
            "buy_reachable": Decimal(legacy_max) >= Decimal(threshold),
            "reachability_status": "STRUCTURALLY_UNREACHABLE",
            "classification": "mathematically_unreachable",
            "blocking_gate_by_symbol": {"BTC/USD": "structural_max_below_threshold"},
            "required_component_gate": {"mode": "observe_only", "passed": not missing, "missing_required_components": missing},
        },
        "active_contributors_v2": {
            "max_reachable_buy_score": float(v2_max),
            "threshold_margin": float(Decimal(v2_max) - Decimal(threshold)),
            "buy_reachable": Decimal(v2_max) >= Decimal(threshold),
            "reachability_status": "CURRENTLY_REACHABLE",
            "classification": "ready",
            "blocking_gate_by_symbol": {"BTC/USD": "none"},
            "required_component_gate": {"mode": "enforced", "passed": not missing, "missing_required_components": missing},
        },
    }


def _agent_row(report):
    return report["agents"][0]


# ---------------------------------------------------------------------------
# statistics
# ---------------------------------------------------------------------------


def test_statistics_tiers_separate_observation_from_support() -> None:
    assert mean_test([-0.4, -0.5, -0.3])["tier"] == TIER_OBSERVATION
    noisy = [-0.5, 0.4, -0.6, 0.1, -0.7, -0.2, -0.9, 0.3, -0.4, -0.6, -0.5, -0.3]
    assert mean_test(noisy)["tier"] == TIER_INDICATIVE
    assert mean_test(noisy * 3)["tier"] == TIER_SUPPORTED
    assert proportion_test(4, 6)["tier"] == TIER_OBSERVATION
    assert proportion_test(9, 10)["tier"] == TIER_INDICATIVE
    assert proportion_test(40, 50)["tier"] == TIER_SUPPORTED


def test_profitability_findings_carry_tier_and_domain() -> None:
    outcomes = [
        _outcome(outcome="loss", net="-3", ret="-1.2", mfe="0.2", index=i)
        for i in range(40)
    ]
    report = build_agent_advisor_report(_evidence(outcomes=outcomes))
    finding = next(f for f in report["findings"] if f["code"] == "entries_without_opportunity")
    assert finding["evidence_tier"] == TIER_SUPPORTED
    assert finding["problem_domain"] == "entry"
    assert finding["evidence"]["statistics"]["wilson_lower"] > 0.5
    losing = next(f for f in report["findings"] if f["code"] == "agent_losing_money")
    assert losing["evidence_tier"] == TIER_SUPPORTED
    assert _agent_row(report)["evidence_status"]["statistically_supported_findings"] >= 2


# ---------------------------------------------------------------------------
# root cause
# ---------------------------------------------------------------------------


def test_normalization_comparison_proves_gate_enforced_under_v2() -> None:
    genome = {k: v for k, v in SEED.items() if k != "lineage"}
    balanced = next(g for g in SEED_AGENT_GENOMES if g["lineage"] == "balanced-day")
    rows = _policy_rows(legacy_max="0.20", v2_max="0.60", threshold="0.34", missing=["macro"])
    result = compare_normalization(
        genome=dict(balanced),
        legacy=rows["legacy_retained_v1"],
        v2=rows["active_contributors_v2"],
        contribution_available={"quant": True, "news": False, "macro": False},
    )
    assert result["required_component_gate_under_v2"]["mode"] == "enforced"
    assert result["required_component_gate_under_v2"]["missing_required_components"] == ["macro"]
    assert result["v2_unlocks_score_threshold"] is True
    assert result["v2_blocked_by_required_gate"] is True
    assert result["v2_unlocks_buy"] is False
    assert result["safety_check"]["normalization_cannot_bypass_required_components"] is True

    ok = compare_normalization(
        genome=dict(SEED),
        legacy=_policy_rows(legacy_max="0.20", v2_max="0.60", threshold="0.26")["legacy_retained_v1"],
        v2=_policy_rows(legacy_max="0.20", v2_max="0.60", threshold="0.26")["active_contributors_v2"],
        contribution_available={"quant": True, "news": False, "macro": False},
    )
    assert ok["v2_unlocks_buy"] is True


def test_root_cause_distinguishes_weak_signal_from_neutral_market() -> None:
    weak = analyze_agent_root_cause(
        agent=_seed_agent(reachability={"classification": "reachable_but_currently_below_threshold", "buy_reachable": True, "blocking_gate_by_symbol": {"BTC/USD": "score_below_threshold"}}),
        risk={"evaluations": 300, "buy_requests": 0, "approved_entries": 0, "rejected_entry_reasons": {}},
        decisions=_decision_rows(decisions=300, max_score="0.21", p90="0.12")[0],
        buckets=_buckets({"0.10": 250, "0.21": 10, "0.22": 40}),
        components={"quant": {"contribution_available": True}},
        colony_fresh=True,
    )
    assert weak["classification"] == WEAK_SIGNAL
    assert weak["confidence"] == "high"
    assert weak["threshold_analysis"]["near_misses_within_0_05"] == 50
    assert weak["gate_integrity_ok"] is True

    neutral = analyze_agent_root_cause(
        agent=_seed_agent(reachability={"classification": "legitimately_hold", "buy_reachable": True, "current_state_max_score": 0.2, "blocking_gate_by_symbol": {"BTC/USD": "current_component_state"}}),
        risk={"evaluations": 300, "buy_requests": 0, "approved_entries": 0, "rejected_entry_reasons": {}},
        decisions=_decision_rows(decisions=300, max_score="0.15", p90="0.10")[0],
        buckets=[],
        components={"quant": {"contribution_available": True}, "macro": {"contribution_available": True}},
        colony_fresh=True,
    )
    assert neutral["classification"] == NEUTRAL_MARKET_SIGNAL


def test_root_cause_classifies_filters_missing_components_and_unreachable() -> None:
    filtered = analyze_agent_root_cause(
        agent=_seed_agent(reachability={"classification": "legitimately_hold", "buy_reachable": True, "blocking_gate_by_symbol": {"BTC/USD": "higher_timeframe_filter:bias_not_allowed"}}),
        risk={"evaluations": 100, "buy_requests": 0, "approved_entries": 0, "rejected_entry_reasons": {}},
        decisions=_decision_rows(decisions=100, max_score="0.40", p90="0.30", htf=9, critic=1)[0],
        buckets=[],
        components={"quant": {"contribution_available": True}},
        colony_fresh=True,
    )
    assert filtered["classification"] == SAFETY_FILTER_BLOCK
    assert filtered["blockers"] == ["critic_veto", "higher_timeframe_veto"]

    missing = analyze_agent_root_cause(
        agent=_seed_agent(reachability={"classification": "component_blocked", "buy_reachable": True, "required_component_gate": {"mode": "enforced", "missing_required_components": ["macro"]}, "blocking_gate_by_symbol": {"BTC/USD": "required_component:macro"}}),
        risk={"evaluations": 100, "buy_requests": 0, "approved_entries": 0, "rejected_entry_reasons": {}},
        decisions=_decision_rows(decisions=100, max_score="0.10", p90="0.05")[0],
        buckets=[],
        components={"quant": {"contribution_available": True}, "macro": {"contribution_available": False}},
        colony_fresh=True,
    )
    assert missing["classification"] == MISSING_AI_COMPONENT
    assert missing["blockers"] == ["required_component:macro"]

    unreachable = analyze_agent_root_cause(
        agent=_seed_agent(
            reachability={"classification": "mathematically_unreachable", "buy_reachable": False, "max_reachable_buy_score": 0.2, "blocking_gate_by_symbol": {"BTC/USD": "structural_max_below_threshold"}},
            normalization_comparison=_policy_rows(legacy_max="0.20", v2_max="0.60", threshold="0.26"),
        ),
        risk={"evaluations": 100, "buy_requests": 0, "approved_entries": 0, "rejected_entry_reasons": {}},
        decisions=_decision_rows(decisions=100, max_score="0.10", p90="0.05")[0],
        buckets=[],
        components={"quant": {"contribution_available": True}, "macro": {"contribution_available": False}, "news": {"contribution_available": False}},
        colony_fresh=True,
    )
    assert unreachable["classification"] == MATHEMATICALLY_UNREACHABLE
    assert unreachable["normalization"]["v2_unlocks_buy"] is True
    assert set(unreachable["weighted_unavailable_components"]) == {"news", "macro"}


def test_root_cause_flags_genome_min_confidence_mismatch() -> None:
    cause = analyze_agent_root_cause(
        agent=_seed_agent(min_confidence=0.40, genome={**{k: v for k, v in SEED.items() if k != "lineage"}, "min_confidence": 0.40}),
        risk={"evaluations": 100, "buy_requests": 12, "approved_entries": 0, "rejected_entry_reasons": {"confidence_below_threshold": 12}},
        decisions=_decision_rows(decisions=100, max_score="0.33", p90="0.20", buy_signals=12)[0],
        buckets=[],
        components={"quant": {"contribution_available": True}},
        colony_fresh=True,
    )
    assert cause["classification"] == RISK_GUARD_BLOCK
    assert "genome:min_confidence_above_entry_threshold" in cause["blockers"]
    assert cause["threshold_analysis"]["min_confidence_above_entry_threshold"] is True


# ---------------------------------------------------------------------------
# recommendations
# ---------------------------------------------------------------------------


def test_weak_signal_recommendation_matches_autonomous_identity() -> None:
    evidence = _evidence(
        agents=[_seed_agent(reachability={"classification": "reachable_but_currently_below_threshold", "buy_reachable": True, "blocking_gate_by_symbol": {"BTC/USD": "score_below_threshold"}})],
        risk_reasons=_hold_rows(300),
        decision_stats=_decision_rows(decisions=300, max_score="0.21", p90="0.12"),
        decision_scores=_buckets({"0.10": 250, "0.21": 10, "0.25": 40}),
        settings={**ALL_FLAGS_ON, "advisor_validation_queue_enabled": True},
    )
    report = build_agent_advisor_report(evidence)
    row = _agent_row(report)
    assert row["root_cause"]["classification"] == WEAK_SIGNAL
    rec = next(r for r in row["recommendations"] if r["code"] == "test_lower_entry_threshold")
    baseline = get_strategy_baseline("momentum-day")
    expected = hypothesis_identity(
        lineage="momentum-day",
        parent_genome_fingerprint=genome_fingerprint(baseline.genome),
        mutation_kind=MUTATION_KIND_NUMERIC,
        parameter="entry_threshold",
        direction="decrease",
    )
    assert rec["validation"]["hypothesis_identity_fingerprint"] == expected
    assert rec["validation"]["mechanism"] == "autonomous_parameter_track"
    assert rec["validation"]["status"] == "not_queued"
    assert rec["validation"]["queueable"] is True
    assert rec["proposed_change"]["candidate_values"]
    assert all(Decimal(v) < Decimal("0.26") for v in rec["proposed_change"]["candidate_values"][:3])
    crossing = rec["expected_effect"]["estimate"]
    assert crossing["0.247"] == 40
    assert rec["authority"]["automatic_genome_mutation"] is False
    assert rec in report["recommendations"]


def test_recommendation_links_existing_validation_run_and_blocks_mutated_genomes() -> None:
    baseline = get_strategy_baseline("momentum-day")
    identity = hypothesis_identity(
        lineage="momentum-day",
        parent_genome_fingerprint=genome_fingerprint(baseline.genome),
        mutation_kind=MUTATION_KIND_NUMERIC,
        parameter="entry_threshold",
        direction="decrease",
    )
    runs = [{
        "run_id": UUID("44444444-4444-4444-8444-444444444444"),
        "run_status": "completed",
        "stage": "completed",
        "hypothesis_identity_fingerprint": identity,
        "source_candidate_id": UUID("55555555-5555-4555-8555-555555555555"),
        "candidate_status": "rejected",
        "final_status": "rejected",
        "parameter": "entry_threshold",
        "direction": "decrease",
        "created_by": ADVISOR_CANDIDATE_CREATED_BY,
    }]
    report = build_agent_advisor_report(_evidence(
        agents=[_seed_agent(reachability={"classification": "reachable_but_currently_below_threshold", "buy_reachable": True, "blocking_gate_by_symbol": {"BTC/USD": "score_below_threshold"}})],
        risk_reasons=_hold_rows(300),
        decision_stats=_decision_rows(decisions=300, max_score="0.21", p90="0.12"),
        decision_scores=[],
        validation_runs=runs,
        settings={**ALL_FLAGS_ON, "advisor_validation_queue_enabled": True},
    ))
    rec = next(r for r in _agent_row(report)["recommendations"] if r["code"] == "test_lower_entry_threshold")
    assert rec["validation"]["status"] == "rejected"
    assert rec["validation"]["run_id"] == "44444444-4444-4444-8444-444444444444"
    assert rec["validation"]["queueable"] is False

    mutated = _seed_agent(reachability={"classification": "reachable_but_currently_below_threshold", "buy_reachable": True, "blocking_gate_by_symbol": {"BTC/USD": "score_below_threshold"}})
    mutated["genome"]["cooldown_minutes"] = 99
    report = build_agent_advisor_report(_evidence(
        agents=[mutated],
        risk_reasons=_hold_rows(300),
        decision_stats=_decision_rows(decisions=300, max_score="0.21", p90="0.12"),
        decision_scores=[],
        settings={**ALL_FLAGS_ON, "advisor_validation_queue_enabled": True},
    ))
    rec = next(r for r in _agent_row(report)["recommendations"] if r["code"] == "test_lower_entry_threshold")
    assert rec["validation"]["queueable"] is False
    assert any(b.startswith("agent_genome_differs_from_seed_parent:cooldown_minutes") for b in rec["validation"]["blockers"])


def test_unreachable_agent_gets_v2_candidate_only_when_gate_allows() -> None:
    base = dict(
        risk_reasons=_hold_rows(100),
        decision_stats=_decision_rows(decisions=100, max_score="0.10", p90="0.05"),
        decision_scores=[],
        components={"quant": {"availability": "available", "contribution_available": True}, "macro": {"availability": "missing", "contribution_available": False}, "news": {"availability": "disabled", "contribution_available": False}},
        settings={**ALL_FLAGS_ON, "advisor_validation_queue_enabled": True},
    )
    momentum = build_agent_advisor_report(_evidence(agents=[_seed_agent(
        reachability={"classification": "mathematically_unreachable", "buy_reachable": False, "max_reachable_buy_score": 0.2, "blocking_gate_by_symbol": {"BTC/USD": "structural_max_below_threshold"}},
        normalization_comparison=_policy_rows(legacy_max="0.20", v2_max="0.60", threshold="0.26"),
    )], **base))
    rec = next(r for r in _agent_row(momentum)["recommendations"] if r["code"] == "test_active_contributors_v2_normalization")
    assert rec["proposed_change"]["kind"] == "categorical_score_normalization"
    assert rec["validation"]["queueable"] is True

    balanced_genome = {k: v for k, v in next(g for g in SEED_AGENT_GENOMES if g["lineage"] == "balanced-day").items() if k != "lineage"}
    balanced = build_agent_advisor_report(_evidence(agents=[_agent(
        lineage="balanced-day", genome=balanced_genome, entry_threshold=0.34, min_confidence=0.34,
        reachability={"classification": "mathematically_unreachable", "buy_reachable": False, "max_reachable_buy_score": 0.2, "blocking_gate_by_symbol": {"BTC/USD": "structural_max_below_threshold"}},
        normalization_comparison=_policy_rows(legacy_max="0.20", v2_max="0.60", threshold="0.34", missing=["macro"]),
    )], **base))
    codes = {r["code"] for r in _agent_row(balanced)["recommendations"]}
    assert "test_active_contributors_v2_normalization" not in codes
    assert "restore_weighted_components" in codes


def test_profitability_recommendations_use_registry_bounds_and_tiers() -> None:
    outcomes = [
        _outcome(outcome="loss", net="-2", ret="-0.8", mfe="1.5", exit_reason="score_exit", index=i)
        for i in range(35)
    ] + [
        _outcome(outcome="win", net="3", ret="1.4", mfe="2.0", exit_reason="take_profit_exit", index=40 + i)
        for i in range(15)
    ]
    report = build_agent_advisor_report(_evidence(
        agents=[_seed_agent()],
        outcomes=outcomes,
        settings={**ALL_FLAGS_ON, "advisor_validation_queue_enabled": True},
    ))
    rec = next(r for r in _agent_row(report)["recommendations"] if r["code"] == "test_lower_take_profit_rr")
    assert rec["problem_domain"] == "exit"
    assert rec["evidence_tier"] == TIER_SUPPORTED
    assert rec["proposed_change"]["parameter"] == "take_profit_rr"
    assert rec["proposed_change"]["registry_bounds"] is not None
    assert rec["validation"]["queueable"] is True
    assert rec["insufficient_evidence"] is False


def test_recommendations_are_marked_insufficient_on_small_samples() -> None:
    outcomes = [
        _outcome(outcome="loss", net="-2", ret="-0.8", mfe="1.5", exit_reason="score_exit", index=i)
        for i in range(6)
    ]
    report = build_agent_advisor_report(_evidence(agents=[_seed_agent()], outcomes=outcomes))
    rec = next(r for r in _agent_row(report)["recommendations"] if r["code"] == "test_lower_take_profit_rr")
    assert rec["evidence_tier"] == TIER_OBSERVATION
    assert rec["insufficient_evidence"] is True
    assert rec["validation"]["queue_enabled"] is False


# ---------------------------------------------------------------------------
# queue service and candidate builder
# ---------------------------------------------------------------------------


def _queueable_recommendation():
    report = build_agent_advisor_report(_evidence(
        agents=[_seed_agent(reachability={"classification": "reachable_but_currently_below_threshold", "buy_reachable": True, "blocking_gate_by_symbol": {"BTC/USD": "score_below_threshold"}})],
        risk_reasons=_hold_rows(300),
        decision_stats=_decision_rows(decisions=300, max_score="0.21", p90="0.12"),
        decision_scores=[],
        settings={**ALL_FLAGS_ON, "advisor_validation_queue_enabled": True},
    ))
    return next(r for r in report["recommendations"] if r["code"] == "test_lower_entry_threshold")


def test_advisor_candidate_is_accepted_by_runner_plan_builder() -> None:
    rec = _queueable_recommendation()
    built = build_advisor_parameter_candidate(
        lineage="momentum-day", mutation_kind=MUTATION_KIND_NUMERIC,
        parameter="entry_threshold", direction="decrease", recommendation=rec,
    )
    assert built["status"] == "candidate"
    candidate = built["candidate"]
    assert candidate["hypothesis_identity_fingerprint"] == rec["validation"]["hypothesis_identity_fingerprint"]
    assert candidate["evidence"]["provenance"]["created_by"] == ADVISOR_CANDIDATE_CREATED_BY
    assert candidate["hypothesis"]["autonomous_evolution"]["source_analysis_run_id"] is None
    row = {**candidate, "origin_type": "post_trade", "status": "draft"}
    plan = build_parameter_evolution_plan(candidate=row, settings=Settings(_env_file=None))
    assert plan["mutation"]["parameter"] == "entry_threshold"
    assert len(plan["variants"]) <= 4
    assert all(v["mutation"]["changed_paths"] == ["entry_threshold"] for v in plan["variants"])
    assert plan["provider_calls_required"] == 0


class FakeCandidateRepository:
    def __init__(self):
        self.created = []

    async def create_advisor_candidate(self, **kwargs):
        self.created.append(kwargs)
        return {"id": kwargs["candidate_id"], **kwargs}, True


class FakeEvolutionRepository:
    def __init__(self, existing=None):
        self.existing = existing
        self.enqueued = []

    async def get_parameter_hypothesis_run(self, *, hypothesis_identity_fingerprint):
        return self.existing

    async def enqueue_parameter_run(self, **kwargs):
        self.enqueued.append(kwargs)
        return {"id": UUID("66666666-6666-4666-8666-666666666666"), "status": "queued", "reused": False}


def test_queue_service_persists_candidate_and_run_only_when_enabled() -> None:
    rec = _queueable_recommendation()
    candidates, runs = FakeCandidateRepository(), FakeEvolutionRepository()
    try:
        asyncio.run(queue_recommendation_validation(
            recommendation=rec, queue_enabled=False,
            candidate_repository=candidates, evolution_repository=runs,
        ))
        assert False, "disabled queue must raise"
    except AdvisorQueueBlocked:
        pass
    assert candidates.created == [] and runs.enqueued == []

    result = asyncio.run(queue_recommendation_validation(
        recommendation=rec, queue_enabled=True,
        candidate_repository=candidates, evolution_repository=runs,
    ))
    assert result["status"] == "queued"
    assert result["authority"]["runs_historical_validation_now"] is False
    assert len(candidates.created) == 1 and len(runs.enqueued) == 1
    assert runs.enqueued[0]["hypothesis_identity_fingerprint"] == rec["validation"]["hypothesis_identity_fingerprint"]

    blocked = {**rec, "validation": {**rec["validation"], "blockers": ["agent_genome_differs_from_seed_parent:x"]}}
    try:
        asyncio.run(queue_recommendation_validation(
            recommendation=blocked, queue_enabled=True,
            candidate_repository=candidates, evolution_repository=runs,
        ))
        assert False
    except AdvisorQueueBlocked as exc:
        assert "blocked" in str(exc)

    existing = FakeEvolutionRepository(existing={"id": UUID("77777777-7777-4777-8777-777777777777"), "status": "running", "source_candidate_id": None})
    result = asyncio.run(queue_recommendation_validation(
        recommendation=rec, queue_enabled=True,
        candidate_repository=FakeCandidateRepository(), evolution_repository=existing,
    ))
    assert result["status"] == "existing" and result["validation_status"] == "running"


# ---------------------------------------------------------------------------
# AI synthesis
# ---------------------------------------------------------------------------


def test_advisor_model_spec_omits_thinking_and_prices_opus() -> None:
    spec = get_model_spec("advisor")
    body = anthropic_request_body(spec, "sys", "prompt")
    assert "thinking" not in body
    assert body["output_config"] == {"effort": "low"}
    critic = anthropic_request_body(get_model_spec("critic"), "sys", "prompt")
    assert critic["thinking"] == {"type": "disabled"}
    cost = estimate_cost_usd(spec=spec, input_tokens=1_000_000, output_tokens=0)
    assert cost == Decimal("4")
    assert Settings(_env_file=None).ai_role_enabled("advisor") is False
    assert Settings(_env_file=None, advisor_ai_enabled=True).ai_role_enabled("advisor") is True


def test_semantic_fingerprint_ignores_counters_but_tracks_state() -> None:
    base = _evidence(risk_reasons=[{**_hold_rows(300)[0]}])
    first = build_agent_advisor_report(base)
    second = build_agent_advisor_report(_evidence(risk_reasons=[{**_hold_rows(301)[0]}]))
    assert first["evidence_fingerprint"] != second["evidence_fingerprint"]
    assert semantic_fingerprint(first) == semantic_fingerprint(second)
    halted = build_agent_advisor_report(_evidence(agents=[_agent(execution_halted=True, execution_halt_reason="MANUAL_SAFETY_STOP")]))
    assert semantic_fingerprint(halted) != semantic_fingerprint(first)


def test_semantic_fingerprint_tracks_changed_blockers_and_outcomes() -> None:
    base = build_agent_advisor_report(_evidence(risk_reasons=_hold_rows(300)))
    one = copy.deepcopy(base)
    one["agents"][0]["root_cause"] = {
        "classification": "missing_ai_component", "confidence": "high",
        "blockers": ["required_component:macro"],
        "normalization": {"live_policy": "legacy-retained-v1"},
    }
    two = copy.deepcopy(one)
    two["agents"][0]["root_cause"]["blockers"] = ["required_component:news"]
    assert semantic_fingerprint(one) != semantic_fingerprint(two)
    newer = copy.deepcopy(one)
    newer["agents"][0]["outcomes"] = 12
    newer["agents"][0]["net_pnl_usd"] = "-45.22"
    assert semantic_fingerprint(one) != semantic_fingerprint(newer)
    v1 = copy.deepcopy(one)
    v1["agents"][0]["recommendations"] = [
        {"id": "rec-1", "validation": {"status": "blocked", "blockers": ["missing_macro"]}}
    ]
    v2 = copy.deepcopy(v1)
    v2["agents"][0]["recommendations"][0]["validation"]["blockers"] = ["missing_news"]
    assert semantic_fingerprint(v1) != semantic_fingerprint(v2)


def test_validate_synthesis_drops_unknown_ids_and_requires_headline() -> None:
    rec = _queueable_recommendation()
    report = build_agent_advisor_report(_evidence(
        agents=[_seed_agent(reachability={"classification": "reachable_but_currently_below_threshold", "buy_reachable": True, "blocking_gate_by_symbol": {"BTC/USD": "score_below_threshold"}})],
        risk_reasons=_hold_rows(300),
        decision_stats=_decision_rows(decisions=300, max_score="0.21", p90="0.12"),
        decision_scores=[],
    ))
    parsed = {
        "headline": {"sv": "Rubrik", "en": "Headline"},
        "agents": [
            {"agent_id": AGENT_ID, "explanation": {"sv": "a", "en": "b"}, "caveats": [{"sv": "c", "en": "d"}]},
            {"agent_id": "ghost", "explanation": {"sv": "x", "en": "y"}},
        ],
        "priorities": [
            {"recommendation_id": rec["id"], "rank": 2, "reason": {"sv": "r", "en": "r"}},
            {"recommendation_id": "made-up", "rank": 1, "reason": {"sv": "r", "en": "r"}},
        ],
    }
    synthesis, validation = validate_synthesis(parsed, report)
    assert [p["recommendation_id"] for p in synthesis["priorities"]] == [rec["id"]]
    assert synthesis["priorities"][0]["rank"] == 1
    assert [a["agent_id"] for a in synthesis["agents"]] == [AGENT_ID]
    assert validation["dropped_unknown_recommendation_ids"] == ["made-up"]
    assert validation["dropped_unknown_agent_ids"] == ["ghost"]
    assert synthesis["authority"]["execution_authority"] is False
    try:
        validate_synthesis({"priorities": []}, report)
        assert False
    except AdvisorSynthesisError:
        pass


class FakeProviders:
    def __init__(self, text: str, finish_reason: str = "end_turn"):
        self.text = text
        self.finish_reason = finish_reason
        self.calls = []

    async def call(self, *, role, system, prompt):
        self.calls.append({"role": role, "system": system, "prompt": prompt})
        return ProviderResult(
            role=role, provider="anthropic", model="claude-opus-5-5", text=self.text,
            input_tokens=5000, output_tokens=600, cached_tokens=0, search_queries=0,
            source_urls=[], estimated_cost_usd=Decimal("0.032"), finish_reason=self.finish_reason,
        )


class FakeSynthesisRepository:
    def __init__(self):
        self.saved = {}
        self.usage = []

    async def get_ai_synthesis(self, *, semantic_fingerprint):
        return self.saved.get(semantic_fingerprint)

    async def save_ai_synthesis(self, **kwargs):
        row = {k: v for k, v in kwargs.items() if k != "result"}
        row["provider"] = kwargs["result"].provider
        row["model"] = kwargs["result"].model
        row["estimated_cost_usd"] = kwargs["result"].estimated_cost_usd
        self.saved[kwargs["semantic_fingerprint"]] = row
        return row

    async def record_ai_usage(self, *, result, purpose):
        self.usage.append((purpose, result.estimated_cost_usd))


def test_synthesis_is_cached_per_semantic_fingerprint() -> None:
    report = build_agent_advisor_report(_evidence(risk_reasons=_hold_rows(300)))
    providers = FakeProviders('{"headline": {"sv": "Hej", "en": "Hi"}, "agents": [], "priorities": []}')
    repository = FakeSynthesisRepository()
    first = asyncio.run(synthesize_advisor_report(report=report, providers=providers, repository=repository))
    second = asyncio.run(synthesize_advisor_report(report=report, providers=providers, repository=repository))
    assert first["cached"] is False and second["cached"] is True
    assert len(providers.calls) == 1
    assert providers.calls[0]["role"] == "advisor"
    assert repository.usage == [("agent_advisor:synthesis", Decimal("0.032"))]
    assert first["synthesis"]["headline"]["en"] == "Hi"
    assert first["synthesis_version"] == SYNTHESIS_VERSION
    prompt = providers.calls[0]["prompt"]
    assert "Return exactly this JSON shape" in prompt
    assert report["findings"][0]["id"] in prompt

    truncated = FakeProviders("{", finish_reason="max_tokens")
    try:
        asyncio.run(synthesize_advisor_report(report=report, providers=truncated, repository=FakeSynthesisRepository()))
        assert False
    except AdvisorSynthesisError:
        pass


# ---------------------------------------------------------------------------
# endpoints
# ---------------------------------------------------------------------------


class FakeAdvisorRepository:
    def __init__(self, evidence=None):
        self.evidence = evidence or _evidence(risk_reasons=_hold_rows(300))
        self.synthesis = FakeSynthesisRepository()

    async def collect_evidence(self, **kwargs):
        return self.evidence

    async def get_ai_synthesis(self, **kwargs):
        return await self.synthesis.get_ai_synthesis(**kwargs)

    async def save_ai_synthesis(self, **kwargs):
        return await self.synthesis.save_ai_synthesis(**kwargs)

    async def record_ai_usage(self, **kwargs):
        return await self.synthesis.record_ai_usage(**kwargs)


def _client(monkeypatch, repository, settings):
    async def authenticated_user():
        return {"id": "22222222-2222-4222-8222-222222222222"}

    app.dependency_overrides[require_authenticated_user] = authenticated_user
    monkeypatch.setattr(main_module, "_require_agent_advisor_repository", lambda: repository)
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)
    return TestClient(app)


def test_ai_synthesis_endpoint_is_gated_and_attached_to_report(monkeypatch) -> None:
    repository = FakeAdvisorRepository()
    try:
        client = _client(monkeypatch, repository, Settings(_env_file=None))
        assert client.post("/v1/advisor/ai-synthesis").status_code == 409

        client = _client(monkeypatch, repository, Settings(_env_file=None, advisor_ai_enabled=True))
        providers = FakeProviders('{"headline": {"sv": "Hej", "en": "Hi"}, "agents": [], "priorities": []}')
        monkeypatch.setattr(main_module, "_advisor_ai_client", lambda settings: providers)
        response = client.post("/v1/advisor/ai-synthesis")
        assert response.status_code == 200, response.text
        assert response.json()["cached"] is False
        assert response.json()["synthesis"]["headline"]["sv"] == "Hej"

        report = client.get("/v1/advisor/report").json()
        assert report["ai_synthesis"]["synthesis"]["headline"]["en"] == "Hi"
        assert report["agents"][0]["root_cause"]["classification"]
        assert isinstance(report["recommendations"], list)
    finally:
        app.dependency_overrides.clear()


def test_queue_endpoint_is_gated_and_queues_known_recommendation(monkeypatch) -> None:
    evidence = _evidence(
        agents=[_seed_agent(reachability={"classification": "reachable_but_currently_below_threshold", "buy_reachable": True, "blocking_gate_by_symbol": {"BTC/USD": "score_below_threshold"}})],
        risk_reasons=_hold_rows(300),
        decision_stats=_decision_rows(decisions=300, max_score="0.21", p90="0.12"),
        decision_scores=[],
        settings={**ALL_FLAGS_ON, "advisor_validation_queue_enabled": True},
    )
    repository = FakeAdvisorRepository(evidence)
    rec_id = _queueable_recommendation()["id"]
    candidates, runs = FakeCandidateRepository(), FakeEvolutionRepository()
    monkeypatch.setattr(main_module, "_advisor_queue_repositories", lambda settings: (candidates, runs))
    try:
        client = _client(monkeypatch, repository, Settings(_env_file=None))
        assert client.post(f"/v1/advisor/recommendations/{rec_id}/queue-validation").status_code == 409

        client = _client(monkeypatch, repository, Settings(_env_file=None, advisor_validation_queue_enabled=True))
        assert client.post("/v1/advisor/recommendations/nope/queue-validation").status_code == 404
        response = client.post(f"/v1/advisor/recommendations/{rec_id}/queue-validation")
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "queued"
        assert len(runs.enqueued) == 1
    finally:
        app.dependency_overrides.clear()


# Phase 2 audit: diagnostics must not fabricate confidence from missing sources.
def test_incomplete_component_or_score_sources_do_not_produce_recommendations() -> None:
    agent = _seed_agent(
        reachability={
            "classification": "reachable_but_currently_below_threshold",
            "buy_reachable": True,
        }
    )
    for source in ("decision_scores", "intelligence", "reachability"):
        evidence = _evidence(
            agents=[agent],
            risk_reasons=_hold_rows(300),
            decision_stats=_decision_rows(decisions=300, max_score="0.20", p90="0.15"),
            decision_scores=_buckets({"0.20": 300}),
            sections={
                "outcomes": {"available": True},
                source: {"available": False, "error": "source unavailable"},
            },
        )
        report = build_agent_advisor_report(evidence)
        assert report["agents"][0]["root_cause"] is None, source
        assert report["agents"][0]["recommendations"] == [], source
        assert report["status"] == "INCOMPLETE", source


def test_missing_component_data_never_claims_missing_ai_component() -> None:
    report = build_agent_advisor_report(
        _evidence(components=None, risk_reasons=_hold_rows(300),
                  decision_stats=_decision_rows(
                      decisions=300, max_score="0.20", p90="0.15"
                  ))
    )
    assert report["agents"][0]["root_cause"] is None
    assert report["agents"][0]["recommendations"] == []


def test_decisions_with_missing_risk_evaluations_are_not_called_unevaluated() -> None:
    result = analyze_agent_root_cause(
        agent=_seed_agent(reachability={"classification": "ready", "buy_reachable": True}),
        risk={"evaluations": 0, "buy_requests": 0, "approved_entries": 0, "rejected_entry_reasons": {}},
        decisions=_decision_rows(decisions=200, max_score="0.10", p90="0.05")[0],
        buckets=[],
        components={"quant": {"contribution_available": True}},
        colony_fresh=True,
    )
    assert result["classification"] == "technically_broken"
    assert result["blockers"] == ["risk_evaluations_missing_for_persisted_decisions"]


def test_score_bucket_query_uses_lower_bound_and_decisions_independent_of_risk(monkeypatch) -> None:
    from app.services.agent_advisor_repository import PostgresAgentAdvisorRepository

    seen = []

    async def capture(self, conn, query, params=()):
        seen.append(query)
        return []

    monkeypatch.setattr(PostgresAgentAdvisorRepository, "_fetchall", capture)
    repository = object.__new__(PostgresAgentAdvisorRepository)

    async def run():
        await repository._decision_stats(None, [AGENT_ID], NOW)
        await repository._decision_score_buckets(None, [AGENT_ID], NOW)

    asyncio.run(run())
    assert len(seen) == 2
    assert "from public.agent_decisions d" in seen[0]
    assert "from public.risk_evaluations" not in seen[0]
    assert "floor(d.strategy_score::numeric * 100) / 100 as score" in seen[1]
    assert "from public.agent_decisions d" in seen[1]
    assert Decimal("0.2599") < Decimal("0.26")  # rounded 0.26 would be false-positive


def test_failed_validation_runs_source_cannot_offer_queueable_recommendations() -> None:
    report = build_agent_advisor_report(_evidence(
        agents=[_seed_agent(reachability={
            "classification": "reachable_but_currently_below_threshold",
            "buy_reachable": True,
        })],
        risk_reasons=_hold_rows(300),
        decision_stats=_decision_rows(decisions=300, max_score="0.20", p90="0.15"),
        decision_scores=_buckets({"0.20": 300}),
        settings={**ALL_FLAGS_ON, "advisor_validation_queue_enabled": True},
        sections={
            "outcomes": {"available": True},
            "validation_runs": {"available": False, "error": "migration 076 missing"},
        },
    ))
    assert report["agents"][0]["recommendations"] == []


def test_missing_risk_evaluations_have_consistent_root_and_primary_issue() -> None:
    report = build_agent_advisor_report(_evidence(
        agents=[_seed_agent(reachability={
            "classification": "ready", "buy_reachable": True,
        })],
        risk_reasons=[],
        decision_stats=_decision_rows(
            decisions=200, max_score="0.12", p90="0.10"
        ),
    ))
    agent = report["agents"][0]
    assert agent["root_cause"]["classification"] == "technically_broken"
    assert agent["primary_issue"] == "risk_evaluations_missing_for_decisions"
    assert any(
        item["code"] == "risk_evaluations_missing_for_decisions"
        for item in report["findings"]
    )
    assert not any(
        item["code"] == "agent_not_evaluated"
        for item in report["findings"]
    )


def test_observation_only_parameter_recommendations_are_not_queueable() -> None:
    rec = {**_queueable_recommendation(), "insufficient_evidence": True}
    candidates, runs = FakeCandidateRepository(), FakeEvolutionRepository()
    try:
        asyncio.run(queue_recommendation_validation(
            recommendation=rec, queue_enabled=True,
            candidate_repository=candidates, evolution_repository=runs,
        ))
        assert False, "Observation-only recommendation must be blocked"
    except AdvisorQueueBlocked as exc:
        assert "Insufficient evidence" in str(exc)
    assert not candidates.created and not runs.enqueued


def test_parameter_observation_disables_queue_button_at_source() -> None:
    from app.services.agent_recommendations import _recommendation, MECHANISM_PARAMETER_TRACK

    agent = _seed_agent()
    recommendation = _recommendation(
        agent=agent,
        code="test_cautious_change",
        priority=1,
        root_cause_code="weak_signal",
        domain="signal",
        title={"sv": "test", "en": "test"},
        rationale={"sv": "test", "en": "test"},
        evidence={},
        evidence_tier=TIER_OBSERVATION,
        expected_effect={"kind": "unknown"},
        uncertainty={"level": "high"},
        proposed_change={
            "kind": "numeric_parameter", "parameter": "entry_threshold",
            "direction": "decrease",
        },
        validation={
            "mechanism": MECHANISM_PARAMETER_TRACK,
            "status": "not_queued",
            "queueable": True,
            "blockers": [],
        },
    )
    assert recommendation["insufficient_evidence"] is True
    assert recommendation["validation"]["queueable"] is False
    assert "insufficient_evidence_observation_only" in recommendation["validation"]["blockers"]


def test_ai_synthesis_refresh_updates_cached_row_in_isolated_postgres() -> None:
    import pytest
    from psycopg import AsyncConnection

    from app.services.agent_advisor_repository import PostgresAgentAdvisorRepository

    dsn = os.getenv("TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("requires migrated isolated TEST_DATABASE_URL")
    fp = uuid4().hex

    async def check() -> None:
        repo = object.__new__(PostgresAgentAdvisorRepository)
        repo.database_url = dsn
        provider = ProviderResult(
            role="advisor", provider="anthropic", model="claude-opus-5-5",
            text="{}", input_tokens=20, output_tokens=30,
            cached_tokens=0, search_queries=0, source_urls=[],
            estimated_cost_usd=Decimal("0.001"), finish_reason="end_turn",
        )
        try:
            first = await repo.save_ai_synthesis(
                advisor_version="advisor-v2", synthesis_version=SYNTHESIS_VERSION,
                semantic_fingerprint=fp, report_fingerprint="before",
                result=provider, synthesis={"headline": "before"},
                validation={"accepted": 1},
            )
            refreshed = await repo.save_ai_synthesis(
                advisor_version="advisor-v2", synthesis_version=SYNTHESIS_VERSION,
                semantic_fingerprint=fp, report_fingerprint="after",
                result=provider, synthesis={"headline": "after"},
                validation={"accepted": 2},
            )
            readback = await repo.get_ai_synthesis(semantic_fingerprint=fp)
            assert first["id"] == refreshed["id"]
            assert refreshed["synthesis"]["headline"] == "after"
            assert readback["report_fingerprint"] == "after"
            assert readback["validation"]["accepted"] == 2
        finally:
            async with await AsyncConnection.connect(dsn, autocommit=True) as conn:
                await conn.execute(
                    "delete from public.agent_advisor_ai_syntheses "
                    "where semantic_fingerprint = %s",
                    (fp,),
                )

    asyncio.run(check())


def test_semantic_fingerprint_ignores_rolling_window_drift() -> None:
    """Minute-to-minute drift of 24h counters must not invalidate a synthesis."""
    base = build_agent_advisor_report(_evidence(risk_reasons=_hold_rows(300)))
    one = copy.deepcopy(base)
    one["agents"][0].update({
        "buy_requests": 7, "approved_entries": 2, "net_pnl_usd": "-45.22",
        "friction_usd": "3.10", "win_rate_pct": "41.7", "max_score": "0.2311",
    })
    drifted = copy.deepcopy(one)
    drifted["agents"][0].update({
        "buy_requests": 9, "approved_entries": 3, "net_pnl_usd": "-45.49",
        "friction_usd": "3.40", "win_rate_pct": "42.3", "max_score": "0.2489",
    })
    assert semantic_fingerprint(one) == semantic_fingerprint(drifted)

    # order-of-magnitude or whole-dollar changes still count
    bigger = copy.deepcopy(one)
    bigger["agents"][0]["buy_requests"] = 25
    assert semantic_fingerprint(one) != semantic_fingerprint(bigger)
    lost = copy.deepcopy(one)
    lost["agents"][0]["net_pnl_usd"] = "-47.00"
    assert semantic_fingerprint(one) != semantic_fingerprint(lost)
    reachable = copy.deepcopy(one)
    reachable["agents"][0]["max_score"] = "0.31"
    assert semantic_fingerprint(one) != semantic_fingerprint(reachable)
