"""Strategy Advisor phase 3: autonomous learning integration."""

from __future__ import annotations

import asyncio
import os
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest

import app.workers.learning as learning_worker
from app.config import Settings
from app.services.agent_advisor import build_agent_advisor_report
from app.services.agent_advisor_autonomy import (
    run_advisor_autonomous_learning_once,
)
from app.services.agent_advisor_followup import (
    BRIDGE_WAITING_STALE_AFTER,
    OUTCOME_BLOCKED,
    OUTCOME_INCONCLUSIVE,
    OUTCOME_NOT_SUPPORTED,
    OUTCOME_PENDING,
    OUTCOME_SUPPORTED,
    derive_hypothesis_outcome,
    run_advisor_followup_once,
)
from app.services.agent_advisor_statistics import TIER_OBSERVATION
from app.services.agent_inactivity_learning import (
    CLASS_INSUFFICIENT_EVIDENCE,
    CLASS_LEGITIMATE_WAITING,
    CLASS_MISCALIBRATED_THRESHOLD,
    CLASS_STRUCTURAL,
    CLASS_TRADING,
    analyze_agent_inactivity,
)
from app.services.agent_strategy import SEED_AGENT_GENOMES
from app.services.autonomous_strategy_evolution import (
    ADVISOR_CANDIDATE_CREATED_BY,
    MUTATION_KIND_NUMERIC,
    genome_fingerprint,
    hypothesis_identity,
)
from app.services.knowledge_bank import canonical_fingerprint
from app.services.legacy_genome import (
    RELATION_EQUAL,
    RELATION_LEGACY_SIZING,
    RELATION_MUTATED,
    RISK_RUNTIME_DEFAULTS,
    SIGNAL_KEYS,
    SIGNAL_RUNTIME_DEFAULTS,
    SIZING_KEYS,
    classify_parent_relation,
    effective_runtime_genome,
    replay_faithfulness_blockers,
)
from app.services.strategy_baseline import get_strategy_baseline

from tests.test_agent_advisor import AGENT_ID, ALL_FLAGS_ON, NOW, _evidence
from tests.test_agent_advisor_v2 import (
    SEED,
    _agent_row,
    _decision_rows,
    _hold_rows,
    _seed_agent,
)


BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
WEAK = {
    "classification": "reachable_but_currently_below_threshold",
    "buy_reachable": True,
    "blocking_gate_by_symbol": {"BTC/USD": "score_below_threshold"},
}


def _legacy_seed_agent(**overrides):
    agent = _seed_agent(**overrides)
    agent["genome"] = {k: v for k, v in agent["genome"].items() if k != "entry_cash_pct"}
    return agent


# ---------------------------------------------------------------------------
# 1. Legacy genome comparability
# ---------------------------------------------------------------------------


def test_runtime_defaults_match_risk_guard_and_signal_source() -> None:
    risk_source = (BACKEND / "app/services/risk.py").read_text()
    for key, default in RISK_RUNTIME_DEFAULTS.items():
        if key == "max_event_risk":
            continue
        pattern = re.compile(
            r"_decimal\(\s*context\.genome,\s*\"" + re.escape(key) + r"\",\s*\"([^\"]+)\""
            r"|context\.genome\.get\(\"" + re.escape(key) + r"\",\s*([0-9.]+)\)",
        )
        match = pattern.search(risk_source)
        assert match, f"{key} default not found in risk.py"
        assert Decimal(match.group(1) or match.group(2)) == Decimal(default), key
    strategy_source = (BACKEND / "app/services/agent_strategy.py").read_text()
    assert re.search(
        r"genome\.get\(\"entry_threshold\"\),\s*\"" + re.escape(SIGNAL_RUNTIME_DEFAULTS["entry_threshold"]),
        strategy_source,
    )
    assert SIGNAL_KEYS.isdisjoint(SIZING_KEYS)
    assert "entry_cash_pct" in SIZING_KEYS


def test_seed_genomes_are_equal_to_themselves_and_legacy_genomes_are_classified() -> None:
    for seed in SEED_AGENT_GENOMES:
        genome = {k: v for k, v in seed.items() if k != "lineage"}
        relation = classify_parent_relation(agent_genome=genome, parent_genome=seed)
        assert relation["relation"] == RELATION_EQUAL
        assert relation["legacy"] is False
        assert relation["stored_genome_fingerprint"] == relation["effective_genome_fingerprint"] or relation["missing_keys"] == []

    legacy = {k: v for k, v in SEED.items() if k not in {"lineage", "entry_cash_pct"}}
    relation = classify_parent_relation(agent_genome=legacy, parent_genome=SEED)
    assert relation["relation"] == RELATION_LEGACY_SIZING
    assert relation["legacy"] is True
    assert relation["missing_keys"] == ["entry_cash_pct"]
    assert relation["filled_runtime_defaults"] == {"entry_cash_pct": "1.0"}
    assert relation["signal_equivalent_to_parent"] is True
    assert relation["sizing_equivalent_to_parent"] is False
    # Identity stays the stored genome: no silent normalization.
    assert relation["stored_genome_fingerprint"] == canonical_fingerprint(legacy)
    assert relation["stored_genome_fingerprint"] != relation["effective_genome_fingerprint"]
    assert relation["identity_basis"] == "stored_genome_fingerprint"
    assert relation["genome_mutation"] is False
    effective, filled = effective_runtime_genome(legacy)
    assert "entry_cash_pct" not in legacy
    assert effective["entry_cash_pct"] == "1.0" and filled["entry_cash_pct"] == "1.0"

    mutated = {**legacy, "cooldown_minutes": 99}
    relation = classify_parent_relation(agent_genome=mutated, parent_genome=SEED)
    assert relation["relation"] == RELATION_MUTATED
    assert "cooldown_minutes" in relation["differing_sizing_keys"]

    extra = {k: v for k, v in SEED.items() if k != "lineage"}
    extra["unregistered_runtime_rule"] = {"entry_enabled": False}
    relation = classify_parent_relation(agent_genome=extra, parent_genome=SEED)
    assert relation["relation"] == RELATION_MUTATED
    assert relation["extra_keys"] == ["unregistered_runtime_rule"]
    assert relation["signal_equivalent_to_parent"] is False
    assert replay_faithfulness_blockers(
        relation=relation, parameter="entry_threshold"
    ) == ["agent_genome_differs_from_seed_parent:unregistered_runtime_rule"]


