"""Strategy Advisor phase 4: autonomous learning recovery.

Proves the chain diagnosis → evidence floor → hypothesis → hand-off →
runner plan → follow-up → report process view, for a legacy genome and for
an agent below the evidence floor, without any genome, Risk Guard, PAPER or
LIVE mutation.
"""

from __future__ import annotations

import asyncio
import os
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from app.config import Settings
from app.services.agent_advisor import build_agent_advisor_report
from app.services.agent_advisor_autonomy import run_advisor_autonomous_learning_once
from app.services.agent_advisor_followup import (
    OUTCOME_INCONCLUSIVE,
    OUTCOME_NOT_SUPPORTED,
    OUTCOME_PENDING,
    derive_hypothesis_outcome,
)
from app.services.agent_advisor_process import STEPS, build_agent_process
from app.services.agent_advisor_queue import queue_recommendation_validation
from app.services.agent_inactivity_learning import (
    CLASS_INSUFFICIENT_EVIDENCE,
    CLASS_MISCALIBRATED_THRESHOLD,
    CLASS_STRUCTURAL,
    CLASS_TECHNICAL_FAULT,
    MIN_DECISIONS_TOTAL,
    analyze_agent_inactivity,
)
from app.services.autonomous_challenger_bridge import build_bridge_input
from app.services.autonomous_parameter_evolution import (
    AutonomousParameterEvolutionBlocked,
    build_parameter_evolution_plan,
)
from app.services.autonomous_strategy_evolution import (
    ADVISOR_CANDIDATE_CREATED_BY,
    MUTATION_KIND_NUMERIC,
    build_advisor_parameter_candidate,
    genome_fingerprint,
    hypothesis_identity,
)
from app.services.knowledge_bank import canonical_fingerprint
from app.services.legacy_genome import RELATION_LEGACY_SIZING
from app.services.legacy_runtime_parent import (
    LEGACY_RUNTIME_PARENT_VERSION,
    PARENT_SOURCE_LEGACY_RUNTIME,
    PARENT_SOURCE_SEED,
    rebuild_parent_from_block,
    resolve_validation_parent,
)
from app.services.strategy_baseline import get_strategy_baseline

from tests.test_agent_advisor import AGENT_ID, ALL_FLAGS_ON, NOW, _evidence
from tests.test_agent_advisor_phase3 import (
    WEAK,
    _AdvisorRepository,
    _CandidateRepository,
    _EvolutionRepository,
    _Settings,
    _autonomy_evidence,
    _chain,
    _legacy_seed_agent,
    _period,
    _weak_root_cause,
)
from tests.test_agent_advisor_v2 import SEED, _agent_row, _decision_rows, _hold_rows, _seed_agent


# ---------------------------------------------------------------------------
# 2. Versioned legacy runtime parent
# ---------------------------------------------------------------------------


