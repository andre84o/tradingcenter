"""Autonomous self-learning activation readiness.

Covers the gaps that kept the learning chain from running on its own:
all five PAPER agents analysed independently in one cycle, a persisted
heartbeat for every cycle status with backoff, a runner-backlog guard,
the Learning Analyzer loss path for legacy genomes, follow-up coverage of
both hypothesis tracks, named reasons for disabled downstream stages, and
the Research / PAPER / LIVE authority boundary.
"""

from __future__ import annotations

import asyncio
import os
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from app.config import Settings
from app.services.agent_advisor import build_agent_advisor_report
from app.services.agent_advisor_autonomy import (
    BLOCKED_RETRY_AFTER,
    MAX_ADVISOR_RUNS_AWAITING_RUNNER,
    run_advisor_autonomous_learning_once,
)
from app.services.agent_advisor_followup import derive_hypothesis_outcome, run_advisor_followup_once
from app.services.agent_advisor_process import build_agent_process
from app.services.agent_inactivity_learning import (
    CLASS_INSUFFICIENT_EVIDENCE,
    CLASS_MISCALIBRATED_THRESHOLD,
    CLASS_TECHNICAL_FAULT,
    CLASS_TRADING,
)
from app.services.agent_strategy import SEED_AGENT_GENOMES
from app.services.autonomous_parameter_evolution import build_parameter_evolution_plan
from app.services.autonomous_strategy_evolution import (
    AUTONOMOUS_EVOLUTION_VERSION,
    MUTATION_KIND_NUMERIC,
    build_numeric_parameter_candidate,
    genome_fingerprint,
    hypothesis_identity,
    resolve_paper_evidence_parent,
)
from app.services.legacy_runtime_parent import (
    PARENT_SOURCE_LEGACY_RUNTIME,
    PARENT_SOURCE_SEED,
    resolve_validation_parent,
)
from app.services.strategy_baseline import get_strategy_baseline

from tests.autonomous_evolution_fixtures import paper_analysis, robust_finding
from tests.test_agent_advisor import ALL_FLAGS_ON, NOW, _agent, _evidence
from tests.test_agent_advisor_phase3 import (
    WEAK,
    _AdvisorRepository,
    _CandidateRepository,
    _EvolutionRepository,
    _Settings,
    _chain,
    _period,
)
from tests.test_agent_advisor_v2 import _decision_rows, _hold_rows


LINEAGES = [genome["lineage"] for genome in SEED_AGENT_GENOMES]


def _five_agents(*, legacy: set[str] = frozenset()) -> list[dict]:
    agents = []
    for index, seed in enumerate(SEED_AGENT_GENOMES, start=1):
        genome = {k: v for k, v in seed.items() if k != "lineage"}
        if seed["lineage"] in legacy:
            genome.pop("entry_cash_pct", None)
        agents.append(_agent(
            id=f"00000000-0000-4000-8000-00000000000{index}",
            agent_number=index,
            lineage=seed["lineage"],
            genome=genome,
            entry_threshold=genome["entry_threshold"],
            min_confidence=genome["min_confidence"],
            stop_loss_pct=genome["stop_loss_pct"],
            take_profit_rr=genome["take_profit_rr"],
            exit_threshold=genome["exit_threshold"],
            reachability=dict(WEAK),
        ))
    return agents


def _five_agent_evidence(agents, *, inactivity=True, **overrides):
    periods, risk, decisions = [], [], []
    for agent in agents:
        threshold = Decimal(str(agent["genome"]["entry_threshold"]))
        if inactivity:
            periods += [
                {**_period(w, ("range", "trend_up", "volatile")[w % 3], decisions=120,
                           max_score=str(threshold - Decimal("0.01")), near=20),
                 "agent_id": agent["id"], "genome_fingerprint": None, "strategy_version_id": None}
                for w in range(8)
            ]
        risk += [{**row, "agent_id": agent["id"]} for row in _hold_rows(300)]
        decisions += [
            {**row, "agent_id": agent["id"]}
            for row in _decision_rows(decisions=300, max_score=str(threshold - Decimal("0.05")),
                                      p90=str(threshold - Decimal("0.10")))
        ]
    evidence = _evidence(
        agents=agents,
        risk_reasons=risk,
        decision_stats=decisions,
        decision_scores=[],
        validation_runs=[],
        hypothesis_outcomes=[],
        inactivity_periods=periods,
        window={"decision_hours": 168, "outcome_days": 30, "inactivity_window_days": 90},
        sections={
            "agents": {"available": True}, "outcomes": {"available": True},
            "inactivity_periods": {"available": True}, "validation_runs": {"available": True},
            "hypothesis_outcomes": {"available": True}, "autonomy_runs": {"available": True},
        },
        settings={**ALL_FLAGS_ON, "advisor_validation_queue_enabled": True,
                  "advisor_auto_hypothesis_enabled": True, "advisor_followup_enabled": True},
    )
    evidence.update(overrides)
    return evidence