def test_legacy_sizing_blocks_all_economic_replay_until_versioned_parent() -> None:
    legacy = {k: v for k, v in SEED.items() if k not in {"lineage", "entry_cash_pct"}}
    relation = classify_parent_relation(agent_genome=legacy, parent_genome=SEED)
    for parameter in ("entry_threshold", "min_confidence", "score_normalization_policy",
                      "take_profit_rr", "stop_loss_pct"):
        assert replay_faithfulness_blockers(relation=relation, parameter=parameter) == [
            "legacy_genome_outcome_not_replay_faithful:entry_cash_pct"
        ]
    mutated = classify_parent_relation(agent_genome={**legacy, "cooldown_minutes": 99}, parent_genome=SEED)
    assert replay_faithfulness_blockers(relation=mutated, parameter="entry_threshold") == [
        "agent_genome_differs_from_seed_parent:cooldown_minutes,entry_cash_pct"
    ]


def test_legacy_agent_validates_against_versioned_legacy_runtime_parent() -> None:
    """Phase 4: a legacy_sizing_only agent is no longer blocked; it validates
    against the versioned legacy runtime parent (seed + runtime defaults)."""

    from app.services.legacy_runtime_parent import (
        PARENT_SOURCE_LEGACY_RUNTIME,
        resolve_validation_parent,
    )

    agent = _legacy_seed_agent(reachability=WEAK)
    report = build_agent_advisor_report(_evidence(
        agents=[agent],
        risk_reasons=_hold_rows(300),
        decision_stats=_decision_rows(decisions=300, max_score="0.21", p90="0.12"),
        decision_scores=[],
        validation_runs=[],
        settings={**ALL_FLAGS_ON, "advisor_validation_queue_enabled": True},
    ))
    row = _agent_row(report)
    assert row["genome_identity"]["relation"] == RELATION_LEGACY_SIZING
    assert row["genome_identity"]["missing_keys"] == ["entry_cash_pct"]
    assert row["genome_identity"]["genome_mutation"] is False
    assert row["genome_identity"]["validation_parent_kind"] == PARENT_SOURCE_LEGACY_RUNTIME
    assert any(f["code"] == "legacy_genome_runtime_defaults" for f in report["findings"])
    rec = next(r for r in row["recommendations"] if r["code"] == "test_lower_entry_threshold")
    assert rec["validation"]["genome_identity"]["legacy"] is True
    assert not any(b.startswith("legacy_genome") or b.startswith("agent_genome_differs") for b in rec["validation"]["blockers"])
    assert rec["validation"]["parent"]["kind"] == PARENT_SOURCE_LEGACY_RUNTIME
    assert rec["validation"]["parent"]["missing_keys"] == ["entry_cash_pct"]
    # The hypothesis identity is the legacy runtime parent's, not the seed's.
    resolved = resolve_validation_parent(lineage="momentum-day", agent_genome=agent["genome"])
    seed = get_strategy_baseline("momentum-day")
    assert resolved.baseline.genome["entry_cash_pct"] == 1.0
    assert rec["hypothesis_identity_fingerprint"] == hypothesis_identity(
        lineage="momentum-day",
        parent_genome_fingerprint=genome_fingerprint(resolved.baseline.genome),
        mutation_kind=MUTATION_KIND_NUMERIC,
        parameter="entry_threshold",
        direction="decrease",
    )
    assert rec["hypothesis_identity_fingerprint"] != hypothesis_identity(
        lineage="momentum-day",
        parent_genome_fingerprint=genome_fingerprint(seed.genome),
        mutation_kind=MUTATION_KIND_NUMERIC,
        parameter="entry_threshold",
        direction="decrease",
    )
    # The stored genome was not touched by the report.
    assert "entry_cash_pct" not in agent["genome"]


def test_prior_not_supported_outcome_blocks_requeue_and_shows_lesson() -> None:
    baseline = get_strategy_baseline("momentum-day")
    identity = hypothesis_identity(
        lineage="momentum-day",
        parent_genome_fingerprint=genome_fingerprint(baseline.genome),
        mutation_kind=MUTATION_KIND_NUMERIC,
        parameter="entry_threshold",
        direction="decrease",
    )
    outcomes = [{
        "hypothesis_identity_fingerprint": identity,
        "stage": "rejected",
        "outcome": OUTCOME_NOT_SUPPORTED,
        "reason_code": "holdout_underperformance",
        "lesson": {"code": "walk_forward_rejected"},
        "evolution_run_id": UUID("44444444-4444-4444-8444-444444444444"),
        "candidate_id": None,
        "updated_at": NOW,
    }]
    report = build_agent_advisor_report(_evidence(
        agents=[_seed_agent(reachability=WEAK)],
        risk_reasons=_hold_rows(300),
        decision_stats=_decision_rows(decisions=300, max_score="0.21", p90="0.12"),
        decision_scores=[],
        validation_runs=[],
        hypothesis_outcomes=outcomes,
        sections={"agents": {"available": True}, "outcomes": {"available": True}, "hypothesis_outcomes": {"available": True}},
        settings={**ALL_FLAGS_ON, "advisor_validation_queue_enabled": True},
    ))
    rec = next(r for r in _agent_row(report)["recommendations"] if r["code"] == "test_lower_entry_threshold")
    assert rec["validation"]["queueable"] is False
    assert "hypothesis_previously_not_supported:holdout_underperformance" in rec["validation"]["blockers"]
    assert rec["validation"]["follow_up"]["lesson"]["code"] == "walk_forward_rejected"
    assert report["autonomy"]["hypotheses_tracked"] == 1
    assert report["autonomy"]["outcomes"] == {OUTCOME_NOT_SUPPORTED: 1}
    assert report["autonomy"]["ai_calls"] is False


# ---------------------------------------------------------------------------
# 2. Inactive agent learning across market periods
# ---------------------------------------------------------------------------


