"""Focused tests for the evidence-only, unified agent diagnosis."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.services.agent_root_cause import (
    EXECUTION_HALTED,
    LIFECYCLE_NO_NEW_ENTRY,
    RISK_GUARD_BLOCK,
    STRUCTURAL,
)
from app.services.agent_self_diagnosis import build_agent_self_diagnosis

NOW = datetime(2026, 10, 11, 18, 0, tzinfo=timezone.utc)
SOURCES = {
    "risk_evaluations": True,
    "decisions": True,
    "outcomes": True,
    "inactivity_periods": True,
    "learning_analyses": True,
}


def _diagnose(*, agent=None, row=None, root_cause=None, inactivity=None,
              risk=None, sources=None, analyses=None):
    base_agent = {
        "lineage": "momentum-day",
        "lifecycle_state": "ACTIVE",
        "execution_halted": False,
        "execution_halt_reason": None,
        "net_equity_usd": "84",
        "peak_net_equity_usd": "100",
        "genome": {"entry_threshold": "0.26"},
    }
    base_row = {
        "lifecycle_state": "ACTIVE",
        "evidence_status": {
            "decisions_in_window": 100,
            "buy_signals_in_window": 10,
        },
        "outcomes": 5,
        "max_score": "0.41",
        "approved_entries": 2,
        "recovery_min_notional_rejections": 0,
    }
    base_agent.update(agent or {})
    base_row.update(row or {})
    return build_agent_self_diagnosis(
        agent=base_agent,
        row=base_row,
        risk=risk if risk is not None else {"rejected_entry_reasons": {}},
        root_cause=root_cause if root_cause is not None else {"classification": "trading"},
        inactivity=inactivity if inactivity is not None else {
            "classification": "trading",
            "summary": {"periods_qualified": 2},
            "evidence_gaps": [],
        },
        learning_analyses=analyses if analyses is not None else [],
        source_status=sources if sources is not None else SOURCES,
    )


def test_probation_min_notional_has_priority_over_trading() -> None:
    diagnosis = _diagnose(
        agent={"lifecycle_state": "PROBATION"},
        row={
            "recovery_min_notional_rejections": 9,
            "latest_recovery_min_notional_rejection_at": NOW,
            "latest_approved_buy_at": NOW - timedelta(hours=1),
        },
        risk={"rejected_entry_reasons": {"risk_policy_below_min_notional": 9}},
    )
    assert diagnosis["state"] == "blocked"
    assert diagnosis["primary_cause"] == "probation_min_notional_recovery_lock"
    assert diagnosis["next_step"] == "inspect_position_capacity_and_expiry"
    assert diagnosis["risk_guard"]["unresolved_probation_min_notional"] is True
    assert diagnosis["authority"]["automatic_repair"] is False
    assert diagnosis["authority"]["risk_guard_mutation"] is False


def test_newer_approved_buy_does_not_leave_stale_recovery_lock() -> None:
    diagnosis = _diagnose(
        agent={"lifecycle_state": "PROBATION"},
        row={
            "recovery_min_notional_rejections": 9,
            "latest_recovery_min_notional_rejection_at": NOW - timedelta(hours=1),
            "latest_approved_buy_at": NOW,
        },
    )
    assert diagnosis["state"] == "monitoring"
    assert diagnosis["risk_guard"]["unresolved_probation_min_notional"] is False


def test_execution_halt_takes_priority_over_risk_and_signals() -> None:
    diagnosis = _diagnose(
        agent={"execution_halted": True, "execution_halt_reason": "health_guard"},
        row={"recovery_min_notional_rejections": 10,
             "latest_recovery_min_notional_rejection_at": NOW},
    )
    assert diagnosis["primary_cause"] == "execution_halted_or_retired"
    assert diagnosis["health"]["execution_halt_reason"] == "health_guard"


def test_no_buy_signal_remains_evidence_limited() -> None:
    diagnosis = _diagnose(
        agent={"genome": {"entry_threshold": "0.48"}},
        row={
            "evidence_status": {"decisions_in_window": 11000, "buy_signals_in_window": 0},
            "max_score": "0.245",
            "outcomes": 0,
        },
        root_cause={"classification": "neutral_market_signal"},
        inactivity={
            "classification": "insufficient_evidence",
            "summary": {"periods_qualified": 1},
            "evidence_gaps": [{"code": "qualified_periods"}],
        },
    )
    assert diagnosis["state"] == "waiting_for_evidence"
    assert diagnosis["primary_cause"] == "signal_below_entry_threshold"
    assert diagnosis["learning"]["qualified_weeks"] == 1
    assert diagnosis["learning"]["evidence_gaps"] == ["qualified_periods"]
    assert diagnosis["signals"]["buy_signals_in_window"] == 0


def test_missing_risk_source_never_means_no_rejections() -> None:
    diagnosis = _diagnose(
        sources={**SOURCES, "risk_evaluations": False},
        row={"recovery_min_notional_rejections": 4,
             "latest_recovery_min_notional_rejection_at": NOW},
    )
    assert diagnosis["state"] == "incomplete"
    assert diagnosis["primary_cause"] == "critical_evidence_unavailable"
    assert diagnosis["risk_guard"]["rejected_entry_reasons"] is None
    assert diagnosis["risk_guard"]["unresolved_probation_min_notional"] is False


def test_learning_analyses_are_explicitly_lineage_only() -> None:
    diagnosis = _diagnose(
        analyses=[
            {"lineage": "momentum-day", "symbol": "BTC/USD", "sample_size": 24,
             "evidence_quality": "insufficient", "analyzer_version": "learning-analyzer-v1"},
            {"lineage": "macro-swing", "symbol": "ETH/USD", "sample_size": 15},
        ],
    )
    learning = diagnosis["learning"]
    assert len(learning["lineage_level_analyses"]) == 1
    assert learning["lineage_level_analyses"][0]["symbol"] == "BTC/USD"
    assert learning["lineage_analyses_are_current_genome_proof"] is False


def test_null_score_does_not_invent_signal_failure() -> None:
    diagnosis = _diagnose(
        row={"max_score": None,
             "evidence_status": {"decisions_in_window": 100, "buy_signals_in_window": 0}},
        root_cause={"classification": "insufficient_evidence"},
    )
    assert diagnosis["primary_cause"] != "signal_below_entry_threshold"


def test_trading_agent_is_not_idle_because_of_missing_weeks() -> None:
    diagnosis = _diagnose(
        inactivity={
            "classification": "trading",
            "summary": {"periods_qualified": 2},
            "evidence_gaps": [{"code": "qualified_periods"}],
        },
    )
    assert diagnosis["state"] == "monitoring"
    assert diagnosis["primary_cause"] == "trading_agent_learning_track"


def test_required_component_gate_integrity_blocks_research() -> None:
    diagnosis = _diagnose(
        root_cause={"classification": "trading", "gate_integrity_ok": False},
    )
    assert diagnosis["state"] == "blocked"
    assert diagnosis["primary_cause"] == "required_component_gate_integrity"
    assert diagnosis["signals"]["required_component_gate_integrity_ok"] is False
    assert diagnosis["authority"]["paper_execution"] is False


@pytest.mark.parametrize(
    "root_class",
    sorted(STRUCTURAL | {EXECUTION_HALTED, LIFECYCLE_NO_NEW_ENTRY, RISK_GUARD_BLOCK}),
)
def test_canonical_root_cause_blockers_propagate_to_self_diagnosis(root_class: str) -> None:
    diagnosis = _diagnose(
        root_cause={"classification": root_class, "gate_integrity_ok": True},
        row={
            "evidence_status": {
                "decisions_in_window": 100,
                "buy_signals_in_window": 0,
            },
            "max_score": "0.10",
            "outcomes": 0,
        },
    )
    assert diagnosis["state"] == "blocked"
    assert diagnosis["primary_cause"] == root_class
    assert diagnosis["next_step"] == "investigate_existing_root_cause"
    assert diagnosis["authority"]["automatic_repair"] is False
    assert diagnosis["authority"]["risk_guard_mutation"] is False
    assert diagnosis["authority"]["paper_execution"] is False
    assert diagnosis["authority"]["live_execution"] is False


@pytest.mark.parametrize(
    "root_class",
    ["neutral_market_signal", "weak_signal", "safety_filter_block",
     "insufficient_evidence"],
)
def test_legitimate_waiting_and_evidence_gaps_are_not_structural_blockers(
    root_class: str,
) -> None:
    diagnosis = _diagnose(
        root_cause={"classification": root_class, "gate_integrity_ok": True},
        row={
            "evidence_status": {
                "decisions_in_window": 100,
                "buy_signals_in_window": 0,
            },
            "max_score": "0.10",
            "outcomes": 0,
        },
    )
    assert diagnosis["state"] != "blocked"
    assert diagnosis["authority"]["automatic_repair"] is False


def test_missing_evidence_prioritized_over_structural_root_cause() -> None:
    diagnosis = _diagnose(
        root_cause={"classification": "mathematically_unreachable"},
        sources={**SOURCES, "decisions": False},
    )
    assert diagnosis["state"] == "incomplete"
    assert diagnosis["primary_cause"] == "critical_evidence_unavailable"