def _limit(n: int):
    return type("S", (_Settings,), {"advisor_auto_hypothesis_daily_limit": n})()


def _run(repo, *, settings=None, now=NOW, candidates=None, evolution=None):
    return asyncio.run(run_advisor_autonomous_learning_once(
        settings=settings or _Settings(), advisor_repository=repo,
        candidate_repository=candidates or _CandidateRepository(),
        evolution_repository=evolution or _EvolutionRepository(), now=now,
    ))


# ---------------------------------------------------------------------------
# All five agents, independently
# ---------------------------------------------------------------------------


def test_all_five_seed_agents_are_analysed_independently_in_one_cycle() -> None:
    assert len(LINEAGES) == 5
    agents = _five_agents(legacy={"balanced-day", "macro-swing"})
    report = build_agent_advisor_report(_five_agent_evidence(agents))
    rows = {row["lineage"]: row for row in report["agents"]}
    assert set(rows) == set(LINEAGES)
    identities = set()
    for lineage, row in rows.items():
        analysis = row["inactivity"]
        assert analysis is not None, lineage
        assert analysis["classification"] == CLASS_MISCALIBRATED_THRESHOLD, lineage
        hypothesis = analysis["hypothesis"]
        assert hypothesis["kind"] == "parameter" and hypothesis["parameter"] == "entry_threshold", lineage
        expected_kind = PARENT_SOURCE_LEGACY_RUNTIME if lineage in {"balanced-day", "macro-swing"} else PARENT_SOURCE_SEED
        assert hypothesis["parent"]["kind"] == expected_kind, lineage
        identities.add(hypothesis["hypothesis_identity_fingerprint"])
        assert row["process"]["steps"][0]["step"] == "diagnosis_24h"
    # One independent hypothesis identity per agent.
    assert len(identities) == 5

    repo = _AdvisorRepository(_five_agent_evidence(agents), last_at=NOW - timedelta(days=2))
    evolution = _EvolutionRepository()
    result = _run(repo, settings=_limit(5), evolution=evolution)
    assert result["status"] == "ran"
    assert result["agents_not_analysed"] == 0
    # The runner-backlog guard admits one hand-off while nothing is claimed.
    assert result["hypotheses_queued"] == MAX_ADVISOR_RUNS_AWAITING_RUNNER == 1
    statuses = [hand_off["status"] for _, hand_off in repo.saved]
    reasons = [hand_off["reason"] for _, hand_off in repo.saved if hand_off["status"] == "deferred"]
    assert statuses.count("queued") == 1 and statuses.count("deferred") == 4
    assert set(reasons) == {"research_runner_backlog"}
    # Heartbeat lists every agent with its own outcome.
    heartbeat = repo.runs[-1]
    assert heartbeat["status"] == "ran"
    assert {entry["lineage"] for entry in heartbeat["agents"]} == set(LINEAGES)
    assert all(entry["analysed"] for entry in heartbeat["agents"])
    assert heartbeat["settings"]["advisor_auto_hypothesis_enabled"] is True


@pytest.mark.parametrize(
    ("lifecycle_state", "approved_is_newer", "expected_status"),
    [
        ("PROBATION", False, "blocked"),
        ("ACTIVE", False, "not_applicable"),
        ("PROBATION", True, "not_applicable"),
    ],
)
def test_recovery_min_notional_is_reported_even_with_old_approved_entries(
    lifecycle_state: str, approved_is_newer: bool, expected_status: str,
) -> None:
    agent = _five_agents()[:1][0]
    agent["lifecycle_state"] = lifecycle_state
    evidence = _five_agent_evidence([agent])
    # A long lookback still says 'trading' based on approved entries.
    evidence["inactivity_periods"][0]["approved_entries"] = 31
    evidence["risk_reasons"] = [
        {
            "agent_id": agent["id"], "symbol": "BTC/USD",
            "requested_action": "buy", "approved": True,
            "reason": "approved_entry", "n": 31,
            "last_at": NOW if approved_is_newer else NOW - timedelta(days=1),
        },
        {
            "agent_id": agent["id"], "symbol": "BTC/USD",
            "requested_action": "buy", "approved": False,
            "reason": "risk_policy_below_min_notional",
            "n": 1,
            "last_at": NOW - timedelta(days=1) if approved_is_newer else NOW,
        },
    ]
    row = build_agent_advisor_report(evidence)["agents"][0]
    assert row["inactivity"]["classification"] == CLASS_TRADING
    assert row["recovery_min_notional_rejections"] == 1

    repo = _AdvisorRepository(evidence, last_at=NOW - timedelta(days=2))
    candidates, evolution = _CandidateRepository(), _EvolutionRepository()
    result = _run(repo, candidates=candidates, evolution=evolution)
    hand_off = repo.saved[0][1]
    assert result["status"] == "ran"
    assert hand_off["status"] == expected_status
    assert result["hypotheses_queued"] == 0
    assert not candidates.created and not evolution.queued
    if expected_status == "blocked":
        assert result["hypotheses_blocked"] == 1
        assert hand_off["reason"] == "risk_policy_below_min_notional_in_probation"
        assert hand_off["rejected_entries"] == 1
        assert hand_off["requires_operator_review"] is True
        assert hand_off["authority"]["execution_authority"] is False
    else:
        assert hand_off["reason"] == "trading_agent_uses_learning_analyzer_track"