def _period(week: int, regime: str, *, decisions: int, max_score: str, near: int = 0,
            buy: int = 0, approved: int = 0, rejected: int = 0, rejected_conf: int = 0):
    return {
        "agent_id": AGENT_ID,
        "period_start": datetime(2026, 7, 6, tzinfo=timezone.utc) + timedelta(weeks=week),
        "regime": regime,
        "decisions": decisions,
        "buy_signals": buy,
        "max_score": Decimal(max_score),
        "p90_score": Decimal(max_score) - Decimal("0.05"),
        "near_misses": near,
        "approved_entries": approved,
        "rejected_entries": rejected,
        "rejected_confidence_below_threshold": rejected_conf,
    }


def _weak_root_cause():
    return {"classification": "weak_signal", "confidence": "high", "insufficient_evidence": False}


def test_inactivity_requires_evidence_and_detects_trading() -> None:
    agent = _seed_agent()
    thin = analyze_agent_inactivity(
        agent=agent, period_rows=[_period(0, "range", decisions=40, max_score="0.30", near=5)],
        root_cause=_weak_root_cause(), window_days=90,
    )
    assert thin["classification"] == CLASS_INSUFFICIENT_EVIDENCE
    assert thin["hypothesis"] is None
    trading = analyze_agent_inactivity(
        agent=agent,
        period_rows=[_period(w, "range", decisions=60, max_score="0.40", buy=2, approved=1) for w in range(4)],
        root_cause={"classification": "trading"}, window_days=90,
    )
    assert trading["classification"] == CLASS_TRADING
    assert trading["execution_authority"] is False


def test_inactivity_miscalibrated_threshold_across_weeks_and_regimes() -> None:
    agent = _seed_agent()
    threshold = Decimal(str(agent["genome"]["entry_threshold"]))
    near_score = str(threshold - Decimal("0.01"))
    rows = []
    for week in range(8):
        regime = ("range", "trend_up", "volatile")[week % 3]
        rows.append(_period(week, regime, decisions=120, max_score=near_score, near=20))
    analysis = analyze_agent_inactivity(agent=agent, period_rows=rows, root_cause=_weak_root_cause(), window_days=90)
    assert analysis["classification"] == CLASS_MISCALIBRATED_THRESHOLD
    assert analysis["confidence"] == "high"
    hypothesis = analysis["hypothesis"]
    assert hypothesis["kind"] == "parameter"
    assert hypothesis["parameter"] == "entry_threshold" and hypothesis["direction"] == "decrease"
    assert hypothesis["evidence_tier"] != TIER_OBSERVATION
    assert hypothesis["periods_supporting"] == 8 and hypothesis["regimes_supporting"] == 3
    assert hypothesis["blockers"] == []
    assert hypothesis["eligible_for_autonomous_validation"] is True
    baseline = get_strategy_baseline("momentum-day")
    assert hypothesis["hypothesis_identity_fingerprint"] == hypothesis_identity(
        lineage="momentum-day", parent_genome_fingerprint=genome_fingerprint(baseline.genome),
        mutation_kind=MUTATION_KIND_NUMERIC, parameter="entry_threshold", direction="decrease",
    )
    assert analysis["summary"]["regimes_with_near_misses"] == ["range", "trend_up", "volatile"]
    # Same evidence, same fingerprint; different evidence, different fingerprint.
    again = analyze_agent_inactivity(agent=agent, period_rows=rows, root_cause=_weak_root_cause(), window_days=90)
    assert again["dataset_fingerprint"] == analysis["dataset_fingerprint"]
    rows[0]["decisions"] += 1
    assert analyze_agent_inactivity(agent=agent, period_rows=rows, root_cause=_weak_root_cause(), window_days=90)["dataset_fingerprint"] != analysis["dataset_fingerprint"]


def test_inactivity_legitimate_waiting_when_near_misses_are_regime_bound() -> None:
    agent = _seed_agent()
    threshold = Decimal(str(agent["genome"]["entry_threshold"]))
    rows = [_period(0, "trend_up", decisions=120, max_score=str(threshold - Decimal("0.02")), near=6)]
    rows += [_period(w, "range", decisions=120, max_score=str(threshold - Decimal("0.12"))) for w in range(1, 7)]
    analysis = analyze_agent_inactivity(agent=agent, period_rows=rows, root_cause=_weak_root_cause(), window_days=90)
    assert analysis["classification"] == CLASS_LEGITIMATE_WAITING
    assert analysis["hypothesis"] is None
    assert analysis["summary"]["periods_with_near_misses"] == 1


def test_inactivity_structural_from_root_cause_or_large_gap() -> None:
    agent = _seed_agent()
    rows = [_period(w, "range", decisions=120, max_score="0.05") for w in range(5)]
    by_cause = analyze_agent_inactivity(
        agent=agent, period_rows=rows,
        root_cause={"classification": "missing_ai_component", "confidence": "high"}, window_days=90,
    )
    assert by_cause["classification"] == CLASS_STRUCTURAL
    assert by_cause["hypothesis"]["kind"] == "research"
    assert by_cause["hypothesis"]["eligible_for_autonomous_validation"] is False
    by_gap = analyze_agent_inactivity(agent=agent, period_rows=rows, root_cause=_weak_root_cause(), window_days=90)
    assert by_gap["classification"] == CLASS_STRUCTURAL
    assert by_gap["hypothesis"]["blockers"] == ["gap_exceeds_autonomous_sweep"]


def test_two_weeks_of_large_score_gap_await_evidence_instead_of_structural_block() -> None:
    agent = _seed_agent()
    rows = [_period(w, "range", decisions=120, max_score="0.05") for w in range(2)]
    report = analyze_agent_inactivity(
        agent=agent, period_rows=rows, root_cause=_weak_root_cause(), window_days=90,
    )
    assert report["classification"] == CLASS_INSUFFICIENT_EVIDENCE
    assert report["confidence"] == "low"
    assert report["hypothesis"] is None
    assert any(gap["code"] == "qualified_periods" for gap in report["evidence_gaps"])