def test_legacy_runtime_parent_is_versioned_rebuildable_and_tamper_proof() -> None:
    legacy = {k: v for k, v in SEED.items() if k not in {"lineage", "entry_cash_pct"}}
    resolved = resolve_validation_parent(lineage="momentum-day", agent_genome=legacy)
    assert resolved.ok and resolved.kind == PARENT_SOURCE_LEGACY_RUNTIME
    assert resolved.relation["relation"] == RELATION_LEGACY_SIZING
    parent = resolved.baseline
    seed = get_strategy_baseline("momentum-day")
    assert parent.source == PARENT_SOURCE_LEGACY_RUNTIME
    assert parent.strategy_type == seed.strategy_type
    assert parent.genome["entry_cash_pct"] == 1.0 and isinstance(parent.genome["entry_cash_pct"], float)
    assert {k: v for k, v in parent.genome.items() if k != "entry_cash_pct"} == {k: v for k, v in seed.genome.items() if k != "entry_cash_pct"}
    block = resolved.parent_block()
    assert block["version"] == LEGACY_RUNTIME_PARENT_VERSION
    assert block["missing_keys"] == ["entry_cash_pct"]
    assert block["seed_genome_fingerprint"] == canonical_fingerprint(seed.genome)
    assert block["stored_genome_fingerprint"] == canonical_fingerprint(legacy)

    rebuilt = rebuild_parent_from_block(lineage="momentum-day", parent_block={"kind": PARENT_SOURCE_LEGACY_RUNTIME, "genome_fingerprint": block["genome_fingerprint"], "legacy": block})
    assert rebuilt.ok and rebuilt.baseline.genome == parent.genome
    tampered_fp = rebuild_parent_from_block(lineage="momentum-day", parent_block={"kind": PARENT_SOURCE_LEGACY_RUNTIME, "genome_fingerprint": "f" * 64, "legacy": block})
    assert tampered_fp.blockers == ("legacy_parent_fingerprint_mismatch",)
    tampered_keys = rebuild_parent_from_block(lineage="momentum-day", parent_block={"kind": PARENT_SOURCE_LEGACY_RUNTIME, "genome_fingerprint": block["genome_fingerprint"], "legacy": {**block, "missing_keys": ["entry_threshold"]}})
    assert "legacy_parent_invalid_missing_keys" in tampered_keys.blockers
    tampered_defaults = rebuild_parent_from_block(lineage="momentum-day", parent_block={"kind": PARENT_SOURCE_LEGACY_RUNTIME, "genome_fingerprint": block["genome_fingerprint"], "legacy": {**block, "filled_runtime_defaults": {"entry_cash_pct": 0.1}}})
    assert "legacy_parent_runtime_defaults_mismatch" in tampered_defaults.blockers
    tampered_stored = rebuild_parent_from_block(lineage="momentum-day", parent_block={"kind": PARENT_SOURCE_LEGACY_RUNTIME, "genome_fingerprint": block["genome_fingerprint"], "legacy": {**block, "stored_genome_fingerprint": "0" * 64}})
    assert "legacy_parent_stored_identity_mismatch" in tampered_stored.blockers
    no_fingerprint = rebuild_parent_from_block(lineage="momentum-day", parent_block={"kind": PARENT_SOURCE_LEGACY_RUNTIME, "legacy": block})
    assert no_fingerprint.blockers == ("legacy_parent_fingerprint_missing",)
    tampered_version = rebuild_parent_from_block(lineage="momentum-day", parent_block={"kind": PARENT_SOURCE_LEGACY_RUNTIME, "genome_fingerprint": block["genome_fingerprint"], "legacy": {**block, "version": "legacy-runtime-parent-v0"}})
    assert "legacy_parent_version_mismatch" in tampered_version.blockers
    foreign_genome = rebuild_parent_from_block(lineage="momentum-day", parent_block={"kind": PARENT_SOURCE_LEGACY_RUNTIME, "genome_fingerprint": block["genome_fingerprint"], "genome": {**parent.genome, "entry_cash_pct": 0.5}, "legacy": block})
    assert "legacy_parent_genome_mismatch" in foreign_genome.blockers

    # Equal and mutated genomes keep their phase 3 semantics.
    equal = resolve_validation_parent(lineage="momentum-day", agent_genome={k: v for k, v in SEED.items() if k != "lineage"})
    assert equal.kind == PARENT_SOURCE_SEED and equal.ok
    mutated = resolve_validation_parent(lineage="momentum-day", agent_genome={**legacy, "cooldown_minutes": 99})
    assert mutated.kind == PARENT_SOURCE_SEED and mutated.blockers[0].startswith("agent_genome_differs_from_seed_parent")