def test_daily_limit_and_runner_backlog_are_both_respected() -> None:
    agents = _five_agents()
    evidence = _five_agent_evidence(agents)
    limited = _AdvisorRepository(evidence, last_at=NOW - timedelta(days=2))
    result = _run(limited, settings=_limit(1))
    assert result["hypotheses_queued"] == 1
    assert {h["reason"] for _, h in limited.saved if h["status"] == "deferred"} == {"daily_limit_reached"}

    backlog = _AdvisorRepository(evidence, last_at=NOW - timedelta(days=2), awaiting_runner=1)
    result = _run(backlog, settings=_limit(5))
    assert result["hypotheses_queued"] == 0
    assert result["advisor_runs_awaiting_runner"] == 1
    assert {h["reason"] for _, h in backlog.saved if h["status"] == "deferred"} == {"research_runner_backlog"}


# ---------------------------------------------------------------------------
# Idempotence and re-analysis
# ---------------------------------------------------------------------------


def test_cycles_are_idempotent_and_reanalyse_only_after_the_interval() -> None:
    agents = _five_agents()[:1]
    evidence = _five_agent_evidence(agents)
    repo = _AdvisorRepository(evidence, last_at=NOW - timedelta(days=2))
    evolution = _EvolutionRepository()
    first = _run(repo, evolution=evolution)
    assert first["hypotheses_queued"] == 1 and len(evolution.queued) == 1

    # Within the interval: nothing is collected or queued.
    repo.last_run = {"status": "ran", "observed_at": NOW}
    skipped = _run(repo, now=NOW + timedelta(hours=3), evolution=evolution)
    assert skipped["status"] == "skipped_interval" and len(repo.collect_calls) == 1

    # After the interval the same hypothesis is already queued: no new run.
    identity = evolution.queued[0]["hypothesis_identity_fingerprint"]
    evidence["validation_runs"] = [{
        "run_id": uuid4(), "run_status": "queued", "stage": "queued",
        "hypothesis_identity_fingerprint": identity, "source_candidate_id": uuid4(),
        "candidate_status": "draft", "final_status": None, "parameter": "entry_threshold",
        "direction": "decrease", "created_by": "agent-strategy-advisor-v2",
    }]
    again = _run(repo, now=NOW + timedelta(days=1, minutes=1), evolution=evolution)
    assert again["status"] == "ran"
    assert again["hypotheses_queued"] == 0 and again["hypotheses_existing"] == 1
    assert len(evolution.queued) == 1


def test_blocked_cycle_is_recorded_and_retried_after_backoff_not_every_poll() -> None:
    evidence = _five_agent_evidence(_five_agents()[:1])
    evidence["sections"]["inactivity_periods"] = {"available": False, "error": "timeout"}
    repo = _AdvisorRepository(evidence)
    result = _run(repo)
    assert result["status"] == "blocked_evidence_unavailable"
    assert repo.runs[-1]["status"] == "blocked_evidence_unavailable"
    assert repo.runs[-1]["missing_sources"] == ["inactivity_periods"]
    assert repo.saved == []  # nothing queued from partial evidence

    repo.last_run = {"status": "blocked_evidence_unavailable", "observed_at": NOW}
    soon = _run(repo, now=NOW + timedelta(minutes=5))
    assert soon["status"] == "skipped_interval" and len(repo.collect_calls) == 1
    later = _run(repo, now=NOW + BLOCKED_RETRY_AFTER + timedelta(minutes=1))
    assert later["status"] == "blocked_evidence_unavailable" and len(repo.collect_calls) == 2



def test_agent_persistence_failure_is_not_reported_as_healthy_cycle() -> None:
    class BrokenPersistence(_AdvisorRepository):
        async def save_inactivity_analysis(self, **kwargs):
            raise RuntimeError("advisor analysis persistence unavailable")

    repo = BrokenPersistence(_five_agent_evidence(_five_agents()[:1]))
    result = _run(repo)
    assert result["status"] == "failed"
    assert result["errors"] == 1
    assert repo.runs[-1]["status"] == "failed"
    assert repo.runs[-1]["agents"][0]["analysed"] is True
    assert "agent_analysis_persistence_errors" in repo.runs[-1]["error"]

    # Failure is revisited after the bounded error backoff, not 24 hours.
    repo.last_run = {"status": "failed", "observed_at": NOW}
    assert _run(repo, now=NOW + timedelta(minutes=5))["status"] == "skipped_interval"
    assert _run(repo, now=NOW + BLOCKED_RETRY_AFTER + timedelta(minutes=1))["status"] == "failed"