def test_inactivity_min_confidence_rejections_are_deterministic_hypothesis() -> None:
    agent = _seed_agent(genome={**{k: v for k, v in SEED.items() if k != "lineage"}, "min_confidence": 0.40})
    rows = [_period(w, "range", decisions=100, max_score="0.37", buy=3, rejected=3, rejected_conf=3) for w in range(4)]
    analysis = analyze_agent_inactivity(agent=agent, period_rows=rows, root_cause={"classification": "risk_guard_block"}, window_days=90)
    assert analysis["classification"] == CLASS_MISCALIBRATED_THRESHOLD
    assert analysis["hypothesis"]["parameter"] == "min_confidence"
    assert analysis["hypothesis"]["evidence_tier"] == "deterministic"
    # The agent's genome differs from the seed parent, so the track blocks it.
    assert analysis["hypothesis"]["blockers"] == ["agent_genome_differs_from_seed_parent:min_confidence"]


def test_report_adds_multi_period_recommendation_and_finding() -> None:
    agent = _seed_agent(reachability=WEAK)
    threshold = Decimal(str(agent["genome"]["entry_threshold"]))
    rows = [
        {**_period(w, ("range", "trend_up")[w % 2], decisions=120, max_score=str(threshold - Decimal("0.01")), near=20),
         "genome_fingerprint": None, "strategy_version_id": None}
        for w in range(8)
    ]
    report = build_agent_advisor_report(_evidence(
        agents=[agent],
        risk_reasons=_hold_rows(300),
        decision_stats=_decision_rows(decisions=300, max_score="0.21", p90="0.12"),
        decision_scores=[],
        validation_runs=[],
        inactivity_periods=rows,
        window={"decision_hours": 24, "outcome_days": 30, "inactivity_window_days": 90},
        sections={"agents": {"available": True}, "outcomes": {"available": True}, "inactivity_periods": {"available": True}},
        settings={**ALL_FLAGS_ON, "advisor_validation_queue_enabled": True},
    ))
    row = _agent_row(report)
    assert row["inactivity"]["classification"] == CLASS_MISCALIBRATED_THRESHOLD
    assert any(f["code"] == "inactivity_miscalibrated_threshold" for f in report["findings"])
    rec = next(r for r in row["recommendations"] if r["code"] == "test_lower_entry_threshold")
    # The 24h window alone is observation-only (300 decisions); the
    # multi-period evidence lifts the tier so the proposal becomes queueable.
    assert rec["evidence_tier"] != TIER_OBSERVATION
    assert rec["evidence"]["multi_period"]["periods_with_near_misses"] == 8
    assert rec["validation"]["queueable"] is True
    assert not any(r["code"].startswith("multi_period_") for r in row["recommendations"])
    assert report["autonomy"]["inactivity_classifications"] == {CLASS_MISCALIBRATED_THRESHOLD: 1}


def test_unavailable_inactivity_source_yields_no_analysis() -> None:
    report = build_agent_advisor_report(_evidence(
        agents=[_seed_agent(reachability=WEAK)],
        risk_reasons=_hold_rows(300),
        decision_stats=_decision_rows(decisions=300, max_score="0.21", p90="0.12"),
        decision_scores=[],
        validation_runs=[],
        window={"decision_hours": 24, "outcome_days": 30, "inactivity_window_days": 90},
        sections={"agents": {"available": True}, "outcomes": {"available": True}, "inactivity_periods": {"available": False, "error": "x"}},
    ))
    assert _agent_row(report)["inactivity"] is None
    assert report["status"] == "INCOMPLETE"


# ---------------------------------------------------------------------------
# 3/4. Follow-up ledger
# ---------------------------------------------------------------------------


def _chain(**overrides):
    row = {
        "run_id": uuid4(), "hypothesis_identity_fingerprint": "a" * 64,
        "run_status": "queued", "stage": "queued", "error_metadata": {},
        "bridge": None, "bridge_decided_at": None,
        "run_created_at": NOW - timedelta(hours=1), "run_updated_at": NOW,
        "candidate_id": uuid4(), "lineage": "momentum-day",
        "candidate_status": "draft", "validation_summary": {},
        "parameter": "entry_threshold", "direction": "decrease",
        "created_by": ADVISOR_CANDIDATE_CREATED_BY,
        "challenger_id": None, "challenger_event": None, "challenger_reason_code": None,
        "shadow_event": None, "promotion_decision": None, "promotion_reason_code": None,
        "champion_action": None, "champion_reason_code": None, "champion_health": {},
    }
    row.update(overrides)
    return row