def test_legacy_chain_from_diagnosis_to_runner_plan_and_follow_up() -> None:
    agent = _legacy_seed_agent(reachability=WEAK)
    stored_before = deepcopy(agent["genome"])
    evidence = _autonomy_evidence([agent])
    report = build_agent_advisor_report(evidence)
    row = _agent_row(report)

    # Diagnosis + multi-period analysis form a legacy-parent hypothesis.
    assert row["inactivity"]["classification"] == CLASS_MISCALIBRATED_THRESHOLD
    hypothesis = row["inactivity"]["hypothesis"]
    assert hypothesis["parent"]["kind"] == PARENT_SOURCE_LEGACY_RUNTIME
    assert hypothesis["blockers"] == [] and hypothesis["eligible_for_autonomous_validation"] is True
    rec = next(r for r in row["recommendations"] if r["code"] == "test_lower_entry_threshold")
    assert rec["hypothesis_identity_fingerprint"] == hypothesis["hypothesis_identity_fingerprint"]
    assert rec["validation"]["queueable"] is True
    assert row["process"]["steps"][3]["facts"]["parent_kind"] == PARENT_SOURCE_LEGACY_RUNTIME
    assert row["process"]["current_step"] == "hand_off"

    # Autonomous hand-off queues it through the operator path.
    repo = _AdvisorRepository(evidence, last_at=NOW - timedelta(days=2))
    candidates, evolution = _CandidateRepository(), _EvolutionRepository()
    result = asyncio.run(run_advisor_autonomous_learning_once(
        settings=_Settings(), advisor_repository=repo, candidate_repository=candidates,
        evolution_repository=evolution, now=NOW,
    ))
    assert result["hypotheses_queued"] == 1
    created = candidates.created[0]
    parent_block = created["hypothesis"]["autonomous_evolution"]["parent"]
    assert parent_block["source"] == PARENT_SOURCE_LEGACY_RUNTIME
    assert parent_block["legacy"]["missing_keys"] == ["entry_cash_pct"]
    assert parent_block["genome"]["entry_cash_pct"] == 1.0
    assert created["evidence"]["autonomous_evolution"]["paper_parent_consistency"]["parent_kind"] == PARENT_SOURCE_LEGACY_RUNTIME

    # The isolated runner rebuilds and verifies the parent, then plans
    # children that all carry the agent's runtime sizing.
    candidate_row = {**created, "id": created["candidate_id"], "origin_type": "post_trade", "status": "draft"}
    plan = build_parameter_evolution_plan(candidate=candidate_row, settings=Settings(_env_file=None))
    assert plan["parent"]["source"] == PARENT_SOURCE_LEGACY_RUNTIME
    assert plan["parent"]["genome"]["entry_cash_pct"] == 1.0
    assert plan["parent"]["legacy"]["version"] == LEGACY_RUNTIME_PARENT_VERSION
    assert plan["backtest_mode"] == "faithful"
    assert all(v["genome"]["entry_cash_pct"] == 1.0 for v in plan["variants"])
    assert all(v["mutation"]["changed_paths"] == ["entry_threshold"] for v in plan["variants"])
    assert plan["provider_calls_required"] == 0

    # Tampering with the frozen parent is refused by the planner.
    tampered = deepcopy(candidate_row)
    tampered["hypothesis"]["autonomous_evolution"]["parent"]["genome"]["entry_cash_pct"] = 0.5
    tampered["hypothesis"]["autonomous_evolution"]["parent"]["genome_fingerprint"] = canonical_fingerprint(
        tampered["hypothesis"]["autonomous_evolution"]["parent"]["genome"]
    )
    with pytest.raises(AutonomousParameterEvolutionBlocked):
        build_parameter_evolution_plan(candidate=tampered, settings=Settings(_env_file=None))

    # The bridge input carries the legacy parent source through unchanged.
    run = {
        "id": uuid4(), "evolution_track": "parameter_genome", "source_candidate_id": created["candidate_id"],
        "hypothesis_identity_fingerprint": created["hypothesis_identity_fingerprint"],
        "trigger_fingerprint": "t" * 64, "synthesis_fingerprint": "s" * 64,
        "artifacts": {
            "p1_plan": plan,
            "p5_comparison": {"selected_variant_key": plan["variants"][0]["variant_key"], "classification": "SUCCESS"},
            "p2_discovery": {"results": {}}, "p4_holdout": {"results": {}}, "p3_selection": {},
        },
    }
    bridge_input = build_bridge_input(run)
    assert bridge_input["parent"]["source"] == PARENT_SOURCE_LEGACY_RUNTIME
    assert bridge_input["child"]["genome"]["entry_cash_pct"] == 1.0

    # Follow-up: a validated run awaits the bridge; the report shows it.
    derived = derive_hypothesis_outcome(_chain(
        hypothesis_identity_fingerprint=created["hypothesis_identity_fingerprint"],
        run_status="completed", candidate_status="validated", validation_summary={"final_status": "validated"},
    ), now=NOW)
    assert (derived["stage"], derived["outcome"]) == ("validated", OUTCOME_PENDING)
    evidence["hypothesis_outcomes"] = [{
        "hypothesis_identity_fingerprint": created["hypothesis_identity_fingerprint"],
        "stage": derived["stage"], "outcome": derived["outcome"], "reason_code": derived["reason_code"],
        "lesson": derived["lesson"] or {}, "candidate_id": None, "evolution_run_id": None,
    }]
    evidence["validation_runs"] = [{
        "run_id": uuid4(), "run_status": "completed", "stage": "completed",
        "hypothesis_identity_fingerprint": created["hypothesis_identity_fingerprint"],
        "source_candidate_id": created["candidate_id"], "candidate_status": "validated",
        "final_status": "validated", "parameter": "entry_threshold", "direction": "decrease",
        "created_by": ADVISOR_CANDIDATE_CREATED_BY,
    }]
    later = _agent_row(build_agent_advisor_report(evidence))
    process = later["process"]
    by_step = {step["step"]: step for step in process["steps"]}
    assert by_step["hand_off"]["status"] == "done"
    assert by_step["historical_validation"]["status"] == "done"
    assert by_step["evidence_policy"]["status"] == "waiting"
    assert process["current_step"] == "evidence_policy" and process["blocked_at"] is None
    # The stored genome never changed.
    assert agent["genome"] == stored_before and "entry_cash_pct" not in agent["genome"]