def test_failed_cycle_is_logged_not_silent() -> None:
    class Broken(_AdvisorRepository):
        async def collect_evidence(self, **kwargs):
            raise RuntimeError("database unavailable")

    repo = Broken({})
    result = _run(repo)
    assert result["status"] == "failed" and "database unavailable" in result["error"]
    assert repo.runs[-1]["status"] == "failed"


# ---------------------------------------------------------------------------
# Technical faults, disabled components and trading agents
# ---------------------------------------------------------------------------


def test_agents_without_diagnosis_or_with_faults_are_named_not_skipped_silently() -> None:
    agents = _five_agents()[:3]
    agents[0]["reachability"] = None  # no reachability audit → no root cause
    evidence = _five_agent_evidence(agents)
    # Agent 2: every decision carries another strategy identity → technical fault.
    agents[1]["genome_fingerprint"] = "a" * 64
    evidence["inactivity_periods"] = [
        {**row, "genome_fingerprint": "b" * 64} if row["agent_id"] == agents[1]["id"] else row
        for row in evidence["inactivity_periods"]
    ]
    evidence["decision_stats"] = [
        {**row, "genome_fingerprint": "a" * 64} if row["agent_id"] == agents[1]["id"] else row
        for row in evidence["decision_stats"]
    ]
    evidence["risk_reasons"] = [
        {**row, "genome_fingerprint": "a" * 64} if row["agent_id"] == agents[1]["id"] else row
        for row in evidence["risk_reasons"]
    ]
    repo = _AdvisorRepository(evidence, last_at=NOW - timedelta(days=2))
    result = _run(repo)
    log = {entry["agent_number"]: entry for entry in repo.runs[-1]["agents"]}
    assert log[1]["analysed"] is False and log[1]["reason"].startswith("root_cause_unavailable")
    assert log[2]["classification"] == CLASS_TECHNICAL_FAULT
    # A technical fault is blocked with its cause, never shown as waiting.
    assert log[2]["hand_off_status"] == "blocked"
    assert log[2]["reason"] == "strategy_identity_mismatch"
    assert log[3]["classification"] == CLASS_MISCALIBRATED_THRESHOLD
    assert result["agents_not_analysed"] == 1


def test_trading_agent_points_to_analyzer_track_and_process_shows_its_state() -> None:
    agent = _five_agents()[0]
    evidence = _five_agent_evidence([agent], inactivity=False)
    evidence["inactivity_periods"] = [
        {**_period(w, "range", decisions=120, max_score="0.40", buy=2, approved=1),
         "agent_id": agent["id"], "genome_fingerprint": None, "strategy_version_id": None}
        for w in range(4)
    ]
    # Analyzer track off → hypothesis step blocked with the flag named.
    disabled = {**evidence["settings"], "learning_auto_paper_analysis_enabled": False, "learning_auto_strategy_evolution_enabled": False}
    row = build_agent_advisor_report({**evidence, "settings": disabled})["agents"][0]
    assert row["inactivity"]["classification"] == CLASS_TRADING
    steps = {s["step"]: s for s in row["process"]["steps"]}
    assert steps["hypothesis"]["status"] == "blocked"
    assert steps["hypothesis"]["reason"] == "learning_auto_strategy_evolution_disabled"

    # Track on, no run yet → waiting on its evidence floors.
    row = build_agent_advisor_report(evidence)["agents"][0]
    steps = {s["step"]: s for s in row["process"]["steps"]}
    assert steps["hypothesis"]["status"] == "waiting"
    assert steps["hypothesis"]["facts"]["min_sample_size"] == 30

    # An analyzer-track run for this agent's parent is attributed to it.
    seed = get_strategy_baseline(agent["lineage"])
    identity = hypothesis_identity(
        lineage=seed.lineage, parent_genome_fingerprint=genome_fingerprint(seed.genome),
        mutation_kind=MUTATION_KIND_NUMERIC, parameter="stop_loss_pct", direction="increase",
    )
    evidence["validation_runs"] = [{
        "run_id": uuid4(), "run_status": "running", "stage": "p2_discovery",
        "hypothesis_identity_fingerprint": identity, "source_candidate_id": uuid4(),
        "candidate_status": "walk_forward", "final_status": None, "lineage": seed.lineage,
        "parameter": "stop_loss_pct", "direction": "increase", "created_by": AUTONOMOUS_EVOLUTION_VERSION,
    }]
    row = build_agent_advisor_report(evidence)["agents"][0]
    steps = {s["step"]: s for s in row["process"]["steps"]}
    assert steps["hypothesis"]["status"] == "done"
    assert steps["hypothesis"]["reason"] == "learning_analyzer:stop_loss_pct:increase"
    assert steps["historical_validation"]["status"] == "active"

    repo = _AdvisorRepository(evidence, last_at=NOW - timedelta(days=2))
    _run(repo)
    assert repo.saved[0][1]["reason"] == "trading_agent_uses_learning_analyzer_track"