def test_followup_stages_follow_the_persisted_chain() -> None:
    d = lambda **kw: derive_hypothesis_outcome(_chain(**kw), now=NOW)  # noqa: E731
    assert (d()["stage"], d()["outcome"]) == ("queued", OUTCOME_PENDING)
    stale_queue = d(run_created_at=NOW - timedelta(days=8))
    assert stale_queue["reason_code"] == "queued_not_claimed"
    assert d(run_status="running", stage="p3_discovery")["stage"] == "running"
    blocked = d(run_status="blocked", stage="research_review", error_metadata={"reason": "evidence_policy"})
    assert (blocked["stage"], blocked["outcome"], blocked["reason_code"]) == ("blocked", OUTCOME_BLOCKED, "evidence_policy")
    assert d(run_status="failed", error_metadata={"error": "boom"})["outcome"] == OUTCOME_INCONCLUSIVE
    rejected = d(run_status="completed", candidate_status="rejected",
                 validation_summary={"final_status": "rejected", "classification": "holdout_underperformance"})
    assert (rejected["stage"], rejected["outcome"], rejected["terminal"]) == ("rejected", OUTCOME_NOT_SUPPORTED, True)
    assert rejected["lesson"]["code"] == "walk_forward_rejected"
    validated = d(run_status="completed", candidate_status="validated", validation_summary={"final_status": "validated"})
    assert (validated["stage"], validated["reason_code"]) == ("validated", "awaiting_challenger_bridge")
    waiting = d(run_status="completed", candidate_status="validated",
                bridge={"status": "WAITING", "reason": "insufficient_outcomes", "first_failed_gate": "evidence_floor"},
                bridge_decided_at=NOW - timedelta(days=2))
    assert (waiting["stage"], waiting["reason_code"]) == ("bridge_waiting", "insufficient_outcomes")
    stale = d(run_status="completed", candidate_status="validated",
              bridge={"status": "WAITING", "reason": "insufficient_outcomes", "first_failed_gate": "evidence_floor"},
              bridge_decided_at=NOW - BRIDGE_WAITING_STALE_AFTER - timedelta(days=1))
    assert stale["reason_code"] == "bridge_waiting_stale:insufficient_outcomes"
    assert stale["lesson"]["code"] == "bridge_waiting_stale"
    bridge_blocked = d(run_status="completed", candidate_status="validated",
                       bridge={"status": "BLOCKED", "first_failed_gate": "parent_consistency"})
    assert (bridge_blocked["stage"], bridge_blocked["outcome"]) == ("bridge_blocked", OUTCOME_BLOCKED)
    assert bridge_blocked["terminal"] is False
    assert bridge_blocked["lesson"]["code"] == "bridge_gate_blocked"
    chall = d(run_status="completed", candidate_status="challenger", challenger_id=uuid4(), challenger_event="marked_eligible")
    assert chall["stage"] == "challenger"
    shadow = d(run_status="completed", candidate_status="challenger", challenger_id=uuid4(), challenger_event="shadow_started", shadow_event="started")
    assert shadow["stage"] == "shadow"
    done = d(run_status="completed", candidate_status="challenger", challenger_id=uuid4(), challenger_event="shadow_completed", shadow_event="completed")
    assert (done["stage"], done["reason_code"]) == ("shadow_completed", "awaiting_promotion_gate")
    rejected_gate = d(run_status="completed", candidate_status="challenger", challenger_id=uuid4(),
                      challenger_event="rejected", challenger_reason_code="shadow_underperformance",
                      promotion_decision="REJECTED", promotion_reason_code="shadow_underperformance")
    assert (rejected_gate["stage"], rejected_gate["outcome"]) == ("promotion_rejected", OUTCOME_NOT_SUPPORTED)
    assert rejected_gate["lesson"]["code"] == "promotion_gate_economic_rejection"
    policy_gate = d(
        run_status="completed", candidate_status="challenger", challenger_id=uuid4(),
        promotion_decision="REJECTED", promotion_reason_code="policy_precondition_failed",
    )
    assert (policy_gate["stage"], policy_gate["outcome"]) == ("promotion_rejected", OUTCOME_BLOCKED)
    assert policy_gate["terminal"] is False
    assert policy_gate["lesson"]["code"] == "promotion_gate_policy_blocked"
    deferred = d(run_status="completed", candidate_status="challenger", challenger_id=uuid4(), promotion_decision="DEFERRED")
    assert deferred["stage"] == "promotion_deferred"
    promoted = d(run_status="completed", candidate_status="promoted", challenger_id=uuid4(), challenger_event="promoted",
                 promotion_decision="PROMOTED", champion_action="promoted", champion_health={"status": "HEALTHY"})
    assert (promoted["stage"], promoted["outcome"]) == ("promoted", OUTCOME_SUPPORTED)
    assert promoted["paper_monitoring"]["champion_health_status"] == "HEALTHY"
    rolled = d(run_status="completed", candidate_status="promoted", challenger_id=uuid4(), challenger_event="promoted",
               promotion_decision="PROMOTED", champion_action="rollback", champion_reason_code="drawdown_breach")
    assert (rolled["stage"], rolled["outcome"], rolled["reason_code"]) == ("rolled_back", OUTCOME_NOT_SUPPORTED, "drawdown_breach")
    assert rolled["lesson"]["code"] == "promoted_then_rolled_back"


class _FollowupRepository:
    def __init__(self, rows):
        self.rows = rows
        self.upserts = []
        self.health_calls = 0

    async def followup_chain_rows(self):
        return self.rows

    async def champion_health(self):
        self.health_calls += 1
        return {"status": "HEALTHY"}

    async def upsert_hypothesis_outcome(self, **kwargs):
        self.upserts.append(kwargs)
        return kwargs


def test_followup_job_upserts_every_row_and_reads_health_once() -> None:
    repo = _FollowupRepository([
        _chain(),
        _chain(hypothesis_identity_fingerprint="b" * 64, run_status="completed", candidate_status="promoted",
               challenger_id=uuid4(), challenger_event="promoted", promotion_decision="PROMOTED", champion_action="promoted"),
        _chain(hypothesis_identity_fingerprint="c" * 64, run_status="completed", candidate_status="promoted",
               challenger_id=uuid4(), challenger_event="promoted", promotion_decision="PROMOTED", champion_action="promoted"),
    ])
    result = asyncio.run(run_advisor_followup_once(repository=repo, now=NOW))
    assert result == {"rows": 3, "updated": 3, "terminal": 2, "errors": 0}
    assert repo.health_calls == 1
    assert repo.upserts[1]["lesson"]["paper_monitoring"]["champion_health_status"] == "HEALTHY"
    assert repo.upserts[0]["stage"] == "queued"


def test_report_flags_queued_advisor_runs_without_runner_and_stale_bridge() -> None:
    report = build_agent_advisor_report(_evidence(
        validation_runs=[{
            "run_id": uuid4(), "run_status": "queued", "stage": "queued",
            "hypothesis_identity_fingerprint": "a" * 64, "source_candidate_id": uuid4(),
            "candidate_status": "draft", "final_status": None, "parameter": "entry_threshold",
            "direction": "decrease", "created_by": ADVISOR_CANDIDATE_CREATED_BY,
        }],
        hypothesis_outcomes=[{
            "hypothesis_identity_fingerprint": "b" * 64, "stage": "bridge_waiting", "outcome": OUTCOME_PENDING,
            "reason_code": "bridge_waiting_stale:insufficient_outcomes", "lineage": "momentum-day",
            "parameter": "entry_threshold", "direction": "decrease", "candidate_id": None, "lesson": {},
        }],
        sections={"agents": {"available": True}, "outcomes": {"available": True},
                  "validation_runs": {"available": True}, "hypothesis_outcomes": {"available": True}},
        settings={**ALL_FLAGS_ON, "research_auto_parameter_evolution_enabled": False},
    ))
    codes = {f["code"] for f in report["findings"]}
    assert "advisor_runs_queued_runner_disabled" in codes
    assert "hypothesis_bridge_waiting_stale" in codes