# ---------------------------------------------------------------------------
# 1. Technical faults vs structural vs waiting
# ---------------------------------------------------------------------------


def test_technical_fault_is_separated_from_structural_and_waiting() -> None:
    agent = _seed_agent()
    rows = [_period(w, "range", decisions=120, max_score="0.20") for w in range(5)]
    broken = analyze_agent_inactivity(agent=agent, period_rows=rows, root_cause={"classification": "technically_broken"}, window_days=90)
    assert broken["classification"] == CLASS_TECHNICAL_FAULT
    assert broken["hypothesis"]["kind"] == "research" and broken["hypothesis"]["blockers"] == ["technical_root_cause:technically_broken"]
    drift = analyze_agent_inactivity(agent=agent, period_rows=[], root_cause=_weak_root_cause(), window_days=90, excluded_decisions=400)
    assert drift["classification"] == CLASS_TECHNICAL_FAULT
    assert drift["hypothesis"]["blockers"] == ["strategy_identity_mismatch"]
    assert drift["summary"]["excluded_decisions_other_identity"] == 400
    structural = analyze_agent_inactivity(agent=agent, period_rows=rows, root_cause={"classification": "missing_ai_component"}, window_days=90)
    assert structural["classification"] == CLASS_STRUCTURAL
    process = build_agent_process(root_cause={"classification": "technically_broken", "confidence": "high"}, inactivity=broken, recommendations=[], hypothesis_outcome=None, settings={})
    assert process["blocked_at"] == "inactivity_multi_period" and process["blocking_reason"] == "technical_fault"


def test_report_marks_identity_drift_as_technical_fault() -> None:
    agent = _seed_agent(reachability=WEAK, genome_fingerprint="a" * 64)
    rows = [{**_period(w, "range", decisions=120, max_score="0.20"), "genome_fingerprint": "b" * 64, "strategy_version_id": None} for w in range(3)]
    report = build_agent_advisor_report(_evidence(
        agents=[agent], risk_reasons=_hold_rows(300),
        decision_stats=[{**r, "genome_fingerprint": "a" * 64} for r in _decision_rows(decisions=300, max_score="0.21", p90="0.12")],
        decision_scores=[], validation_runs=[], inactivity_periods=rows,
        window={"decision_hours": 24, "outcome_days": 30, "inactivity_window_days": 90},
        sections={"agents": {"available": True}, "outcomes": {"available": True}, "inactivity_periods": {"available": True}},
    ))
    row = _agent_row(report)
    assert row["inactivity"]["classification"] == CLASS_TECHNICAL_FAULT
    finding = next(f for f in report["findings"] if f["code"] == "inactivity_technical_fault")
    assert finding["severity"] == "critical"


# ---------------------------------------------------------------------------
# 4. Evidence gaps and automatic reassessment
# ---------------------------------------------------------------------------