def test_disabled_downstream_stages_are_named_in_the_process() -> None:
    rec = {
        "hypothesis_identity_fingerprint": "a" * 64, "evidence_tier": "indicative",
        "proposed_change": {"parameter": "entry_threshold", "direction": "decrease"},
        "validation": {"mechanism": "autonomous_parameter_track", "status": "validated", "run_id": "r",
                       "candidate_id": "c", "blockers": [], "queueable": False, "parent": {"kind": "seed"}},
    }
    inactivity = {"classification": CLASS_MISCALIBRATED_THRESHOLD, "confidence": "high", "evidence_gaps": [],
                  "hypothesis": {"kind": "parameter", "parameter": "entry_threshold", "direction": "decrease",
                                 "hypothesis_identity_fingerprint": "a" * 64, "evidence_tier": "indicative", "blockers": []}}
    root = {"classification": "weak_signal", "confidence": "high"}

    def step(stage, code, settings):
        process = build_agent_process(root_cause=root, inactivity=inactivity, recommendations=[rec],
                                      hypothesis_outcome={"stage": stage, "outcome": "pending", "reason_code": "x", "lesson": {}},
                                      settings=settings)
        return next(s for s in process["steps"] if s["step"] == code)

    assert step("validated", "evidence_policy", {})["reason"] == "research_auto_challenger_disabled"
    assert step("validated", "evidence_policy", {"research_auto_challenger_enabled": True})["reason"] == "x"
    challenger = step("challenger", "challenger", {})
    assert (challenger["status"], challenger["reason"]) == ("waiting", "paper_shadow_disabled")
    assert step("shadow_completed", "promotion_gate", {"paper_shadow_enabled": True})["reason"] == "paper_promotion_gate_disabled"
    assert step("promoted", "paper_monitoring", {})["reason"] == "promoted_activation_requires_operator_approval"


def test_report_flags_autonomy_that_never_ran_or_is_blocked() -> None:
    evidence = _five_agent_evidence(_five_agents()[:1], autonomy_last_run=None)
    codes = {f["code"] for f in build_agent_advisor_report(evidence)["findings"]}
    assert "advisor_autonomy_not_running" in codes
    evidence["autonomy_last_run"] = {"status": "blocked_evidence_unavailable", "observed_at": NOW,
                                     "missing_sources": ["inactivity_periods"], "agents": [], "counts": {}, "error": None}
    report = build_agent_advisor_report(evidence)
    assert "advisor_autonomy_blocked" in {f["code"] for f in report["findings"]}
    assert report["autonomy"]["last_run"]["missing_sources"] == ["inactivity_periods"]
    evidence["autonomy_last_run"] = {**evidence["autonomy_last_run"], "status": "ran", "missing_sources": []}
    codes = {f["code"] for f in build_agent_advisor_report(evidence)["findings"]}
    assert not codes & {"advisor_autonomy_not_running", "advisor_autonomy_blocked"}


# ---------------------------------------------------------------------------
# Learning Analyzer loss path for legacy genomes
# ---------------------------------------------------------------------------


def _legacy_observations(lineage: str, count: int = 40, *, mutate: int | None = None):
    seed = get_strategy_baseline(lineage)
    legacy = {k: v for k, v in seed.genome.items() if k not in {"lineage", "entry_cash_pct"}}
    rows = []
    for index in range(count):
        genome = deepcopy(legacy)
        if mutate is not None and index == mutate:
            genome["cooldown_minutes"] = 99
        rows.append({"id": f"obs-{index}", "entry_genome": genome, "entry_strategy_snapshot": {}})
    return rows


def test_losing_legacy_agent_gets_analyzer_hypothesis_against_verified_legacy_parent() -> None:
    observations = _legacy_observations("momentum-day")
    seed = get_strategy_baseline("momentum-day")
    baseline, consistency, legacy = resolve_paper_evidence_parent(lineage="momentum-day", seed=seed, observations=observations)
    assert baseline.source == PARENT_SOURCE_LEGACY_RUNTIME
    assert consistency["consistent"] is True and consistency["seed_parent_consistency"]["consistent"] is False
    assert legacy["missing_keys"] == ["entry_cash_pct"]

    built = build_numeric_parameter_candidate(
        analysis=paper_analysis(findings=[robust_finding("entry_strategy_score")]),
        analysis_run_id=UUID("11111111-1111-4111-8111-111111111111"),
        observations=observations, dataset_fingerprint="d" * 64,
    )
    assert built["status"] == "candidate", built
    candidate = built["candidate"]
    parent = candidate["hypothesis"]["autonomous_evolution"]["parent"]
    assert parent["source"] == PARENT_SOURCE_LEGACY_RUNTIME and parent["genome"]["entry_cash_pct"] == 1.0
    resolved = resolve_validation_parent(lineage="momentum-day", agent_genome=observations[0]["entry_genome"])
    assert candidate["hypothesis_identity_fingerprint"] == hypothesis_identity(
        lineage="momentum-day", parent_genome_fingerprint=genome_fingerprint(resolved.baseline.genome),
        mutation_kind=MUTATION_KIND_NUMERIC,
        parameter=candidate["hypothesis"]["autonomous_evolution"]["parameter"],
        direction=candidate["hypothesis"]["autonomous_evolution"]["direction"],
    )
    # The isolated runner verifies and plans it like any other parent.
    plan = build_parameter_evolution_plan(
        candidate={**candidate, "origin_type": "post_trade", "status": "draft"},
        settings=Settings(_env_file=None),
    )
    assert plan["parent"]["source"] == PARENT_SOURCE_LEGACY_RUNTIME
    assert all(v["genome"]["entry_cash_pct"] == 1.0 for v in plan["variants"])