# ---------------------------------------------------------------------------
# 3. Autonomous hand-off
# ---------------------------------------------------------------------------


class _Settings:
    advisor_auto_hypothesis_enabled = True
    advisor_validation_queue_enabled = True
    advisor_auto_hypothesis_interval_hours = 24
    advisor_auto_hypothesis_daily_limit = 1
    advisor_inactivity_window_days = 90


class _AdvisorRepository:
    def __init__(self, evidence, last_at=None, queued_today=0, awaiting_runner=0, last_run=None):
        self.evidence = evidence
        self.last_at = last_at
        self.queued_today = queued_today
        self.awaiting_runner = awaiting_runner
        self.last_run = last_run
        self.saved = []
        self.runs = []
        self.collect_calls = []
        self.count_calls = []

    async def latest_autonomy_run(self):
        return self.last_run

    async def save_autonomy_run(self, *, run):
        self.runs.append(run)
        return {"id": len(self.runs), "status": run["status"], "observed_at": run["observed_at"]}

    async def count_advisor_runs_awaiting_runner(self):
        return self.awaiting_runner

    async def latest_inactivity_analysis_at(self):
        return self.last_at

    async def count_advisor_hypotheses_queued_since(self, *, since):
        self.count_calls.append(since)
        return self.queued_today

    async def collect_evidence(self, **kwargs):
        self.collect_calls.append(kwargs)
        return self.evidence

    async def save_inactivity_analysis(self, *, analysis, hand_off, observed_at):
        self.saved.append((analysis, hand_off))
        return {"id": len(self.saved)}, True


class _CandidateRepository:
    def __init__(self):
        self.created = []

    async def create_advisor_candidate(self, **kwargs):
        self.created.append(kwargs)
        return {"id": kwargs["candidate_id"], **kwargs}, True


class _EvolutionRepository:
    def __init__(self):
        self.queued = []

    async def get_parameter_hypothesis_run(self, *, hypothesis_identity_fingerprint):
        return None

    async def enqueue_parameter_run(self, **kwargs):
        self.queued.append(kwargs)
        return {"id": uuid4(), "status": "queued", "reused": False}


def _autonomy_evidence(agents, **overrides):
    rows = []
    for agent in agents:
        threshold = Decimal(str(agent["genome"]["entry_threshold"]))
        rows += [
            {**_period(w, ("range", "trend_up")[w % 2], decisions=120, max_score=str(threshold - Decimal("0.01")), near=20),
             "agent_id": agent["id"], "genome_fingerprint": None, "strategy_version_id": None}
            for w in range(8)
        ]
    evidence = _evidence(
        agents=agents,
        risk_reasons=[{**r, "agent_id": a["id"]} for a in agents for r in _hold_rows(300)],
        decision_stats=[{**r, "agent_id": a["id"]} for a in agents for r in _decision_rows(decisions=300, max_score="0.21", p90="0.12")],
        decision_scores=[],
        validation_runs=[],
        inactivity_periods=rows,
        window={"decision_hours": 168, "outcome_days": 30, "inactivity_window_days": 90},
        sections={
            "agents": {"available": True}, "outcomes": {"available": True},
            "inactivity_periods": {"available": True}, "validation_runs": {"available": True},
            "hypothesis_outcomes": {"available": True},
        },
        settings={**ALL_FLAGS_ON, "advisor_validation_queue_enabled": True},
    )
    evidence.update(overrides)
    return evidence


def test_autonomy_is_default_off_and_respects_interval_and_daily_limit() -> None:
    first = _seed_agent(reachability=WEAK)
    second = _seed_agent(reachability=WEAK, id="22222222-2222-4222-8222-222222222222", agent_number=8)
    evidence = _autonomy_evidence([first, second])

    disabled = type("S", (), {**vars(_Settings), "advisor_auto_hypothesis_enabled": False})()
    repo = _AdvisorRepository(evidence)
    result = asyncio.run(run_advisor_autonomous_learning_once(
        settings=disabled, advisor_repository=repo, candidate_repository=_CandidateRepository(),
        evolution_repository=_EvolutionRepository(), now=NOW,
    ))
    assert result["status"] == "disabled" and repo.collect_calls == []
    assert Settings().advisor_auto_hypothesis_enabled is False
    assert Settings().advisor_followup_enabled is False

    recent = _AdvisorRepository(evidence, last_at=NOW - timedelta(hours=2))
    result = asyncio.run(run_advisor_autonomous_learning_once(
        settings=_Settings(), advisor_repository=recent, candidate_repository=_CandidateRepository(),
        evolution_repository=_EvolutionRepository(), now=NOW,
    ))
    assert result["status"] == "skipped_interval" and recent.collect_calls == []

    repo = _AdvisorRepository(evidence, last_at=NOW - timedelta(days=2))
    candidates, evolution = _CandidateRepository(), _EvolutionRepository()
    result = asyncio.run(run_advisor_autonomous_learning_once(
        settings=_Settings(), advisor_repository=repo, candidate_repository=candidates,
        evolution_repository=evolution, now=NOW,
    ))
    assert result["status"] == "ran"
    assert result["hypotheses_queued"] == 1
    assert result["hypotheses_blocked"] == 1  # second deferred by the daily limit
    assert len(evolution.queued) == 1 and len(candidates.created) == 1
    assert candidates.created[0]["evidence"]["provenance"]["created_by"] == ADVISOR_CANDIDATE_CREATED_BY
    assert repo.collect_calls == [{"decision_hours": 168, "outcome_days": 30, "inactivity_window_days": 90}]
    statuses = sorted(hand_off["status"] for _, hand_off in repo.saved)
    assert statuses == ["deferred", "queued"]
    assert all(hand_off["authority"]["genome_mutation"] is False for _, hand_off in repo.saved)
    assert result["authority"]["ai_calls"] is False