def test_insufficient_evidence_registers_gaps_then_reassesses_and_queues() -> None:
    agent = _seed_agent(reachability=WEAK)
    threshold = Decimal(str(agent["genome"]["entry_threshold"]))
    thin_rows = [{**_period(0, "range", decisions=40, max_score=str(threshold - Decimal("0.01")), near=5), "genome_fingerprint": None, "strategy_version_id": None}]
    evidence = _autonomy_evidence([agent], inactivity_periods=thin_rows)
    report = build_agent_advisor_report(evidence)
    row = _agent_row(report)
    analysis = row["inactivity"]
    assert analysis["classification"] == CLASS_INSUFFICIENT_EVIDENCE
    codes = {gap["code"]: gap for gap in analysis["evidence_gaps"]}
    assert codes["decisions_total"]["remaining"] == MIN_DECISIONS_TOTAL - 40
    assert codes["qualified_periods"]["blocks"] == "assessment"
    assert analysis["reassessment"]["trigger"] == "dataset_fingerprint_change"
    assert analysis["reassessment"]["estimated_days_to_decision_floor"] >= 1
    process = row["process"]
    assert process["current_step"] in {"inactivity_multi_period", "evidence_floor"}
    assert process["blocked_at"] is None
    assert any(f["code"] == "inactivity_insufficient_evidence" for f in report["findings"])

    # Cycle 1: nothing to queue; the gaps are registered with the analysis.
    repo = _AdvisorRepository(evidence, last_at=NOW - timedelta(days=2))
    candidates, evolution = _CandidateRepository(), _EvolutionRepository()
    result = asyncio.run(run_advisor_autonomous_learning_once(
        settings=_Settings(), advisor_repository=repo, candidate_repository=candidates,
        evolution_repository=evolution, now=NOW,
    ))
    assert result["hypotheses_queued"] == 0 and result["agents_waiting_for_evidence"] == 1
    saved_analysis, hand_off = repo.saved[0]
    assert hand_off["status"] == "waiting_for_evidence"
    assert "decisions_total" in hand_off["reason"]
    assert [gap["code"] for gap in hand_off["evidence_gaps"]] == [gap["code"] for gap in analysis["evidence_gaps"]]
    first_fingerprint = saved_analysis["dataset_fingerprint"]

    # Cycle 2 (a day later, more data): the dataset fingerprint changed, the
    # floor is met, and the hypothesis is formed and queued automatically.
    grown = _autonomy_evidence([agent])
    repo2 = _AdvisorRepository(grown, last_at=NOW)
    result2 = asyncio.run(run_advisor_autonomous_learning_once(
        settings=_Settings(), advisor_repository=repo2, candidate_repository=candidates,
        evolution_repository=evolution, now=NOW + timedelta(days=1, minutes=1),
    ))
    assert result2["hypotheses_queued"] == 1 and len(evolution.queued) == 1
    second_analysis, second_hand_off = repo2.saved[0]
    assert second_analysis["dataset_fingerprint"] != first_fingerprint
    assert second_analysis["classification"] == CLASS_MISCALIBRATED_THRESHOLD
    assert second_hand_off["status"] == "queued"


def test_observation_tier_hypothesis_waits_for_evidence_not_blocked() -> None:
    agent = _seed_agent(reachability=WEAK)
    threshold = Decimal(str(agent["genome"]["entry_threshold"]))
    # Enough weeks and regimes but a tiny near-miss share: observation only.
    rows = [{**_period(w, ("range", "trend_up")[w % 2], decisions=120, max_score=str(threshold - Decimal("0.01")), near=1), "genome_fingerprint": None, "strategy_version_id": None} for w in range(6)]
    evidence = _autonomy_evidence([agent], inactivity_periods=rows)
    row = _agent_row(build_agent_advisor_report(evidence))
    analysis = row["inactivity"]
    assert analysis["classification"] == CLASS_MISCALIBRATED_THRESHOLD
    assert "insufficient_evidence_observation_only" in analysis["hypothesis"]["blockers"]
    assert any(gap["code"] == "near_miss_evidence_tier" and gap["blocks"] == "hand_off" for gap in analysis["evidence_gaps"])
    repo = _AdvisorRepository(evidence, last_at=NOW - timedelta(days=2))
    result = asyncio.run(run_advisor_autonomous_learning_once(
        settings=_Settings(), advisor_repository=repo, candidate_repository=_CandidateRepository(),
        evolution_repository=_EvolutionRepository(), now=NOW,
    ))
    assert result["hypotheses_queued"] == 0
    assert repo.saved[0][1]["status"] == "waiting_for_evidence"