def test_analyzer_track_still_fails_closed_on_mixed_or_mutated_entry_genomes() -> None:
    seed = get_strategy_baseline("momentum-day")
    mixed = _legacy_observations("momentum-day", 20) + [
        {"id": f"seed-{i}", "entry_genome": deepcopy(seed.genome), "entry_strategy_snapshot": {}} for i in range(20)
    ]
    assert resolve_paper_evidence_parent(lineage="momentum-day", seed=seed, observations=mixed)[0] is None
    mutated = _legacy_observations("momentum-day", mutate=3)
    assert resolve_paper_evidence_parent(lineage="momentum-day", seed=seed, observations=mutated)[0] is None
    missing = _legacy_observations("momentum-day")
    missing[0]["entry_genome"] = {}
    assert resolve_paper_evidence_parent(lineage="momentum-day", seed=seed, observations=missing)[0] is None
    built = build_numeric_parameter_candidate(
        analysis=paper_analysis(findings=[robust_finding("entry_strategy_score")]),
        analysis_run_id=UUID("11111111-1111-4111-8111-111111111111"),
        observations=mutated, dataset_fingerprint="d" * 64,
    )
    assert built["status"] == "skipped" and built["reasons"] == ["paper_genome_parent_mismatch"]


# ---------------------------------------------------------------------------
# Follow-up and failed validations
# ---------------------------------------------------------------------------


def test_failed_and_inconclusive_validations_are_learned_from() -> None:
    failed = derive_hypothesis_outcome(_chain(run_status="completed", candidate_status="rejected",
                                              validation_summary={"final_status": "rejected", "classification": "FAILED_SUCCESS_CRITERIA"}), now=NOW)
    assert failed["outcome"] == "not_supported" and failed["terminal"] is True
    errored = derive_hypothesis_outcome(_chain(run_status="failed", error_metadata={"message": "boom"}), now=NOW)
    assert errored["outcome"] == "inconclusive" and errored["terminal"] is False
    blocked = derive_hypothesis_outcome(_chain(run_status="blocked", error_metadata={"reason": "parent drift"}), now=NOW)
    assert blocked["outcome"] == "blocked"


# ---------------------------------------------------------------------------
# Safety boundaries
# ---------------------------------------------------------------------------


def test_flag_dependencies_and_defaults_keep_autonomy_off_and_followed_up() -> None:
    defaults = Settings(_env_file=None)
    for flag in (
        "advisor_auto_hypothesis_enabled", "advisor_followup_enabled", "advisor_validation_queue_enabled",
        "research_auto_parameter_evolution_enabled", "research_auto_challenger_enabled",
        "learning_auto_strategy_evolution_enabled", "paper_champion_activation_enabled",
        "paper_champion_execution_enabled",
    ):
        assert getattr(defaults, flag) is False, flag
    with pytest.raises(ValueError, match="ADVISOR_FOLLOWUP_ENABLED=true"):
        Settings(_env_file=None, learning_enabled=True, database_backend="postgres", database_url="postgresql://x/y",
                 advisor_validation_queue_enabled=True, advisor_auto_hypothesis_enabled=True)


def test_autonomous_chain_never_mutates_agents_risk_or_live() -> None:
    agents = _five_agents(legacy={"conservative-day"})
    before = deepcopy([agent["genome"] for agent in agents])
    evidence = _five_agent_evidence(agents)
    repo = _AdvisorRepository(evidence, last_at=NOW - timedelta(days=2))
    candidates = _CandidateRepository()
    result = _run(repo, settings=_limit(5), candidates=candidates)
    assert [agent["genome"] for agent in agents] == before
    assert result["authority"] == {
        "execution_authority": False, "genome_mutation": False, "threshold_mutation": False,
        "promotion_authority": False, "paper_live_mutation": False, "ai_calls": False,
    }
    for created in candidates.created:
        autonomous = created["hypothesis"]["autonomous_evolution"]
        assert autonomous["execution_authority"] is False and autonomous["live_authority"] is False
        assert created["evidence"]["provenance"]["paper_mutation_allowed"] is False
        assert created["genome"] == {}  # candidates carry no runnable genome; the runner plans children


# ---------------------------------------------------------------------------
# Database-backed (requires migrated TEST_DATABASE_URL)
# ---------------------------------------------------------------------------