def test_persisted_utc_daily_budget_survives_worker_restart() -> None:
    agent = _seed_agent(reachability=WEAK)
    evidence = _autonomy_evidence([agent])
    fast = type("FastSettings", (), {
        **vars(_Settings), "advisor_auto_hypothesis_interval_hours": 1,
    })()
    repo = _AdvisorRepository(evidence, last_at=NOW - timedelta(hours=2), queued_today=1)
    candidates, evolution = _CandidateRepository(), _EvolutionRepository()
    result = asyncio.run(run_advisor_autonomous_learning_once(
        settings=fast, advisor_repository=repo, candidate_repository=candidates,
        evolution_repository=evolution, now=NOW,
    ))
    assert result["status"] == "ran"
    assert result["hypotheses_queued"] == 0
    assert result["hypotheses_blocked"] == 1
    assert repo.saved[0][1]["reason"] == "daily_limit_reached"
    assert not candidates.created and not evolution.queued
    assert len(repo.count_calls) == 1
    assert repo.count_calls[0].hour == 0 and repo.count_calls[0].minute == 0


def test_multi_regime_query_fallback_and_online_migration_policy() -> None:
    source = (BACKEND / "app/services/agent_advisor_repository.py").read_text()
    assert source.count("d.strategy_snapshot->'deterministic_market_regime'->>'regime'") >= 2
    migration = (BACKEND / "postgres/migrations/079_agent_advisor_autonomous_learning.sql").read_text()
    assert "create index if not exists agent_decisions_agent_created_idx" not in migration.lower()


def test_autonomy_fails_closed_if_essential_evidence_source_fails() -> None:
    agent = _seed_agent(reachability=WEAK)
    evidence = _autonomy_evidence([agent])
    evidence["sections"]["hypothesis_outcomes"] = {"available": False, "error": "database unavailable"}
    repo = _AdvisorRepository(evidence)
    candidates, evolution = _CandidateRepository(), _EvolutionRepository()
    result = asyncio.run(run_advisor_autonomous_learning_once(
        settings=_Settings(), advisor_repository=repo,
        candidate_repository=candidates, evolution_repository=evolution, now=NOW,
    ))
    assert result["status"] == "blocked_evidence_unavailable"
    assert result["missing_sources"] == ["hypothesis_outcomes"]
    assert result["hypotheses_queued"] == 0
    assert repo.saved == [] and not candidates.created and not evolution.queued
    assert repo.count_calls == []


def test_autonomy_blocks_legacy_sizing_and_prior_not_supported() -> None:
    agent = _seed_agent(reachability=WEAK)
    baseline = get_strategy_baseline("momentum-day")
    identity = hypothesis_identity(
        lineage="momentum-day", parent_genome_fingerprint=genome_fingerprint(baseline.genome),
        mutation_kind=MUTATION_KIND_NUMERIC, parameter="entry_threshold", direction="decrease",
    )
    evidence = _autonomy_evidence([agent], hypothesis_outcomes=[{
        "hypothesis_identity_fingerprint": identity, "stage": "rejected", "outcome": OUTCOME_NOT_SUPPORTED,
        "reason_code": "holdout_underperformance", "lesson": {}, "candidate_id": None, "evolution_run_id": None,
    }])
    evidence["sections"]["hypothesis_outcomes"] = {"available": True}
    repo = _AdvisorRepository(evidence)
    evolution = _EvolutionRepository()
    result = asyncio.run(run_advisor_autonomous_learning_once(
        settings=_Settings(), advisor_repository=repo, candidate_repository=_CandidateRepository(),
        evolution_repository=evolution, now=NOW,
    ))
    assert result["hypotheses_queued"] == 0 and evolution.queued == []
    assert repo.saved[0][1]["status"] == "blocked"
    assert "hypothesis_previously_not_supported" in repo.saved[0][1]["reason"]


def test_config_validators_keep_autonomy_behind_learning_and_queue() -> None:
    with pytest.raises(ValueError, match="ADVISOR_AUTO_HYPOTHESIS_ENABLED requires LEARNING_ENABLED"):
        Settings(advisor_auto_hypothesis_enabled=True)
    with pytest.raises(ValueError, match="ADVISOR_VALIDATION_QUEUE_ENABLED=true"):
        Settings(advisor_auto_hypothesis_enabled=True, learning_enabled=True, database_backend="postgres", database_url="postgresql://x/y")
    with pytest.raises(ValueError, match="ADVISOR_FOLLOWUP_ENABLED requires LEARNING_ENABLED"):
        Settings(advisor_followup_enabled=True)
    with pytest.raises(ValueError, match="DAILY_LIMIT"):
        Settings(advisor_auto_hypothesis_daily_limit=6)
    with pytest.raises(ValueError, match="INACTIVITY_WINDOW_DAYS"):
        Settings(advisor_inactivity_window_days=7)
    with pytest.raises(ValueError, match="ADVISOR_FOLLOWUP_ENABLED=true"):
        Settings(
            advisor_auto_hypothesis_enabled=True, advisor_validation_queue_enabled=True,
            learning_enabled=True, database_backend="postgres", database_url="postgresql://x/y",
        )
    ok = Settings(
        advisor_auto_hypothesis_enabled=True, advisor_validation_queue_enabled=True,
        advisor_followup_enabled=True,
        learning_enabled=True, database_backend="postgres", database_url="postgresql://x/y",
    )
    assert ok.advisor_auto_hypothesis_daily_limit == 1


class _WorkerSettings:
    learning_enabled = True
    learning_auto_paper_analysis_enabled = False
    database_url = "postgresql://example/test"
    learning_horizon_list: list[int] = []
    market_data_provider = "paper"
    learning_decision_batch_size = 100
    paper_venue_shadow_enabled = False
    advisor_followup_enabled = True
    advisor_auto_hypothesis_enabled = True