def test_followup_inconclusive_validation_does_not_block_requeue() -> None:
    inconclusive = derive_hypothesis_outcome(_chain(
        run_status="completed", candidate_status="rejected",
        validation_summary={"final_status": "rejected", "classification": "INCONCLUSIVE", "decision": "INSUFFICIENT_EVIDENCE"},
    ), now=NOW)
    assert (inconclusive["stage"], inconclusive["outcome"]) == ("rejected", OUTCOME_INCONCLUSIVE)
    assert inconclusive["lesson"]["code"] == "validation_inconclusive"
    assert inconclusive["lesson"]["facts"]["missing_evidence"] == ["holdout_windows_or_trades"]
    assert inconclusive["terminal"] is False
    rejected = derive_hypothesis_outcome(_chain(
        run_status="completed", candidate_status="rejected",
        validation_summary={"final_status": "rejected", "classification": "FAILED_SUCCESS_CRITERIA"},
    ), now=NOW)
    assert rejected["outcome"] == OUTCOME_NOT_SUPPORTED and rejected["terminal"] is True
    waiting = derive_hypothesis_outcome(_chain(
        run_status="completed", candidate_status="validated",
        bridge={"status": "WAITING", "reason": "evidence_policy_not_enough_evidence", "first_failed_gate": "evidence_policy"},
        bridge_decided_at=NOW - timedelta(days=1),
    ), now=NOW)
    assert waiting["lesson"]["code"] == "evidence_policy_waiting"

    baseline = get_strategy_baseline("momentum-day")
    identity = hypothesis_identity(
        lineage="momentum-day", parent_genome_fingerprint=genome_fingerprint(baseline.genome),
        mutation_kind=MUTATION_KIND_NUMERIC, parameter="entry_threshold", direction="decrease",
    )
    for outcome, queueable in ((OUTCOME_INCONCLUSIVE, True), (OUTCOME_NOT_SUPPORTED, False)):
        report = build_agent_advisor_report(_evidence(
            agents=[_seed_agent(reachability=WEAK)],
            risk_reasons=_hold_rows(300),
            decision_stats=_decision_rows(decisions=300, max_score="0.21", p90="0.12"),
            decision_scores=[], validation_runs=[],
            hypothesis_outcomes=[{"hypothesis_identity_fingerprint": identity, "stage": "rejected", "outcome": outcome,
                                  "reason_code": "x", "lesson": {}, "candidate_id": None, "evolution_run_id": None}],
            sections={"agents": {"available": True}, "outcomes": {"available": True}, "hypothesis_outcomes": {"available": True}},
            settings={**ALL_FLAGS_ON, "advisor_validation_queue_enabled": True},
        ))
        rec = next(r for r in _agent_row(report)["recommendations"] if r["code"] == "test_lower_entry_threshold")
        assert rec["validation"]["queueable"] is queueable, outcome


# ---------------------------------------------------------------------------
# 5. Process view
# ---------------------------------------------------------------------------


def test_process_view_tracks_every_stage_and_names_blockers() -> None:
    assert len(STEPS) == 12
    rec = {
        "hypothesis_identity_fingerprint": "a" * 64, "evidence_tier": "indicative",
        "proposed_change": {"parameter": "entry_threshold", "direction": "decrease"},
        "validation": {"mechanism": "autonomous_parameter_track", "status": "queued", "run_id": "r", "candidate_id": "c",
                       "blockers": [], "queueable": False, "parent": {"kind": PARENT_SOURCE_SEED}},
    }
    inactivity = {"classification": CLASS_MISCALIBRATED_THRESHOLD, "confidence": "high", "evidence_gaps": [],
                  "hypothesis": {"kind": "parameter", "parameter": "entry_threshold", "direction": "decrease",
                                 "hypothesis_identity_fingerprint": "a" * 64, "evidence_tier": "indicative", "blockers": []}}
    root = {"classification": "weak_signal", "confidence": "high"}
    queued = build_agent_process(root_cause=root, inactivity=inactivity, recommendations=[rec], hypothesis_outcome=None,
                                 settings={"research_auto_parameter_evolution_enabled": False, "advisor_validation_queue_enabled": True})
    by_step = {s["step"]: s for s in queued["steps"]}
    assert by_step["historical_validation"]["status"] == "waiting"
    assert by_step["historical_validation"]["reason"] == "research_auto_parameter_evolution_disabled"
    assert queued["current_step"] == "historical_validation" and queued["blocked_at"] is None

    for stage, outcome, expected_step, expected_status in (
        ("bridge_blocked", "blocked", "challenger_bridge", "blocked"),
        ("shadow", "pending", "paper_shadow", "active"),
        ("promotion_rejected", "not_supported", "promotion_gate", "failed"),
        ("promoted", "supported", "paper_monitoring", "active"),
        ("rolled_back", "not_supported", "paper_monitoring", "failed"),
    ):
        ledger = {"stage": stage, "outcome": outcome, "reason_code": "r", "lesson": {"text": {"sv": "s", "en": "e"}, "facts": {}}}
        process = build_agent_process(root_cause=root, inactivity=inactivity, recommendations=[rec], hypothesis_outcome=ledger, settings={})
        step = next(s for s in process["steps"] if s["step"] == expected_step)
        assert step["status"] == expected_status, stage
        assert all(s["status"] == "done" for s in process["steps"] if STEPS.index(s["step"]) < STEPS.index(expected_step) and s["step"] not in {"inactivity_multi_period", "evidence_floor"} or s["step"] in {"hand_off"}), stage
        if expected_status in {"blocked", "failed"}:
            assert process["blocked_at"] == expected_step
        assert process["terminal"] is (outcome in {"supported", "not_supported"})

    blocked_hand_off = build_agent_process(
        root_cause=root, inactivity=inactivity,
        recommendations=[{**rec, "validation": {**rec["validation"], "status": "not_queued", "blockers": ["hypothesis_previously_not_supported:x"]}}],
        hypothesis_outcome=None, settings={"advisor_validation_queue_enabled": True},
    )
    assert blocked_hand_off["blocked_at"] == "hand_off"
    assert blocked_hand_off["blocking_reason"] == "hypothesis_previously_not_supported:x"