def test_heartbeat_backlog_and_two_track_followup_in_isolated_postgres() -> None:
    from psycopg import AsyncConnection
    from psycopg.types.json import Jsonb

    from app.services.agent_advisor_repository import PostgresAgentAdvisorRepository

    dsn = os.getenv("TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("requires migrated isolated TEST_DATABASE_URL")
    rows = [
        (uuid4(), uuid4(), uuid4().hex + uuid4().hex, created_by)
        for created_by in ("agent-strategy-advisor-v2", AUTONOMOUS_EVOLUTION_VERSION, "manual-operator")
    ]

    async def check() -> None:
        repo = object.__new__(PostgresAgentAdvisorRepository)
        repo.database_url = dsn
        repo.settings = Settings(_env_file=None)
        async with await AsyncConnection.connect(dsn, autocommit=True) as conn:
            for candidate_id, run_id, identity, created_by in rows:
                await conn.execute(
                    "insert into public.strategy_candidates (id, origin_type, title, lineage, hypothesis, evidence, status) "
                    "values (%s, 'post_trade', 'activation test', 'momentum-day', %s, %s, 'draft')",
                    (candidate_id,
                     Jsonb({"autonomous_evolution": {"parameter": "entry_threshold", "direction": "decrease"}}),
                     Jsonb({"provenance": {"created_by": created_by}})),
                )
                await conn.execute(
                    "insert into public.closed_learning_evolution_runs (id, evolution_track, source_candidate_id, "
                    "trigger_fingerprint, synthesis_fingerprint, hypothesis_identity_fingerprint, status, stage) "
                    "values (%s, 'parameter_genome', %s, %s, %s, %s, 'queued', 'queued')",
                    (run_id, candidate_id, uuid4().hex + uuid4().hex, uuid4().hex + uuid4().hex, identity),
                )
        try:
            chain = {row["hypothesis_identity_fingerprint"] for row in await repo.followup_chain_rows()}
            assert rows[0][2] in chain and rows[1][2] in chain and rows[2][2] not in chain
            assert await repo.count_advisor_runs_awaiting_runner() >= 1
            result = await run_advisor_followup_once(repository=repo, now=NOW)
            assert result["errors"] == 0
            ledger = {row["hypothesis_identity_fingerprint"]: row for row in await repo.list_hypothesis_outcomes()}
            assert ledger[rows[1][2]]["created_by"] == AUTONOMOUS_EVOLUTION_VERSION
            assert ledger[rows[1][2]]["stage"] == "queued"

            saved = await repo.save_autonomy_run(run={
                "version": "test", "status": "blocked_evidence_unavailable", "counts": {"errors": 1},
                "missing_sources": ["inactivity_periods"], "agents": [{"agent_number": 1, "analysed": False}],
                "settings": {"advisor_auto_hypothesis_enabled": True}, "error": None, "observed_at": NOW + timedelta(days=3650),
            })
            latest = await repo.latest_autonomy_run()
            assert latest["id"] == saved["id"] and latest["missing_sources"] == ["inactivity_periods"]
        finally:
            async with await AsyncConnection.connect(dsn, autocommit=True) as conn:
                await conn.execute("delete from public.agent_advisor_autonomy_runs where autonomy_version = 'test'")
                for candidate_id, run_id, identity, _ in rows:
                    await conn.execute("delete from public.agent_advisor_hypothesis_outcomes where hypothesis_identity_fingerprint = %s", (identity,))
                    await conn.execute("delete from public.closed_learning_evolution_runs where id = %s", (run_id,))
                    await conn.execute("delete from public.strategy_candidates where id = %s", (candidate_id,))

    asyncio.run(check())


def test_probation_recovery_handoff_uses_existing_protective_exit_path() -> None:
    agent = _five_agents()[:1][0]
    agent["lifecycle_state"] = "PROBATION"
    evidence = _five_agent_evidence([agent])
    evidence["risk_reasons"] = [{
        "agent_id": agent["id"], "symbol": "BTC/USD",
        "requested_action": "buy", "approved": False,
        "reason": "risk_policy_below_min_notional", "n": 9,
        "last_at": NOW,
    }]
    evidence["probation_rejections"] = [{
        "agent_id": agent["id"], "symbol": "BTC/USD",
        "created_at": NOW, "genome_fingerprint": None,
        "strategy_version_id": None,
        "snapshot": {
            "base_notional_bottleneck": "POSITION_CAPACITY",
            "post_cap_notional_usd": "3.9388",
            "min_notional_usd": "5",
            "effective_sizing_multiplier": "0.25",
        },
    }]
    evidence["open_positions"] = [{
        "agent_id": agent["id"], "symbol": "BTC/USD",
        "quantity": Decimal("0.00005"),
        "max_exit_at": NOW + timedelta(hours=1),
    }]
    evidence["sections"] = {
        **evidence["sections"],
        "risk_evaluations": {"available": True},
        "probation_rejections": {"available": True},
        "open_positions": {"available": True},
    }
    report = build_agent_advisor_report(evidence)
    recovery = report["agents"][0]["self_diagnosis"]["risk_guard"]["recovery_plan"]
    assert recovery["status"] == "auto_recovering"
    assert report["agents"][0]["self_diagnosis"]["state"] == "auto_recovering"

    repo = _AdvisorRepository(evidence, last_at=NOW - timedelta(days=2))
    candidates, evolution = _CandidateRepository(), _EvolutionRepository()
    result = _run(repo, candidates=candidates, evolution=evolution)
    assert result["status"] == "ran"
    assert result["agents_auto_recovering"] == 1
    assert result["hypotheses_blocked"] == 0
    hand_off = repo.saved[0][1]
    assert hand_off["status"] == "auto_recovering"
    assert hand_off["reason"] == "waiting_for_scheduled_protective_exit"
    assert hand_off["authority"]["execution_authority"] is False
    assert not candidates.created and not evolution.queued
    assert repo.runs[-1]["agents"][0]["self_diagnosis"]["risk_guard"]["recovery_plan"]["status"] == "auto_recovering"


def test_probation_recovery_overdue_exit_is_not_silently_called_recovered() -> None:
    agent = _five_agents()[:1][0]
    agent["lifecycle_state"] = "PROBATION"
    evidence = _five_agent_evidence([agent])
    evidence["risk_reasons"] = [{
        "agent_id": agent["id"], "symbol": "BTC/USD",
        "requested_action": "buy", "approved": False,
        "reason": "risk_policy_below_min_notional", "n": 1,
        "last_at": NOW,
    }]
    evidence["probation_rejections"] = [{
        "agent_id": agent["id"], "symbol": "BTC/USD",
        "created_at": NOW, "genome_fingerprint": None,
        "strategy_version_id": None,
        "snapshot": {
            "base_notional_bottleneck": "POSITION_CAPACITY",
            "post_cap_notional_usd": "3.93",
            "min_notional_usd": "5",
            "effective_sizing_multiplier": "0.25",
        },
    }]
    evidence["open_positions"] = [{
        "agent_id": agent["id"], "symbol": "BTC/USD",
        "quantity": Decimal("0.00005"),
        "max_exit_at": NOW - timedelta(minutes=10),
    }]
    evidence["sections"] = {
        **evidence["sections"],
        "risk_evaluations": {"available": True},
        "probation_rejections": {"available": True},
        "open_positions": {"available": True},
    }
    repo = _AdvisorRepository(evidence, last_at=NOW - timedelta(days=2))
    result = _run(repo)
    assert result["agents_auto_recovering"] == 0
    hand_off = repo.saved[0][1]
    assert hand_off["status"] == "blocked"
    assert hand_off["reason"] == "protective_exit_overdue"
    assert hand_off["requires_operator_review"] is True


def test_probation_denial_cannot_be_cleared_by_other_symbol_approval_without_audit() -> None:
    agent = _five_agents()[:1][0]
    agent["lifecycle_state"] = "PROBATION"
    evidence = _five_agent_evidence([agent])
    evidence["inactivity_periods"][0]["approved_entries"] = 31
    evidence["risk_reasons"] = [
        {
            "agent_id": agent["id"], "symbol": "ETH/USD",
            "requested_action": "buy", "approved": True,
            "reason": "approved_entry", "n": 31, "last_at": NOW,
        },
        {
            "agent_id": agent["id"], "symbol": "BTC/USD",
            "requested_action": "buy", "approved": False,
            "reason": "risk_policy_below_min_notional", "n": 2,
            "last_at": NOW - timedelta(minutes=1),
        },
    ]
    # Old test fixtures (and temporarily unavailable audit sources) do not
    # include probation_rejections or open_positions.
    row = build_agent_advisor_report(evidence)["agents"][0]
    assert row["self_diagnosis"]["risk_guard"]["unresolved_probation_min_notional"] is True
    assert row["self_diagnosis"]["risk_guard"]["recovery_plan"]["status"] == "not_applicable"

    repo = _AdvisorRepository(evidence, last_at=NOW - timedelta(days=2))
    result = _run(repo)
    hand_off = repo.saved[0][1]
    assert result["status"] == "ran"
    assert hand_off["status"] == "blocked"
    assert hand_off["reason"] == "risk_policy_below_min_notional_in_probation"
    assert hand_off["requires_operator_review"] is True
    assert hand_off["authority"]["execution_authority"] is False


def test_same_symbol_approval_clears_risk_summary_denial_without_audit() -> None:
    agent = _five_agents()[:1][0]
    agent["lifecycle_state"] = "PROBATION"
    evidence = _five_agent_evidence([agent])
    evidence["risk_reasons"] = [
        {
            "agent_id": agent["id"], "symbol": "BTC/USD",
            "requested_action": "buy", "approved": True,
            "reason": "approved_entry", "n": 1, "last_at": NOW,
        },
        {
            "agent_id": agent["id"], "symbol": "BTC/USD",
            "requested_action": "buy", "approved": False,
            "reason": "risk_policy_below_min_notional", "n": 2,
            "last_at": NOW - timedelta(minutes=1),
        },
    ]
    row = build_agent_advisor_report(evidence)["agents"][0]
    assert row["self_diagnosis"]["risk_guard"]["unresolved_probation_min_notional"] is False
