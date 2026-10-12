"""Read-only, deterministic diagnosis shared by Advisor and the Learning Worker.

This composes *existing* current-strategy root-cause, Risk Guard, inactivity
and learning evidence. It never infers repair permission from a diagnosis.
Historical lineage-level learning runs are context, not current-genome proof.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from app.services.agent_root_cause import (
    EXECUTION_HALTED,
    LIFECYCLE_NO_NEW_ENTRY,
    RISK_GUARD_BLOCK,
    STRUCTURAL,
)

DIAGNOSIS_VERSION = "agent-self-diagnosis-v1"
# These are classifications returned by analyze_agent_root_cause, not the
# separate inactivity analysis labels ("structural", "technical_fault").
_BLOCKING_ROOT_CLASSES = STRUCTURAL | frozenset({
    EXECUTION_HALTED,
    LIFECYCLE_NO_NEW_ENTRY,
    RISK_GUARD_BLOCK,
})
_AUTHORITY = {
    "observational_only": True,
    "automatic_repair": False,
    "risk_guard_mutation": False,
    "genome_mutation": False,
    "paper_execution": False,
    "live_execution": False,
}


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
        return number if number.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def _latest_recovery_rejection(row: dict[str, Any], *, lifecycle_state: str) -> bool:
    """Recent PROBATION rejection is unresolved only if no newer BUY approval."""
    if lifecycle_state != "PROBATION":
        return False
    verified_unresolved = row.get("probation_recovery_unresolved")
    if verified_unresolved is not None:
        return bool(verified_unresolved)
    if int(row.get("recovery_min_notional_rejections") or 0) <= 0:
        return False
    rejected_at = row.get("latest_recovery_min_notional_rejection_at")
    approved_at = row.get("latest_approved_buy_at")
    if rejected_at is None:
        return False
    return approved_at is None or rejected_at > approved_at


def build_agent_self_diagnosis(
    *,
    agent: dict[str, Any],
    row: dict[str, Any],
    risk: dict[str, Any] | None,
    root_cause: dict[str, Any] | None,
    inactivity: dict[str, Any] | None,
    learning_analyses: list[dict[str, Any]] | None,
    source_status: dict[str, bool],
    recovery_plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Prioritize observed blockers without inventing causes or permissions."""
    lifecycle = str(agent.get("lifecycle_state") or "").upper()
    halted = bool(agent.get("execution_halted"))
    drawdown = None
    equity = _decimal(agent.get("net_equity_usd"))
    peak = _decimal(agent.get("peak_net_equity_usd"))
    if equity is not None and peak is not None and peak > 0:
        drawdown = max(Decimal("0"), (peak - equity) / peak)

    genome = agent.get("genome") or {}
    threshold = _decimal(genome.get("entry_threshold")) if isinstance(genome, dict) else None
    max_score = _decimal(row.get("max_score"))
    decisions = (row.get("evidence_status") or {}).get("decisions_in_window")
    buy_signals = (row.get("evidence_status") or {}).get("buy_signals_in_window")
    current_outcomes = row.get("outcomes")
    learning_rows = [
        {
            "symbol": item.get("symbol"),
            "sample_size": item.get("sample_size"),
            "evidence_quality": item.get("evidence_quality"),
            "analyzer_version": item.get("analyzer_version"),
        }
        for item in (learning_analyses or [])
        if item.get("lineage") == agent.get("lineage")
    ] if source_status.get("learning_analyses", False) else None

    gaps = [
        str(g.get("code"))
        for g in (inactivity or {}).get("evidence_gaps") or []
        if isinstance(g, dict) and g.get("code")
    ]
    summary = (inactivity or {}).get("summary") or {}
    qualifying_weeks = summary.get("periods_qualified")
    risk_rejections = (
        dict((risk or {}).get("rejected_entry_reasons") or {})
        if source_status.get("risk_evaluations", False) else None
    )
    risk_blocked = (
        source_status.get("risk_evaluations", False)
        and _latest_recovery_rejection(row, lifecycle_state=lifecycle)
    )
    root_class = (root_cause or {}).get("classification")

    # Priority is ordered: do not describe lack of trades as a weak market
    # signal when execution is halted or Risk Guard prevents entry.
    if halted or lifecycle in {"DEAD", "RETIRED"}:
        state, cause, next_step = (
            "blocked", "execution_halted_or_retired", "investigate_lifecycle_halt"
        )
    elif not source_status.get("risk_evaluations", False) or not source_status.get("decisions", False):
        state, cause, next_step = (
            "incomplete", "critical_evidence_unavailable", "restore_evidence_sources"
        )
    elif root_cause is not None and root_cause.get("gate_integrity_ok") is False:
        state, cause, next_step = (
            "blocked", "required_component_gate_integrity",
            "investigate_required_component_contract",
        )
    elif risk_blocked:
        # An open position is already handled by the existing protective-exit
        # loop. A mathematical flat-account deadlock is not auto-fixable
        # without violating the currently approved risk policy.
        plan_status = (recovery_plan or {}).get("status")
        plan_reason = (recovery_plan or {}).get("reason")
        plan_action = (recovery_plan or {}).get("action")
        if plan_status in {"auto_recovering", "blocked", "incomplete"}:
            state, cause, next_step = plan_status, plan_reason, plan_action
        else:
            state, cause, next_step = (
                "blocked", "probation_min_notional_recovery_lock",
                "inspect_position_capacity_and_expiry",
            )
    elif root_cause is None:
        state, cause, next_step = (
            "incomplete", "root_cause_unavailable", "restore_diagnostic_inputs"
        )
    elif root_class in _BLOCKING_ROOT_CLASSES:
        state, cause, next_step = (
            "blocked", str(root_class), "investigate_existing_root_cause"
        )
    elif (
        decisions is not None and int(decisions) > 0
        and buy_signals == 0 and threshold is not None
        and max_score is not None and max_score < threshold
    ):
        state, cause, next_step = (
            "waiting_for_evidence" if "qualified_periods" in gaps else "investigate",
            "signal_below_entry_threshold",
            "collect_independent_periods" if "qualified_periods" in gaps
            else "research_signal_economics",
        )
    elif current_outcomes == 0 and (buy_signals or 0) > 0:
        state, cause, next_step = (
            "waiting_for_evidence", "no_current_strategy_closed_outcomes",
            "trace_trade_execution_and_closures",
        )
    elif (buy_signals or 0) > 0:
        # Inactivity evidence floors must not reclassify a trading agent
        # as idle; it belongs to the separate Learning Analyzer track.
        state, cause, next_step = (
            "monitoring", "trading_agent_learning_track",
            "continue_existing_learning_pipeline",
        )
    elif gaps:
        state, cause, next_step = (
            "waiting_for_evidence", "inactivity_evidence_gaps",
            "collect_independent_periods",
        )
    else:
        state, cause, next_step = (
            "monitoring", "no_confirmed_technical_blocker",
            "continue_existing_learning_pipeline",
        )

    return {
        "version": DIAGNOSIS_VERSION,
        "state": state,
        "primary_cause": cause,
        "next_step": next_step,
        "health": {
            "lifecycle_state": lifecycle or None,
            "execution_halted": halted,
            "execution_halt_reason": agent.get("execution_halt_reason"),
            "drawdown_fraction": drawdown,
        },
        "signals": {
            "root_cause": root_class,
            "decisions_in_window": decisions,
            "buy_signals_in_window": buy_signals,
            "entry_threshold": threshold,
            "max_score": max_score,
            "vetoed_buys_in_window": row.get("vetoed_buys"),
            "required_component_gate_integrity_ok": (
                root_cause.get("gate_integrity_ok") if root_cause else None
            ),
        },
        "risk_guard": {
            "rejected_entry_reasons": risk_rejections,
            "unresolved_probation_min_notional": bool(risk_blocked),
            "approved_entries_in_window": row.get("approved_entries"),
            "recovery_plan": recovery_plan,
        },
        "learning": {
            "current_strategy_closed_outcomes_in_window": current_outcomes,
            "inactivity_classification": (inactivity or {}).get("classification"),
            "qualified_weeks": qualifying_weeks,
            "evidence_gaps": gaps if inactivity is not None else None,
            "lineage_level_analyses": learning_rows,
            "lineage_analyses_are_current_genome_proof": False,
        },
        "sources": dict(source_status),
        "authority": dict(_AUTHORITY),
    }


__all__ = ["DIAGNOSIS_VERSION", "build_agent_self_diagnosis"]