def test_learning_worker_runs_phase3_jobs_only_when_enabled(monkeypatch) -> None:
    from tests.test_auto_paper_learning_worker import (
        _CalibrationRepository,
        _KnowledgeForwardRepository,
        _LearningRepository,
    )

    calls: list[str] = []
    monkeypatch.setattr(learning_worker, "get_settings", lambda: _WorkerSettings())
    monkeypatch.setattr(learning_worker, "PostgresLearningRepository", lambda **kwargs: _LearningRepository())
    monkeypatch.setattr(learning_worker, "PostgresConfidenceCalibrationRepository", lambda **kwargs: _CalibrationRepository())
    monkeypatch.setattr(learning_worker, "PostgresKnowledgeForwardRepository", lambda **kwargs: _KnowledgeForwardRepository())
    monkeypatch.setattr(learning_worker, "PostgresKnowledgeRepository", lambda **kwargs: object())
    monkeypatch.setattr(learning_worker, "PostgresAgentAdvisorRepository", lambda **kwargs: object())
    monkeypatch.setattr(learning_worker, "PostgresStrategyCandidateRepository", lambda **kwargs: object())
    monkeypatch.setattr(learning_worker, "PostgresClosedLearningEvolutionRepository", lambda **kwargs: object())

    async def fake_followup(**kwargs):
        calls.append("followup")
        return {"rows": 2, "updated": 2, "terminal": 0, "errors": 0}

    async def fake_autonomy(**kwargs):
        calls.append("autonomy")
        return {"status": "ran", "hypotheses_queued": 1, "hypotheses_blocked": 0, "errors": 0}

    monkeypatch.setattr(learning_worker, "run_advisor_followup_once", fake_followup)
    monkeypatch.setattr(learning_worker, "run_advisor_autonomous_learning_once", fake_autonomy)
    result = asyncio.run(learning_worker.run_learning_cycle())
    assert calls == ["followup", "autonomy"]
    assert result["advisor_followup_rows"] == 2
    assert result["advisor_auto_hypotheses_queued"] == 1

    calls.clear()
    off = type("Off", (_WorkerSettings,), {"advisor_followup_enabled": False, "advisor_auto_hypothesis_enabled": False})
    monkeypatch.setattr(learning_worker, "get_settings", lambda: off())
    result = asyncio.run(learning_worker.run_learning_cycle())
    assert calls == []
    assert result["advisor_followup_rows"] == 0 and result["advisor_auto_hypotheses_queued"] == 0


# ---------------------------------------------------------------------------
# Database-backed (requires migrated TEST_DATABASE_URL)
# ---------------------------------------------------------------------------


def test_phase3_persistence_in_isolated_postgres() -> None:
    from psycopg import AsyncConnection

    from app.services.agent_advisor_repository import PostgresAgentAdvisorRepository

    dsn = os.getenv("TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("requires migrated isolated TEST_DATABASE_URL")
    identity = uuid4().hex + uuid4().hex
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
                "values (%s, 'momentum-day', 'python', 'phase3-test', 1000, 1000, 1000, 1000, "
                "'paper', '{}'::jsonb)",
                (agent_id,),
            )
        try:
            analysis = analyze_agent_inactivity(
                agent={**_seed_agent(), "id": str(agent_id)},
                period_rows=[_period(w, "range", decisions=120, max_score="0.30", near=20) for w in range(8)],
                root_cause=_weak_root_cause(), window_days=90,
            )
            analysis["lineage"] = "momentum-day"
            first, created = await repo.save_inactivity_analysis(
                analysis=analysis, hand_off={"status": "blocked", "reason": "x"}, observed_at=NOW,
            )
            second, created_again = await repo.save_inactivity_analysis(
                analysis=analysis, hand_off={"status": "queued"}, observed_at=NOW + timedelta(hours=1),
            )
            assert created is True and created_again is False and first["id"] == second["id"]
            assert (await repo.latest_inactivity_analysis_at()) >= NOW + timedelta(hours=1)
            latest = [row for row in await repo.list_inactivity_analyses() if row["agent_id"] == agent_id]
            assert latest[0]["hand_off"]["status"] == "queued"

            run_id = uuid4()
            row = await repo.upsert_hypothesis_outcome(
                hypothesis_identity_fingerprint=identity, evolution_run_id=run_id, candidate_id=None,
                lineage="momentum-day", parameter="entry_threshold", direction="decrease",
                created_by=ADVISOR_CANDIDATE_CREATED_BY, stage="queued", outcome="pending",
                reason_code="queued", lesson={}, observed_at=NOW,
            )
            assert len(row["stage_history"]) == 1
            same = await repo.upsert_hypothesis_outcome(
                hypothesis_identity_fingerprint=identity, evolution_run_id=run_id, candidate_id=None,
                lineage="momentum-day", parameter="entry_threshold", direction="decrease",
                created_by=ADVISOR_CANDIDATE_CREATED_BY, stage="queued", outcome="pending",
                reason_code="queued", lesson={}, observed_at=NOW + timedelta(hours=1),
            )
            assert len(same["stage_history"]) == 1
            moved = await repo.upsert_hypothesis_outcome(
                hypothesis_identity_fingerprint=identity, evolution_run_id=run_id, candidate_id=None,
                lineage="momentum-day", parameter="entry_threshold", direction="decrease",
                created_by=ADVISOR_CANDIDATE_CREATED_BY, stage="rejected", outcome="not_supported",
                reason_code="holdout", lesson={"code": "walk_forward_rejected"}, observed_at=NOW + timedelta(hours=2),
            )
            assert len(moved["stage_history"]) == 2 and moved["outcome"] == "not_supported"
            outcomes = [r for r in await repo.list_hypothesis_outcomes() if r["hypothesis_identity_fingerprint"] == identity]
            assert outcomes[0]["lesson"]["code"] == "walk_forward_rejected"
            # Read-only queries execute against the real schema.
            assert await repo.followup_chain_rows() is not None
            async with await AsyncConnection.connect(dsn, autocommit=True) as conn:
                conn.row_factory = __import__("psycopg.rows", fromlist=["dict_row"]).dict_row
                assert await repo._inactivity_periods(conn, [agent_id], NOW - timedelta(days=90)) == []
        finally:
            async with await AsyncConnection.connect(dsn, autocommit=True) as conn:
                await conn.execute("delete from public.agent_advisor_hypothesis_outcomes where hypothesis_identity_fingerprint = %s", (identity,))
                await conn.execute("delete from public.agent_advisor_inactivity_analyses where agent_id = %s", (agent_id,))
                await conn.execute("delete from public.agents where id = %s", (agent_id,))

    asyncio.run(check())