def test_settings_defaults_and_no_authority() -> None:
    settings = Settings()
    assert settings.advisor_auto_hypothesis_enabled is False
    assert settings.advisor_followup_enabled is False
    assert settings.advisor_validation_queue_enabled is False
    agent = _legacy_seed_agent(reachability=WEAK)
    rec = next(r for r in _agent_row(build_agent_advisor_report(_autonomy_evidence([agent])))["recommendations"] if r["code"] == "test_lower_entry_threshold")
    built = build_advisor_parameter_candidate(lineage="momentum-day", mutation_kind=MUTATION_KIND_NUMERIC,
                                              parameter="entry_threshold", direction="decrease", recommendation=rec)
    autonomous = built["candidate"]["hypothesis"]["autonomous_evolution"]
    assert autonomous["execution_authority"] is False and autonomous["live_authority"] is False
    assert autonomous["seed_genome_mutated"] is False
    assert built["candidate"]["evidence"]["provenance"]["paper_mutation_allowed"] is False


# ---------------------------------------------------------------------------
# Database-backed (requires migrated TEST_DATABASE_URL)
# ---------------------------------------------------------------------------


def test_phase4_persists_technical_fault_and_evidence_gaps_in_isolated_postgres() -> None:
    from psycopg import AsyncConnection

    from app.services.agent_advisor_repository import PostgresAgentAdvisorRepository

    dsn = os.getenv("TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("requires migrated isolated TEST_DATABASE_URL")
    agent_id = uuid4()

    async def check() -> None:
        repo = object.__new__(PostgresAgentAdvisorRepository)
        repo.database_url = dsn
        repo.settings = Settings()
        async with await AsyncConnection.connect(dsn, autocommit=True) as conn:
            await conn.execute(
                "insert into public.agents (id, lineage, model_provider, model_name, "
                "birth_capital_usd, gross_equity_usd, net_equity_usd, peak_net_equity_usd, "
                "execution_mode, genome) "
                "values (%s, 'momentum-day', 'python', 'phase4-test', 1000, 1000, 1000, 1000, 'paper', '{}'::jsonb)",
                (agent_id,),
            )
        try:
            thin = analyze_agent_inactivity(
                agent={**_seed_agent(), "id": str(agent_id)},
                period_rows=[_period(0, "range", decisions=40, max_score="0.25", near=5)],
                root_cause=_weak_root_cause(), window_days=90,
            )
            thin["lineage"] = "momentum-day"
            assert thin["classification"] == CLASS_INSUFFICIENT_EVIDENCE and thin["evidence_gaps"]
            await repo.save_inactivity_analysis(
                analysis=thin, hand_off={"status": "waiting_for_evidence", "evidence_gaps": thin["evidence_gaps"]}, observed_at=NOW,
            )
            fault = analyze_agent_inactivity(
                agent={**_seed_agent(), "id": str(agent_id)}, period_rows=[],
                root_cause={"classification": "technically_broken"}, window_days=90, excluded_decisions=10,
            )
            fault["lineage"] = "momentum-day"
            assert fault["classification"] == CLASS_TECHNICAL_FAULT
            await repo.save_inactivity_analysis(analysis=fault, hand_off={"status": "not_applicable"}, observed_at=NOW + timedelta(hours=1))
            latest = [row for row in await repo.list_inactivity_analyses() if row["agent_id"] == agent_id]
            assert latest[0]["classification"] == CLASS_TECHNICAL_FAULT
            async with await AsyncConnection.connect(dsn, autocommit=True) as conn:
                cur = await conn.execute(
                    "select classification, evidence_gaps from public.agent_advisor_inactivity_analyses "
                    "where agent_id = %s order by created_at",
                    (agent_id,),
                )
                rows = await cur.fetchall()
            assert rows[0][0] == CLASS_INSUFFICIENT_EVIDENCE and rows[0][1][0]["code"] == "decisions_total"
        finally:
            async with await AsyncConnection.connect(dsn, autocommit=True) as conn:
                await conn.execute("delete from public.agent_advisor_inactivity_analyses where agent_id = %s", (agent_id,))
                await conn.execute("delete from public.agents where id = %s", (agent_id,))

    asyncio.run(check())


def test_analysis_identity_changes_with_current_root_cause_and_excluded_decisions() -> None:
    agent = _seed_agent(reachability=WEAK)
    rows = [_period(w, "range", decisions=120, max_score="0.20") for w in range(3)]
    common = dict(agent=agent, period_rows=rows, window_days=90)
    first = analyze_agent_inactivity(**common, root_cause=_weak_root_cause())
    fault = analyze_agent_inactivity(
        **common, root_cause={"classification": "technically_broken"}
    )
    drift = analyze_agent_inactivity(
        **common, root_cause=_weak_root_cause(), excluded_decisions=5
    )
    assert first["version"] == "agent-inactivity-learning-v2"
    assert first["dataset_fingerprint"] != fault["dataset_fingerprint"]
    assert first["dataset_fingerprint"] != drift["dataset_fingerprint"]


def test_missing_regime_coverage_blocks_automatic_parameter_hand_off() -> None:
    agent = _seed_agent(reachability=WEAK)
    threshold = Decimal(str(agent["genome"]["entry_threshold"]))
    near_score = str(threshold - Decimal("0.01"))
    rows = [
        _period(w, ("range", "trend_up")[w % 2], decisions=120,
                max_score=near_score, near=100)
        for w in range(4)
    ] + [
        _period(w, "unknown", decisions=600, max_score=near_score, near=0)
        for w in range(4)
    ]
    analysis = analyze_agent_inactivity(
        agent=agent, period_rows=rows, root_cause=_weak_root_cause(), window_days=90
    )
    assert analysis["classification"] == CLASS_MISCALIBRATED_THRESHOLD
    assert any(g["code"] == "regime_data_coverage" for g in analysis["evidence_gaps"])
    assert "evidence_gap:regime_data_coverage" in analysis["hypothesis"]["blockers"]
    assert analysis["hypothesis"]["eligible_for_autonomous_validation"] is False


def test_inconclusive_persisted_run_is_not_a_new_queueable_hypothesis() -> None:
    rec = {
        "hypothesis_identity_fingerprint": "a" * 64,
        "proposed_change": {"parameter": "entry_threshold", "direction": "decrease"},
        "validation": {
            "mechanism": "autonomous_parameter_track",
            "status": "rejected",
            "queueable": False,
            "blockers": [],
        },
    }
    process = build_agent_process(
        root_cause={"classification": "weak_signal", "confidence": "high"},
        inactivity={"classification": CLASS_MISCALIBRATED_THRESHOLD,
                    "confidence": "medium", "evidence_gaps": [],
                    "hypothesis": {"kind": "parameter", "parameter": "entry_threshold",
                                   "direction": "decrease",
                                   "hypothesis_identity_fingerprint": "a" * 64}},
        recommendations=[rec],
        hypothesis_outcome={"stage": "rejected", "outcome": OUTCOME_INCONCLUSIVE,
                            "reason_code": "insufficient_evidence",
                            "lesson": {"text": {"sv": "Oavgjort", "en": "Inconclusive"}}},
        settings={"advisor_validation_queue_enabled": True,
                  "advisor_auto_hypothesis_enabled": True,
                  "research_auto_parameter_evolution_enabled": True},
    )
    by_step = {step["step"]: step for step in process["steps"]}
    assert by_step["historical_validation"]["status"] == "blocked"
    assert by_step["historical_validation"]["reason"] == "inconclusive_retry_requires_new_hypothesis_identity"
    assert process["blocking_reason"] == "inconclusive_retry_requires_new_hypothesis_identity"

