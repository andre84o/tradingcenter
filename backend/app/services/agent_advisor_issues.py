"""Strategy Advisor issue ledger: identity, evidence, routing, verification.

The advisor report (``agent_advisor.py``) is recomputed from current
evidence on every build, so a finding disappears as soon as a window moves
or a source is down. This module turns findings into persistent issues:

* **Identity.** One issue per problem type, agent or component, symbol and
  strategy version (``issue_identity``). A repeated diagnosis updates the
  same issue; it never creates a duplicate.
* **Evidence.** Every issue carries an evidence label (``VERIFIED``,
  ``OBSERVED``, ``HYPOTHESIS``, ``INSUFFICIENT_EVIDENCE``, ``STALE``) and,
  separately from its severity, the completeness of the data it rests on.
* **Routing.** ``plan_action`` sends each problem kind to the component that
  already owns it: the advisor's validation queue (Research Runner), the
  Learning Analyzer track, Root Cause/Inactivity Learning, a code-change
  prompt and pull request, a service repair plan, the existing evidence
  collection, a separate manual decision (Risk Guard, configuration) or a
  link to an issue that already covers it. Nothing here executes a trade,
  edits a genome, Risk Guard, PAPER or LIVE, or promotes a Champion.
* **Verification.** An issue becomes ``RESOLVED_VERIFIED`` only when a
  per-problem probe observed the healthy condition positively in at least
  ``VERIFY_MIN_CLEAN_OBSERVATIONS`` complete reports spanning
  ``VERIFY_MIN_SPAN``. A finding that merely left the window, an unavailable
  source, an AI opinion, a pull request or a queued job never closes an
  issue. A problem seen again after resolution reopens the same issue and
  keeps its history.

Everything here is pure and deterministic; persistence lives in
``agent_advisor_issue_repository.py``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import re
from typing import Any

from app.services.capability_repair_policy import (
    RepairPolicyError,
    approved_files_for_plan,
)
from app.services.knowledge_bank import to_json_compatible


ISSUE_LEDGER_VERSION = "agent-advisor-issues-v1"
IDENTITY_VERSION = "advisor-issue-identity-v1"
ACTION_PLAN_VERSION = "advisor-issue-action-v1"

# Only the default dashboard window feeds the ledger, so one identity is
# always judged on the same evidence window.
LEDGER_DECISION_HOURS = 24
LEDGER_OUTCOME_DAYS = 30

OPEN = "OPEN"
ANALYZING = "ANALYZING"
AWAITING_APPROVAL = "AWAITING_APPROVAL"
FIX_PENDING = "FIX_PENDING"
FIX_IN_PROGRESS = "FIX_IN_PROGRESS"
VERIFYING = "VERIFYING"
RESOLVED_VERIFIED = "RESOLVED_VERIFIED"
REOPENED = "REOPENED"
BLOCKED = "BLOCKED"
STATUSES = (
    OPEN,
    ANALYZING,
    AWAITING_APPROVAL,
    FIX_PENDING,
    FIX_IN_PROGRESS,
    VERIFYING,
    RESOLVED_VERIFIED,
    REOPENED,
    BLOCKED,
)

PRESENCE_OBSERVED = "observed"
PRESENCE_CLEAN = "clean"
PRESENCE_NOT_OBSERVED = "not_observed"
PRESENCE_UNAVAILABLE = "source_unavailable"
PRESENCE_SUPERSEDED = "superseded"

LABEL_VERIFIED = "VERIFIED"
LABEL_OBSERVED = "OBSERVED"
LABEL_HYPOTHESIS = "HYPOTHESIS"
LABEL_INSUFFICIENT = "INSUFFICIENT_EVIDENCE"
LABEL_STALE = "STALE"

# Verification needs repeated positive evidence, not one quiet report.
VERIFY_MIN_CLEAN_OBSERVATIONS = 2
VERIFY_MIN_SPAN = timedelta(hours=1)
# Evidence older than this is shown STALE, whatever the finding said.
STALE_AFTER = timedelta(hours=24)
# An ANALYZING marker older than this belongs to a call that died.
ANALYZING_TIMEOUT = timedelta(minutes=10)
# After a deployed code fix, a problem observed again later than this grace
# means the fix did not work.
SYSTEM_DEPLOY_GRACE = timedelta(minutes=15)

KIND_SERVICE = "broken_service"
KIND_CODE = "code_defect"
KIND_PARAMETERS = "strategy_parameters"
KIND_LOSING = "losing_strategy"
KIND_INACTIVE = "inactive_agent"
KIND_EVIDENCE = "missing_evidence"
KIND_RISK_GUARD = "risk_guard_block"
KIND_CONFIGURATION = "configuration"
KIND_PIPELINE = "research_pipeline"

ROUTE_RESEARCH = "research_validation"
ROUTE_LEARNING = "learning_analysis"
ROUTE_INACTIVITY = "inactivity_learning"
ROUTE_CODE = "code_change"
ROUTE_SERVICE = "service_repair_plan"
ROUTE_EVIDENCE = "evidence_collection"
ROUTE_MANUAL = "manual_decision"
ROUTE_LINK = "link_existing"
APPROVABLE_ROUTES = frozenset({ROUTE_RESEARCH, ROUTE_CODE, ROUTE_SERVICE})

# Positive or purely contextual findings are not problems.
EXCLUDED_CODES = frozenset(
    {
        "agent_profitable",
        "historical_strategy_outcomes_excluded",
        "worker_health_unobservable",
        # A research strategy's regime/risk profile is context, not a problem.
        "research_regime_profile",
    }
)

PROBLEM_KIND_BY_CODE: dict[str, str] = {
    # flow and services
    "worker_unhealthy": KIND_SERVICE,
    "data_not_fresh": KIND_SERVICE,
    "component_unavailable": KIND_SERVICE,
    "ai_budget_blocked": KIND_CONFIGURATION,
    "ai_provider_budget_blocked": KIND_CONFIGURATION,
    "advisor_evidence_unavailable": KIND_SERVICE,
    "advisor_autonomy_not_running": KIND_SERVICE,
    "advisor_autonomy_blocked": KIND_SERVICE,
    "agent_not_evaluated": KIND_SERVICE,
    "approved_buy_missing_order": KIND_SERVICE,
    "buy_order_without_fill": KIND_SERVICE,
    "risk_evaluations_missing_for_decisions": KIND_SERVICE,
    "no_active_agents": KIND_SERVICE,
    # verified code / schema defects
    "halt_reason_constraint_mismatch": KIND_CODE,
    "normalization_gate_integrity": KIND_CODE,
    # configuration (operator decisions)
    "learning_worker_disabled": KIND_CONFIGURATION,
    "improvement_loop_disabled": KIND_CONFIGURATION,
    "advisor_runs_queued_runner_disabled": KIND_CONFIGURATION,
    "learning_backlog": KIND_SERVICE,
    # Risk Guard and halts
    "entries_blocked_by_risk_guard": KIND_RISK_GUARD,
    "entries_partially_blocked": KIND_RISK_GUARD,
    "agent_execution_halted": KIND_RISK_GUARD,
    # strategy parameters and inactivity
    "agent_structurally_cannot_buy": KIND_PARAMETERS,
    "score_never_reaches_threshold": KIND_PARAMETERS,
    "buy_signals_vetoed": KIND_PARAMETERS,
    "legacy_genome_runtime_defaults": KIND_PARAMETERS,
    # losing strategies
    "agent_losing_money": KIND_LOSING,
    "friction_destroys_edge": KIND_LOSING,
    "high_friction_drag": KIND_LOSING,
    "entries_without_opportunity": KIND_LOSING,
    "profit_giveback": KIND_LOSING,
    "stop_loss_dominates": KIND_LOSING,
    "max_hold_exits_losing": KIND_LOSING,
    "underperforms_holding": KIND_LOSING,
    "regime_concentrated_losses": KIND_LOSING,
    "agent_capital_eroding": KIND_LOSING,
    "ai_cost_exceeds_profit": KIND_LOSING,
    # evidence
    "no_learning_evidence": KIND_EVIDENCE,
    "learning_evidence_below_floor": KIND_EVIDENCE,
    "learning_analysis_missing": KIND_EVIDENCE,
    "inactivity_insufficient_evidence": KIND_EVIDENCE,
    # research pipeline
    "no_challengers": KIND_PIPELINE,
    "promotion_blockers": KIND_PIPELINE,
    "champion_health": KIND_PIPELINE,
    "research_recommendation": KIND_PIPELINE,
    "hypothesis_bridge_waiting_stale": KIND_PIPELINE,
}

_NO_TRADE_RISK_CODES = frozenset({"entries_blocked_by_risk_guard", "entries_partially_blocked"})
_NO_TRADE_REACH_CODES = frozenset(
    {"agent_structurally_cannot_buy", "score_never_reaches_threshold", "buy_signals_vetoed"}
)
_EXECUTION_CODES = frozenset(
    {"approved_buy_missing_order", "buy_order_without_fill", "risk_evaluations_missing_for_decisions"}
)
_PROFIT_CODES = frozenset(code for code, kind in PROBLEM_KIND_BY_CODE.items() if kind == KIND_LOSING) - {
    "agent_capital_eroding"
}
# Minimum closed outcomes, and new outcomes since the problem was last seen,
# before a profitability problem may be called gone. Same floors as the
# report's warning threshold and rule floor.
VERIFY_MIN_OUTCOMES = 10
VERIFY_MIN_NEW_OUTCOMES = 5
# Research states in which a hypothesis counts as handled by the research chain.
_HANDLED_VALIDATION_STATUSES = frozenset({"queued", "running", "validated", "challenger", "promoted"})

# System findings whose source is read in full on every build: absence from
# a report whose source section is available is positive evidence.
_SYSTEM_SOURCE_SECTION = {
    "advisor_autonomy_not_running": "autonomy_runs",
    "advisor_autonomy_blocked": "autonomy_runs",
    "no_learning_evidence": "learning_analyses",
    "learning_evidence_below_floor": "learning_analyses",
    "learning_analysis_missing": "learning_analyses",
    "no_challengers": "challenger_states",
    "promotion_blockers": "promotion_decisions",
    "research_recommendation": "research_recommendations",
    "hypothesis_bridge_waiting_stale": "hypothesis_outcomes",
    "no_active_agents": "agents",
}

# Where each problem is computed, so a prompt or an AI analysis points to the
# classifier, never to an unverified "defect line". Every path exists in the
# repository (tests/test_agent_advisor_issues.py checks it).
_ADVISOR_FILES = (
    "backend/app/services/agent_advisor.py",
    "backend/app/services/agent_advisor_repository.py",
)
FILES_BY_KIND: dict[str, tuple[str, ...]] = {
    KIND_SERVICE: (
        "backend/app/services/worker_health.py",
        "backend/app/services/monitoring.py",
        "docs/worker-release-operations.md",
    ),
    KIND_CODE: (
        "backend/app/services/agent_root_cause.py",
        "backend/app/services/component_reachability_audit.py",
        "docs/migration-ledger-legacy.md",
    ),
    KIND_PARAMETERS: (
        "backend/app/services/agent_root_cause.py",
        "backend/app/services/agent_recommendations.py",
        "backend/app/services/agent_advisor_queue.py",
    ),
    KIND_LOSING: (
        "backend/app/services/agent_advisor_statistics.py",
        "backend/app/services/agent_economic_case.py",
        "backend/app/services/agent_recommendations.py",
    ),
    KIND_INACTIVE: (
        "backend/app/services/agent_inactivity_learning.py",
        "backend/app/services/agent_root_cause.py",
        "backend/app/services/agent_advisor_autonomy.py",
    ),
    KIND_EVIDENCE: (
        "backend/app/workers/learning.py",
        "backend/app/services/agent_inactivity_learning.py",
    ),
    KIND_RISK_GUARD: (
        "backend/app/services/risk.py",
        "backend/app/services/probation_auto_recovery.py",
        "docs/agent-lifecycle-policy-v1.md",
    ),
    KIND_CONFIGURATION: (
        "backend/app/config.py",
        "docs/advisor-autonomous-activation.md",
    ),
    KIND_PIPELINE: (
        "backend/app/services/agent_advisor_followup.py",
        "backend/app/services/autonomous_challenger_bridge.py",
    ),
}

_CLASSIFIED_IN = {
    "worker_unhealthy": "agent_advisor.py: _worker_findings",
    "data_not_fresh": "agent_advisor.py: _freshness_findings",
    "component_unavailable": "agent_advisor.py: _component_findings",
    "ai_budget_blocked": "agent_advisor.py: _ai_budget_findings",
    "ai_provider_budget_blocked": "agent_advisor.py: _ai_budget_findings",
    "advisor_evidence_unavailable": "agent_advisor.py: _section_findings",
    "learning_worker_disabled": "agent_advisor.py: _settings_findings",
    "learning_backlog": "agent_advisor.py: _settings_findings",
    "improvement_loop_disabled": "agent_advisor.py: _settings_findings",
    "halt_reason_constraint_mismatch": "agent_advisor.py: _schema_findings",
    "normalization_gate_integrity": "agent_advisor.py: build_agent_advisor_report (root cause gate check)",
    "approved_buy_missing_order": "agent_advisor.py: _execution_findings",
    "buy_order_without_fill": "agent_advisor.py: _execution_findings",
    "agent_capital_eroding": "agent_advisor.py: _capital_findings",
    "legacy_genome_runtime_defaults": "agent_advisor.py: _legacy_genome_findings",
}


class AdvisorIssueError(RuntimeError):
    """A refused issue operation; ``code`` is shown to the operator."""

    def __init__(self, code: str, message: str | None = None) -> None:
        self.code = code
        super().__init__(message or code)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _fingerprint(value: Any) -> str:
    encoded = json.dumps(
        to_json_compatible(value), sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str
    ).encode("utf-8")
    return sha256(encoded).hexdigest()


def _as_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return None


def _float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Identity and classification
# ---------------------------------------------------------------------------


def problem_kind(finding: dict[str, Any]) -> str:
    code = str(finding.get("code") or "")
    if code.startswith("inactivity_") and code != "inactivity_insufficient_evidence":
        return KIND_INACTIVE
    if code in PROBLEM_KIND_BY_CODE:
        return PROBLEM_KIND_BY_CODE[code]
    category = str(finding.get("category") or "")
    return {
        "flow": KIND_SERVICE,
        "no_trades": KIND_PARAMETERS,
        "profitability": KIND_LOSING,
        "learning": KIND_EVIDENCE,
        "research": KIND_PIPELINE,
    }.get(category, KIND_SERVICE)


def is_issue_finding(finding: dict[str, Any]) -> bool:
    return str(finding.get("code") or "") not in EXCLUDED_CODES


def issue_identity(finding: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Stable identity: problem type, component/agent, symbol, strategy."""
    scope = finding.get("scope") or {}
    scope_type = "agent" if scope.get("type") == "agent" else "system"
    identity = {
        "version": IDENTITY_VERSION,
        "problem_type": str(finding.get("code") or ""),
        "scope_type": scope_type,
        "agent_id": str(scope["agent_id"]) if scope.get("agent_id") else None,
        "component": scope.get("component") or scope.get("unit"),
        "symbol": scope.get("symbol"),
        "candidate_id": scope.get("candidate_id"),
        "recommendation_key": scope.get("recommendation_key"),
        "strategy_version_id": scope.get("strategy_version_id") if scope_type == "agent" else None,
        "genome_fingerprint": scope.get("genome_fingerprint") if scope_type == "agent" else None,
    }
    return "advisor-issue:" + _fingerprint(identity)[:32], identity


def _stable(value: Any) -> Any:
    """Bucket volatile numbers so routine polls do not change the evidence."""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int):
        if value <= 0:
            return "0" if value == 0 else "<0"
        for edge, label in ((5, "1-4"), (20, "5-19"), (100, "20-99"), (1000, "100-999")):
            if value < edge:
                return label
        return "1000+"
    number = _float(value) if isinstance(value, (float, str)) else None
    if number is not None and (not isinstance(value, str) or re.fullmatch(r"-?\d+(\.\d+)?", value.strip())):
        if number == 0:
            return 0.0
        from math import floor, log10

        digits = 1 - int(floor(log10(abs(number))))
        return round(number, digits)
    if isinstance(value, dict):
        return {str(key): _stable(item) for key, item in sorted(value.items()) if key != "statistics"}
    if isinstance(value, (list, tuple)):
        return [_stable(item) for item in value[:20]]
    return str(value)[:200]


def issue_evidence_fingerprint(finding: dict[str, Any], *, label: str, route: str) -> str:
    """Identity of the evidence an analysis or approval was made on."""
    return _fingerprint(
        {
            "version": ISSUE_LEDGER_VERSION,
            "code": finding.get("code"),
            "severity": finding.get("severity"),
            "tier": finding.get("evidence_tier"),
            "label": label,
            "route": route,
            "evidence": _stable(finding.get("evidence") or {}),
        }
    )


def evidence_label(finding: dict[str, Any], *, agent_row: dict[str, Any] | None) -> str:
    """How much the finding is established, separate from its severity."""
    code = str(finding.get("code") or "")
    tier = finding.get("evidence_tier")
    kind = problem_kind(finding)
    if code in {"inactivity_insufficient_evidence", "learning_evidence_below_floor", "no_learning_evidence"}:
        return LABEL_INSUFFICIENT
    if kind in {KIND_LOSING, KIND_PARAMETERS, KIND_INACTIVE} and agent_row is not None:
        status = agent_row.get("evidence_status") or {}
        if kind == KIND_LOSING and code != "agent_capital_eroding" and not status.get(
            "sufficient_for_profitability_analysis"
        ):
            return LABEL_INSUFFICIENT
        if kind in {KIND_PARAMETERS, KIND_INACTIVE} and not status.get("sufficient_for_no_trade_analysis"):
            return LABEL_INSUFFICIENT
    if tier == "observation":
        return LABEL_INSUFFICIENT
    if tier == "indicative":
        return LABEL_OBSERVED
    if tier == "statistically_supported":
        return LABEL_OBSERVED
    if finding.get("hypothesis_family") or kind == KIND_PIPELINE:
        return LABEL_HYPOTHESIS
    if kind == KIND_INACTIVE:
        inactivity = (agent_row or {}).get("inactivity") or {}
        return LABEL_OBSERVED if inactivity.get("confidence") == "high" else LABEL_HYPOTHESIS
    # Flow, schema, settings, halts and reachability are read directly from
    # persisted state or computed from the genome: deterministic facts.
    return LABEL_VERIFIED


def data_completeness(
    finding: dict[str, Any],
    *,
    report: dict[str, Any],
    agent_row: dict[str, Any] | None,
) -> dict[str, Any]:
    """Completeness of the evidence behind one issue (not its severity)."""
    sections = report.get("evidence_sections") or {}
    missing = sorted(name for name, section in sections.items() if not section.get("available", False))
    notes: list[str] = []
    level = "complete"
    if missing:
        level = "partial"
    window = report.get("window") or {}
    if agent_row is not None:
        excluded = agent_row.get("excluded_historical_outcomes")
        if excluded:
            notes.append("older_strategy_outcomes_excluded")
        status = agent_row.get("evidence_status") or {}
        kind = problem_kind(finding)
        if kind == KIND_LOSING and not status.get("sufficient_for_profitability_analysis"):
            notes.append("closed_outcomes_below_rule_floor")
            level = "partial"
        if kind in {KIND_PARAMETERS, KIND_INACTIVE} and not status.get("sufficient_for_no_trade_analysis"):
            notes.append("decisions_below_analysis_floor")
            level = "partial"
        if (agent_row.get("genome_identity") or {}).get("legacy"):
            notes.append("legacy_genome_runtime_defaults")
    tier = finding.get("evidence_tier")
    if tier in {"observation", "indicative"}:
        notes.append(f"statistical_tier_{tier}")
    if finding.get("code") == "advisor_evidence_unavailable":
        level = "unavailable"
    return {
        "level": level,
        "missing_sections": missing,
        "notes": notes,
        "window": {
            "decision_hours": window.get("decision_hours"),
            "outcome_days": window.get("outcome_days"),
            "inactivity_window_days": window.get("inactivity_window_days"),
        },
        "row_limits": {"outcomes": 5000, "agents": 200},
    }


# ---------------------------------------------------------------------------
# Linked work and routing
# ---------------------------------------------------------------------------


def _agent_row(report: dict[str, Any], agent_id: str | None) -> dict[str, Any] | None:
    if not agent_id:
        return None
    for row in report.get("agents") or []:
        if str(row.get("agent_id")) == str(agent_id):
            return row
    return None


def _agent_label(row: dict[str, Any]) -> str:
    number = row.get("agent_number")
    lineage = str(row.get("lineage") or "agent")
    return f"#{number} {lineage}" if number is not None else lineage


def matching_recommendation(
    finding: dict[str, Any],
    agent_row: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """The advisor recommendation that addresses this finding, if any."""
    if agent_row is None:
        return None
    code = str(finding.get("code") or "")
    cause = str((agent_row.get("root_cause") or {}).get("classification") or "")
    kind = problem_kind(finding)
    candidates = [
        rec
        for rec in agent_row.get("recommendations") or []
        if rec.get("root_cause_code") == code
        or (kind in {KIND_PARAMETERS, KIND_INACTIVE} and cause and rec.get("root_cause_code") == cause)
        or (code == "agent_losing_money" and rec.get("problem_domain") in {"entry", "exit", "risk", "regime", "signal"})
    ]
    track = [
        rec for rec in candidates
        if (rec.get("validation") or {}).get("mechanism") == "autonomous_parameter_track"
    ]
    for pool in (
        [rec for rec in track if (rec.get("validation") or {}).get("status") in _HANDLED_VALIDATION_STATUSES],
        [rec for rec in track if (rec.get("validation") or {}).get("queueable")],
        track,
        candidates,
    ):
        if pool:
            return sorted(pool, key=lambda rec: int(rec.get("priority") or 99))[0]
    return None


def linked_work(
    finding: dict[str, Any],
    *,
    report: dict[str, Any],
    agent_row: dict[str, Any] | None,
    component_issues: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Where the same problem is already handled (deterministic).

    ``component_issues`` maps an unavailable component role to its system
    issue key and the agents it blocks: an agent issue caused by that
    component is linked to it instead of being worked on twice.
    """
    rec = matching_recommendation(finding, agent_row)
    validation = (rec or {}).get("validation") or {}
    inactivity = (agent_row or {}).get("inactivity") or {}
    persisted = inactivity.get("persisted") or {}
    process = (agent_row or {}).get("process") or {}
    duplicate_of = None
    scope = finding.get("scope") or {}
    if agent_row is not None and scope.get("type") == "agent":
        label = _agent_label(agent_row)
        blockers = set(((agent_row.get("root_cause") or {}).get("blockers")) or [])
        for role, item in sorted(component_issues.items()):
            if f"required_component:{role}" in blockers or label in item["blocked_agents"]:
                duplicate_of = item["issue_key"]
                break
    return to_json_compatible(
        {
            "recommendation": (
                {
                    "id": rec.get("id"),
                    "code": rec.get("code"),
                    "title": rec.get("title"),
                    "evidence_tier": rec.get("evidence_tier"),
                    "validation_status": validation.get("status"),
                    "queueable": bool(validation.get("queueable")),
                    "queue_enabled": bool(validation.get("queue_enabled")),
                    "blockers": list(validation.get("blockers") or []),
                    "evolution_run_id": validation.get("run_id"),
                    "candidate_id": validation.get("candidate_id"),
                    "hypothesis_identity_fingerprint": validation.get("hypothesis_identity_fingerprint"),
                    "follow_up": validation.get("follow_up"),
                    "proposed_change": rec.get("proposed_change"),
                    "path": validation.get("path"),
                }
                if rec
                else None
            ),
            "inactivity_hand_off": (
                {
                    "classification": inactivity.get("classification"),
                    "status": (persisted.get("hand_off") or {}).get("status"),
                    "reason": (persisted.get("hand_off") or {}).get("reason"),
                    "evolution_run_id": (persisted.get("hand_off") or {}).get("evolution_run_id"),
                    "evidence_gaps": [gap.get("code") for gap in inactivity.get("evidence_gaps") or []],
                }
                if inactivity
                else None
            ),
            "process": (
                {
                    "current_step": process.get("current_step"),
                    "current_status": process.get("current_status"),
                    "blocked_at": process.get("blocked_at"),
                    "blocking_reason": process.get("blocking_reason"),
                }
                if process
                else None
            ),
            "duplicate_of_key": duplicate_of,
        }
    )


def code_repair_scope(files: list[str]) -> dict[str, Any]:
    """Whether the Capability Center's AI code repair may touch these files.

    The hard repair policy (``capability_repair_policy.py``) is reused as is
    and never widened: the advisor's own modules and every shared trading
    module are outside it, so an advisor code defect is fixed through the
    generated prompt and a reviewed pull request instead.
    """
    try:
        approved_files_for_plan(files)
    except RepairPolicyError as exc:
        return {"auto_repair_allowed": False, "reason": "files_outside_capability_repair_scope", "detail": str(exc)}
    return {"auto_repair_allowed": True, "reason": None, "detail": None}


def route_for(finding: dict[str, Any], linked: dict[str, Any]) -> str:
    kind = problem_kind(finding)
    rec = linked.get("recommendation") or {}
    if linked.get("duplicate_of_key"):
        return ROUTE_LINK
    if kind in {KIND_PARAMETERS, KIND_LOSING, KIND_INACTIVE} and rec:
        # Only live or supported research counts as handled elsewhere; a
        # rejected or failed hypothesis falls back to the owning track.
        if rec.get("validation_status") in _HANDLED_VALIDATION_STATUSES:
            return ROUTE_LINK
        if rec.get("queueable"):
            return ROUTE_RESEARCH
    return {
        KIND_SERVICE: ROUTE_SERVICE,
        KIND_CODE: ROUTE_CODE,
        KIND_PARAMETERS: ROUTE_INACTIVITY,
        KIND_LOSING: ROUTE_LEARNING,
        KIND_INACTIVE: ROUTE_INACTIVITY,
        KIND_EVIDENCE: ROUTE_EVIDENCE,
        KIND_RISK_GUARD: ROUTE_MANUAL,
        KIND_CONFIGURATION: ROUTE_MANUAL,
        KIND_PIPELINE: ROUTE_LINK,
    }[kind]


_ROUTE_EXECUTES = {
    ROUTE_RESEARCH: (
        "Queue exactly this hypothesis through the advisor's validation queue "
        "(one post_trade candidate and one parameter_genome run). The isolated "
        "Research Runner validates it later: Replay -> purged walk-forward -> "
        "Regime Safety -> Evidence Policy -> challenger -> PAPER Shadow -> "
        "Promotion Gate -> Champion (operator). No genome, threshold, Risk Guard, "
        "PAPER or LIVE value changes."
    ),
    ROUTE_CODE: (
        "Record your approval of this code-change plan and its generated prompt. "
        "The change is made by Claude Code on a separate branch and reviewed in a "
        "pull request you link here; nothing is written to main, nothing is "
        "merged or deployed automatically."
    ),
    ROUTE_SERVICE: (
        "Record your approval of this repair plan. The steps are carried out by "
        "the operator with the existing release and worker procedures; no command "
        "is executed from here. The issue is verified by new observations."
    ),
}

_ROUTE_SUMMARY = {
    ROUTE_LEARNING: (
        "Handled by the Learning Analyzer track and its strategy validation; the "
        "advisor has no queueable hypothesis for this finding yet."
    ),
    ROUTE_INACTIVITY: (
        "Handled by Root Cause and Inactivity Learning (autonomous hand-off); no "
        "queueable hypothesis exists yet."
    ),
    ROUTE_EVIDENCE: (
        "Waits for the existing evidence collection (learning worker outcomes, "
        "forward labels, decisions). Nothing to approve."
    ),
    ROUTE_MANUAL: (
        "Requires a separate, explicit operator decision outside the advisor "
        "(Risk Guard, halts, flags or budgets). The advisor cannot change it."
    ),
    ROUTE_LINK: "Already handled elsewhere; follow the linked work.",
}


# What pressing "Approve Fix" does, shown before the operator decides.
# There is no AI repair effect: no advisor problem type is inside the
# Capability Center's repair policy (every advisor code plan touches
# agent_advisor.py, and the two code-defect types need a migration or shared
# gate code), and that policy is not widened. A code fix goes through the
# generated prompt and a reviewed pull request the operator links.
EFFECT_RESEARCH_VALIDATION = "queues_research_validation"
EFFECT_MANUAL_CODE_FIX = "records_manual_code_fix"
EFFECT_MANUAL_DECISION = "records_manual_decision"
EFFECT_NONE = "nothing_to_approve"

_APPROVAL_EFFECT = {
    ROUTE_RESEARCH: EFFECT_RESEARCH_VALIDATION,
    ROUTE_CODE: EFFECT_MANUAL_CODE_FIX,
    ROUTE_SERVICE: EFFECT_MANUAL_DECISION,
}


def plan_action(
    *,
    issue_key: str,
    finding: dict[str, Any],
    route: str,
    label: str,
    evidence_fp: str,
    linked: dict[str, Any],
) -> dict[str, Any]:
    """The exact action an approval would perform, or why none applies."""
    kind = problem_kind(finding)
    files = list(_ADVISOR_FILES) + list(FILES_BY_KIND.get(kind, ()))
    rec = linked.get("recommendation") or {}
    blockers: list[str] = []
    if route == ROUTE_RESEARCH:
        if not rec.get("queue_enabled"):
            blockers.append("advisor_validation_queue_disabled")
        blockers.extend(rec.get("blockers") or [])
    if route in APPROVABLE_ROUTES and label in {LABEL_INSUFFICIENT, LABEL_STALE}:
        blockers.append("insufficient_or_stale_evidence")
    steps: list[str] = []
    if route == ROUTE_RESEARCH:
        change = rec.get("proposed_change") or {}
        steps = [
            f"Queue recommendation {rec.get('id')} ({change.get('parameter')} {change.get('direction')})",
            "Research Runner: historical replay, purged walk-forward discovery/holdout",
            "Regime safety and Evidence Policy; challenger bridge; PAPER Shadow; Promotion Gate",
            "Champion activation stays a separate operator decision",
        ]
    elif route == ROUTE_CODE:
        steps = [
            "Generate the prompt from this issue and give it to Claude Code",
            "Change code and tests on a separate branch; open a pull request",
            "Link the pull request here; human review and merge stay manual",
            "After deploy the issue is verified by new observations",
        ]
    elif route == ROUTE_SERVICE:
        steps = [
            str(((finding.get("action") or {}).get("en")) or "Follow the finding's action"),
            "Use the documented release/worker procedures (docs/worker-release-operations.md)",
            "Wait for new observations; the issue closes only on positive evidence",
        ]
    plan = {
        "version": ACTION_PLAN_VERSION,
        "route": route,
        "issue_key": issue_key,
        "evidence_fingerprint": evidence_fp,
        "recommendation_id": rec.get("id") if route == ROUTE_RESEARCH else None,
        "hypothesis_identity_fingerprint": (
            rec.get("hypothesis_identity_fingerprint") if route == ROUTE_RESEARCH else None
        ),
        "steps": steps,
        "files": files if route == ROUTE_CODE else [],
    }
    approvable = route in APPROVABLE_ROUTES and not blockers
    return {
        "route": route,
        "requires_approval": route in APPROVABLE_ROUTES,
        "approvable": approvable,
        "blockers": blockers,
        "executes": _ROUTE_EXECUTES.get(route) or _ROUTE_SUMMARY.get(route),
        "steps": steps,
        "files": files,
        "classified_in": _CLASSIFIED_IN.get(str(finding.get("code") or ""), "agent_advisor.py"),
        "code_repair": code_repair_scope(files) if route == ROUTE_CODE else None,
        "approval_effect": _APPROVAL_EFFECT.get(route, EFFECT_NONE),
        "starts_ai_repair": False,
        "safety": {
            "paper_change": False,
            "live_change": False,
            "risk_guard_change": False,
            "champion_activation": False,
            "merge_to_main": False,
            "shell_execution": False,
        },
        "plan": plan,
        "action_fingerprint": _fingerprint(plan),
    }


# ---------------------------------------------------------------------------
# Verification probes
# ---------------------------------------------------------------------------


def _section_ok(report: dict[str, Any], name: str) -> bool:
    return bool(((report.get("evidence_sections") or {}).get(name) or {}).get("available", False))


def _scope_state(issue: dict[str, Any], report: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    """'present', 'superseded' or 'unavailable' for an agent issue."""
    if issue.get("scope_type") != "agent":
        return "present", None
    if not _section_ok(report, "agents"):
        return "unavailable", None
    row = _agent_row(report, issue.get("agent_id"))
    if row is None:
        return "superseded", None
    for key in ("strategy_version_id", "genome_fingerprint"):
        if issue.get(key) and row.get(key) and str(issue[key]) != str(row[key]):
            return "superseded", row
    return "present", row


def probe(
    issue: dict[str, Any],
    *,
    report: dict[str, Any],
    evidence: dict[str, Any],
) -> dict[str, Any]:
    """Is the healthy condition positively observed for an absent finding?

    Returns ``{"result": clean|not_observed|source_unavailable|superseded,
    "basis": ...}``. Problem types without a defined probe never resolve on
    their own: absence is ``not_observed`` only.
    """
    code = str(issue.get("problem_type") or "")
    identity = issue.get("identity") or {}
    component = identity.get("component")
    state, row = _scope_state(issue, report)
    if state != "present":
        return {"result": PRESENCE_SUPERSEDED if state == "superseded" else PRESENCE_UNAVAILABLE, "basis": f"scope_{state}"}

    def clean(basis: str) -> dict[str, Any]:
        return {"result": PRESENCE_CLEAN, "basis": basis}

    def unavailable(basis: str) -> dict[str, Any]:
        return {"result": PRESENCE_UNAVAILABLE, "basis": basis}

    def unverified(basis: str) -> dict[str, Any]:
        return {"result": PRESENCE_NOT_OBSERVED, "basis": basis}

    if code == "worker_unhealthy":
        workers = evidence.get("workers")
        if not workers:
            return unavailable("worker_health_unreadable")
        match = next((w for w in workers if str(w.get("unit")) == str(component)), None)
        if match is None or match.get("status") in {"unknown", "unavailable"}:
            return unavailable("worker_unit_unobservable")
        return clean("worker_status_healthy") if match.get("status") == "healthy" else unverified("worker_not_healthy")
    if code == "data_not_fresh":
        row_fresh = (evidence.get("freshness") or {}).get(str(component)) or {}
        status = str(row_fresh.get("status") or "")
        if not status or status == "unknown":
            return unavailable("freshness_unknown")
        return clean("source_fresh") if status in {"healthy", "observed"} else unverified("source_not_fresh")
    if code == "component_unavailable":
        components = evidence.get("components")
        if components is None:
            return unavailable("components_unreadable")
        item = (components or {}).get(str(component)) or {}
        if item.get("contribution_available") or item.get("availability") == "neutral_reserve":
            return clean("component_contributing")
        return unverified("component_still_unavailable") if item else unavailable("component_missing")
    if code in {"ai_budget_blocked", "ai_provider_budget_blocked"}:
        budget = evidence.get("ai_budget")
        if not budget:
            return unavailable("ai_budget_unreadable")
        if code == "ai_budget_blocked":
            return clean("budget_not_blocked") if not budget.get("blocked_reason") else unverified("budget_blocked")
        name = str(component or "").split(":", 1)[-1]
        blocked = {str(p.get("provider")) for p in budget.get("provider_hard_blocks") or []}
        return clean("provider_not_blocked") if name not in blocked else unverified("provider_blocked")
    if code == "advisor_evidence_unavailable":
        return clean("section_available") if _section_ok(report, str(component)) else unverified("section_unavailable")
    if code in {"learning_worker_disabled", "improvement_loop_disabled", "advisor_runs_queued_runner_disabled"}:
        # Re-read the flags the finding is computed from; a missing settings
        # snapshot proves nothing.
        from app.services.agent_advisor import IMPROVEMENT_LOOP_FLAGS

        settings = evidence.get("settings")
        if not settings:
            return unavailable("settings_unreadable")
        if code == "learning_worker_disabled":
            return clean("learning_enabled") if settings.get("learning_enabled") else unverified("learning_still_disabled")
        if code == "improvement_loop_disabled":
            off = [env for key, env in IMPROVEMENT_LOOP_FLAGS if not settings.get(key)]
            return clean("improvement_loop_enabled") if not off else unverified("improvement_loop_flags_off")
        if settings.get("research_auto_parameter_evolution_enabled"):
            return clean("parameter_evolution_runner_enabled")
        runs = evidence.get("validation_runs") if _section_ok(report, "validation_runs") else None
        if runs is None:
            return unavailable("validation_runs_unreadable")
        queued = [
            r for r in runs
            if str(r.get("run_status") or "") == "queued"
            and str(r.get("created_by") or "").startswith("agent-strategy-advisor")
        ]
        return clean("no_queued_advisor_runs") if not queued else unverified("advisor_runs_still_queued")
    if code == "learning_backlog":
        backlog = evidence.get("learning_backlog")
        if backlog is None:
            return unavailable("learning_backlog_unreadable")
        return clean("no_missing_outcomes") if int(backlog.get("missing_outcomes") or 0) == 0 else unverified("backlog_remaining")
    if code == "halt_reason_constraint_mismatch":
        from app.services.agent_advisor import halt_reason_constraint_ok

        allowed = halt_reason_constraint_ok(evidence.get("schema_checks"))
        if allowed is None:
            return unavailable("schema_checks_unreadable")
        return clean("schema_check_passed") if allowed else unverified("constraint_still_missing_value")
    if code in _SYSTEM_SOURCE_SECTION:
        section = _SYSTEM_SOURCE_SECTION[code]
        if not _section_ok(report, section):
            return unavailable(f"{section}_unavailable")
        if code == "no_active_agents":
            return clean("agents_present") if report.get("agents") else unverified("no_agents")
        return clean(f"{section}_read")
    if row is None:
        return unverified("no_probe_for_problem_type")

    status = row.get("evidence_status") or {}
    lifecycle = str(row.get("lifecycle_state") or "").upper()
    if code != "agent_capital_eroding" and lifecycle in {"RETIRED", "DEAD"}:
        # The advisor stops diagnosing a retired agent: absence is not health.
        return unverified(f"agent_{lifecycle.lower()}")
    if code != "agent_execution_halted" and row.get("execution_halted"):
        # A halted agent is not evaluated for flow, risk or profit findings.
        return unverified("agent_execution_halted")
    if code == "agent_execution_halted":
        return clean("agent_not_halted") if not row.get("execution_halted") else unverified("still_halted")
    if code == "agent_not_evaluated":
        if not _section_ok(report, "risk_evaluations"):
            return unavailable("risk_evaluations_unavailable")
        return clean("agent_evaluated") if (row.get("evaluations") or 0) > 0 else unverified("no_evaluations")
    if code in _NO_TRADE_RISK_CODES:
        if not (_section_ok(report, "risk_evaluations") and _section_ok(report, "decisions")):
            return unavailable("risk_or_decisions_unavailable")
        # Without new BUY requests there is nothing Risk Guard could approve;
        # with them, the same counts must no longer raise this finding.
        from app.services.agent_advisor import entry_block_code

        buys = row.get("buy_requests")
        approved = row.get("approved_entries")
        rejected = row.get("rejected_entries")
        if buys is None or approved is None or rejected is None:
            return unavailable("risk_counts_unreadable")
        if buys <= 0 or approved <= 0:
            return unverified("no_approved_buy_requests")
        if entry_block_code(int(buys), int(approved), int(rejected)) is not None:
            return unverified("entries_still_blocked")
        return clean("entries_approved")
    if code in _NO_TRADE_REACH_CODES:
        if not (_section_ok(report, "decisions") and _section_ok(report, "reachability")):
            return unavailable("decisions_or_reachability_unavailable")
        return (
            clean("reachable_with_sufficient_decisions")
            if status.get("sufficient_for_no_trade_analysis")
            else unverified("decisions_below_analysis_floor")
        )
    if code == "risk_evaluations_missing_for_decisions":
        if not _section_ok(report, "risk_evaluations"):
            return unavailable("risk_evaluations_unavailable")
        return clean("risk_evaluations_recorded") if (row.get("evaluations") or 0) > 0 else unverified("no_risk_evaluations")
    if code in _EXECUTION_CODES:
        if not _section_ok(report, "executions"):
            return unavailable("executions_unavailable")
        approved_buys = row.get("approved_buy_decisions")
        missing = row.get("missing_buy_orders")
        unfilled = row.get("unfilled_buy_orders")
        if approved_buys is None or missing is None or unfilled is None:
            return unavailable("execution_counts_unreadable")
        if code == "approved_buy_missing_order":
            if approved_buys <= 0:
                return unverified("no_approved_buys_to_check")
            return clean("approved_buys_have_orders") if missing == 0 else unverified("orders_still_missing")
        if (row.get("submitted_buy_orders") or 0) <= 0:
            return unverified("no_orders_to_check")
        return clean("orders_filled") if unfilled == 0 else unverified("orders_still_unfilled")
    if code in _PROFIT_CODES:
        if not _section_ok(report, "outcomes"):
            return unavailable("outcomes_unavailable")
        closed = int(row.get("outcomes") or 0)
        since = _as_dt(issue.get("last_observed_at"))
        new = sum(
            1
            for outcome in evidence.get("outcomes") or []
            if str(outcome.get("agent_id")) == str(row.get("agent_id"))
            and (outcome.get("entry_genome_fingerprint") in {None, row.get("genome_fingerprint")})
            and since is not None
            and (_as_dt(outcome.get("closed_at")) or since) > since
        )
        if closed >= VERIFY_MIN_OUTCOMES and new >= VERIFY_MIN_NEW_OUTCOMES:
            return clean("pattern_absent_in_new_outcomes")
        # A finding that only left the 30-day window proves nothing.
        return unverified("too_few_new_outcomes")
    if code == "agent_capital_eroding":
        # The detection condition, re-read from the current report row:
        # recovered only when equity is above the threshold and the agent
        # is out of PROBATION. A retired agent did not recover.
        from app.services.agent_advisor import capital_erosion_state

        state = capital_erosion_state(row)
        if state is None:
            return unavailable("capital_unreadable")
        lifecycle = state["lifecycle_state"]
        if lifecycle is None:
            return unavailable("lifecycle_state_unreadable")
        if lifecycle in {"RETIRED", "DEAD"}:
            return unverified(f"agent_{lifecycle.lower()}")
        if state["eroding"]:
            return unverified("capital_still_eroding")
        return clean("equity_recovered")
    if code == "normalization_gate_integrity":
        root = row.get("root_cause")
        if root is None:
            return unavailable("root_cause_unavailable")
        return clean("gate_enforced") if root.get("gate_integrity_ok", True) else unverified("gate_not_enforced")
    if code.startswith("inactivity_"):
        inactivity = row.get("inactivity")
        if inactivity is None or not _section_ok(report, "inactivity_periods"):
            return unavailable("inactivity_unavailable")
        classification = code.removeprefix("inactivity_")
        current = str(inactivity.get("classification") or "")
        if current == classification:
            return unverified("same_classification")
        if current == "insufficient_evidence":
            return unverified("now_insufficient_evidence")
        return clean(f"reclassified_{current}")
    if code == "legacy_genome_runtime_defaults":
        identity_row = row.get("genome_identity")
        if not isinstance(identity_row, dict) or "legacy" not in identity_row:
            return unavailable("genome_identity_unreadable")
        return clean("genome_not_legacy") if not identity_row.get("legacy") else unverified("still_legacy")
    return unverified("no_probe_for_problem_type")


# ---------------------------------------------------------------------------
# Reconcile one report into the ledger
# ---------------------------------------------------------------------------


def observe_report(
    report: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    """Issue candidates of one report, keyed by issue key."""
    findings = [f for f in report.get("findings") or [] if is_issue_finding(f)]
    component_issues: dict[str, dict[str, Any]] = {}
    for finding in findings:
        if finding.get("code") == "component_unavailable":
            key, _ = issue_identity(finding)
            role = str((finding.get("scope") or {}).get("component") or "")
            component_issues[role] = {
                "issue_key": key,
                "blocked_agents": {
                    str(label) for label in (finding.get("evidence") or {}).get("blocked_agents") or []
                },
            }
    observed: dict[str, dict[str, Any]] = {}
    for finding in findings:
        key, identity = issue_identity(finding)
        agent_row = _agent_row(report, identity.get("agent_id"))
        linked = linked_work(
            finding,
            report=report,
            agent_row=agent_row,
            component_issues=component_issues,
        )
        label = evidence_label(finding, agent_row=agent_row)
        route = route_for(finding, linked)
        evidence_fp = issue_evidence_fingerprint(finding, label=label, route=route)
        action = plan_action(
            issue_key=key,
            finding=finding,
            route=route,
            label=label,
            evidence_fp=evidence_fp,
            linked=linked,
        )
        observed[key] = {
            "issue_key": key,
            "identity": identity,
            "problem_type": identity["problem_type"],
            "problem_kind": problem_kind(finding),
            "category": finding.get("category"),
            "scope_type": identity["scope_type"],
            "agent_id": identity.get("agent_id"),
            "agent_number": (finding.get("scope") or {}).get("agent_number"),
            "lineage": (finding.get("scope") or {}).get("lineage"),
            "symbol": identity.get("symbol"),
            "component": identity.get("component"),
            "strategy_version_id": identity.get("strategy_version_id"),
            "genome_fingerprint": identity.get("genome_fingerprint"),
            "severity": finding.get("severity"),
            "evidence_label": label,
            "data_completeness": data_completeness(finding, report=report, agent_row=agent_row),
            "route": route,
            "duplicate_of_key": linked.get("duplicate_of_key"),
            "title": finding.get("title") or {},
            "latest_finding": to_json_compatible(finding),
            "linked": linked,
            "evidence_fingerprint": evidence_fp,
            "action": action,
        }
    return observed


def _status_without_action(candidate: dict[str, Any], linked: dict[str, Any]) -> tuple[str, str | None]:
    route = candidate["route"]
    action = candidate.get("action") or {}
    if route == ROUTE_MANUAL:
        return BLOCKED, "separate_manual_decision_required"
    if route == ROUTE_LINK:
        rec = linked.get("recommendation") or {}
        status = rec.get("validation_status")
        if status == "queued":
            return FIX_PENDING, "handled_by_queued_research_run"
        if status == "running":
            return FIX_IN_PROGRESS, "handled_by_running_research_run"
        if status in {"validated", "challenger", "promoted"}:
            return VERIFYING, "research_supported_awaiting_strategy_activation"
        if linked.get("duplicate_of_key"):
            return OPEN, "duplicate_of_existing_issue"
        return OPEN, "handled_by_existing_component"
    if action.get("approvable"):
        return AWAITING_APPROVAL, "action_ready_for_approval"
    if action.get("requires_approval") and action.get("blockers"):
        return BLOCKED, ",".join(action["blockers"])[:200]
    return OPEN, None


def _status_with_action(
    action_row: dict[str, Any],
    candidate: dict[str, Any] | None,
) -> tuple[str, str | None, dict[str, Any] | None]:
    """Issue status from the open action; optionally an action update."""
    route = action_row.get("route")
    status = action_row.get("status")
    if route == ROUTE_RESEARCH:
        rec = ((candidate or {}).get("linked") or {}).get("recommendation") or {}
        if rec.get("id") and rec.get("id") == (action_row.get("plan") or {}).get("recommendation_id"):
            validation_status = rec.get("validation_status")
            if validation_status == "running":
                return FIX_IN_PROGRESS, "research_run_running", (
                    {"status": "executing", "status_reason": "research_run_running"} if status != "executing" else None
                )
            if validation_status in {"validated", "challenger", "promoted"}:
                return VERIFYING, "research_supported_awaiting_strategy_activation", {
                    "status": "completed",
                    "status_reason": f"research_{validation_status}",
                    "result": {"validation_status": validation_status, "follow_up": rec.get("follow_up")},
                }
            if validation_status in {"rejected", "failed", "blocked"}:
                return OPEN, f"research_{validation_status}", {
                    "status": "failed",
                    "status_reason": f"research_{validation_status}",
                    "result": {"validation_status": validation_status, "follow_up": rec.get("follow_up")},
                }
        return FIX_PENDING, "research_run_queued", None
    if route == ROUTE_CODE:
        if not action_row.get("pr_number"):
            return FIX_PENDING, "awaiting_pull_request_link", None
        if action_row.get("deployed_release_sha"):
            return VERIFYING, "fix_deployed_awaiting_observation", None
        if action_row.get("pr_merged_at"):
            return FIX_IN_PROGRESS, "pull_request_merged_awaiting_deploy", None
        return FIX_IN_PROGRESS, "pull_request_open", None
    return FIX_PENDING, "awaiting_operator_repair", None


def _event(event_type: str, *, actor: str, from_status: str | None, to_status: str | None, **payload: Any) -> dict[str, Any]:
    return {
        "event_type": event_type,
        "actor": actor,
        "from_status": from_status,
        "to_status": to_status,
        "payload": to_json_compatible(payload),
    }


def reconcile_issue(
    *,
    existing: dict[str, Any] | None,
    candidate: dict[str, Any] | None,
    open_action: dict[str, Any] | None,
    report: dict[str, Any],
    evidence: dict[str, Any],
    now: datetime | None = None,
    actor: str = "advisor-sync",
) -> dict[str, Any]:
    """One issue's new state, the events to append and an action update.

    ``existing`` is the stored row (None for a new issue); ``candidate`` is
    this report's observation (None when the finding is absent).
    """
    now = now or _now()
    events: list[dict[str, Any]] = []
    action_update: dict[str, Any] | None = None
    if existing is None:
        assert candidate is not None
        row = {
            key: value
            for key, value in candidate.items()
            if key != "action"
        }
        row.update(
            {
                "identity_version": IDENTITY_VERSION,
                "status": OPEN,
                "status_reason": None,
                "presence": PRESENCE_OBSERVED,
                "first_observed_at": now,
                "last_observed_at": now,
                "last_evaluated_at": now,
                "observation_count": 1,
                "clean_observation_count": 0,
                "first_clean_at": None,
                "verification": {},
                "resolved_at": None,
                "reopen_count": 0,
                "report_fingerprint": report.get("evidence_fingerprint"),
            }
        )
        status, reason = _status_without_action(candidate, candidate.get("linked") or {})
        row["status"], row["status_reason"] = status, reason
        events.append(_event("opened", actor=actor, from_status=None, to_status=status, reason=reason,
                             evidence_label=row["evidence_label"], route=row["route"]))
        return {"row": row, "events": events, "action_update": None, "created": True}

    row = dict(existing)
    previous_status = str(row.get("status") or OPEN)
    row["last_evaluated_at"] = now
    analyzing = previous_status == ANALYZING
    analyzing_since = _as_dt(row.get("analyzing_since"))
    if analyzing and (analyzing_since is None or now - analyzing_since > ANALYZING_TIMEOUT):
        # The analysis call died; restore the status it interrupted.
        row["status"] = row.get("status_before_analysis") or OPEN
        row["status_before_analysis"] = None
        row["analyzing_since"] = None
        events.append(_event("analysis_failed", actor=actor, from_status=ANALYZING, to_status=row["status"],
                             reason="analysis_timed_out"))
        analyzing = False
        previous_status = row["status"]
    base_status = str(row.get("status_before_analysis") or OPEN) if analyzing else previous_status
    target_status = base_status
    target_reason = row.get("status_reason")

    if candidate is not None:
        for key in (
            "severity", "evidence_label", "data_completeness", "route", "duplicate_of_key", "title",
            "latest_finding", "linked", "category", "problem_kind", "agent_number", "lineage",
        ):
            row[key] = candidate[key]
        if candidate["evidence_fingerprint"] != existing.get("evidence_fingerprint"):
            events.append(_event("evidence_changed", actor=actor, from_status=None, to_status=None,
                                 previous=existing.get("evidence_fingerprint"), current=candidate["evidence_fingerprint"]))
        row["evidence_fingerprint"] = candidate["evidence_fingerprint"]
        row["report_fingerprint"] = report.get("evidence_fingerprint")
        row["presence"] = PRESENCE_OBSERVED
        row["last_observed_at"] = now
        row["observation_count"] = int(existing.get("observation_count") or 0) + 1
        row["clean_observation_count"] = 0
        row["first_clean_at"] = None
        if base_status == RESOLVED_VERIFIED:
            row["reopen_count"] = int(existing.get("reopen_count") or 0) + 1
            row["resolved_at"] = None
            target_status, target_reason = REOPENED, "problem_observed_again"
            events.append(_event("reopened", actor=actor, from_status=RESOLVED_VERIFIED, to_status=REOPENED,
                                 reopen_count=row["reopen_count"]))
        else:
            if base_status == VERIFYING and (row.get("verification") or {}).get("started_at"):
                events.append(_event("verification_failed", actor=actor, from_status=VERIFYING, to_status=None,
                                     reason="problem_observed_again"))
                row["verification"] = {}
            if open_action is not None:
                target_status, target_reason, action_update = _status_with_action(open_action, candidate)
                deployed_at = _as_dt(open_action.get("deployed_at"))
                grace = (
                    SYSTEM_DEPLOY_GRACE
                    if row.get("scope_type") == "system"
                    else timedelta(hours=int((report.get("window") or {}).get("decision_hours") or LEDGER_DECISION_HOURS))
                )
                if (
                    open_action.get("route") == ROUTE_CODE
                    and deployed_at is not None
                    and now - deployed_at > grace
                ):
                    action_update = {"status": "failed", "status_reason": "problem_persists_after_deploy"}
                    target_status, target_reason = OPEN, "problem_persists_after_deploy"
            else:
                status, reason = _status_without_action(candidate, candidate.get("linked") or {})
                if base_status == REOPENED and status in {OPEN, AWAITING_APPROVAL}:
                    # Keep the reopened marker until something acts on it.
                    status = REOPENED if status == OPEN else status
                target_status, target_reason = status, reason
    else:
        result = probe(row, report=report, evidence=evidence)
        presence = result["result"]
        if presence != row.get("presence"):
            if presence in {PRESENCE_UNAVAILABLE, PRESENCE_SUPERSEDED, PRESENCE_NOT_OBSERVED}:
                event_type = {
                    PRESENCE_UNAVAILABLE: "source_unavailable",
                    PRESENCE_SUPERSEDED: "superseded",
                    PRESENCE_NOT_OBSERVED: "not_observed",
                }[presence]
                events.append(_event(event_type, actor=actor, from_status=None, to_status=None, basis=result["basis"]))
        row["presence"] = presence
        if presence == PRESENCE_CLEAN and base_status != RESOLVED_VERIFIED:
            count = int(existing.get("clean_observation_count") or 0) + 1
            first_clean = _as_dt(existing.get("first_clean_at")) or now
            row["clean_observation_count"] = count
            row["first_clean_at"] = first_clean
            verification = dict(row.get("verification") or {})
            if not verification.get("started_at"):
                verification = {"started_at": now, "basis": result["basis"]}
                events.append(_event("verification_started", actor=actor, from_status=base_status,
                                     to_status=VERIFYING, basis=result["basis"]))
            verification.update(
                {
                    "basis": result["basis"],
                    "clean_observations": count,
                    "required_clean_observations": VERIFY_MIN_CLEAN_OBSERVATIONS,
                    "required_span_seconds": int(VERIFY_MIN_SPAN.total_seconds()),
                    "last_clean_at": now,
                    "report_fingerprint": report.get("evidence_fingerprint"),
                }
            )
            row["verification"] = verification
            if count >= VERIFY_MIN_CLEAN_OBSERVATIONS and now - first_clean >= VERIFY_MIN_SPAN:
                verification["verified_at"] = now
                if open_action is not None:
                    verification["action_id"] = str(open_action.get("id"))
                    verification["action_route"] = open_action.get("route")
                    verification["action_deployed_release_sha"] = open_action.get("deployed_release_sha")
                    if open_action.get("status") in {"approved", "executing"}:
                        action_update = {"status": "cancelled", "status_reason": "issue_resolved_before_action_completed"} \
                            if not open_action.get("deployed_release_sha") else {"status": "completed", "status_reason": "issue_resolved_verified"}
                row["resolved_at"] = now
                target_status, target_reason = RESOLVED_VERIFIED, result["basis"]
                events.append(_event("resolved_verified", actor=actor, from_status=base_status,
                                     to_status=RESOLVED_VERIFIED, verification=verification))
            else:
                target_status, target_reason = VERIFYING, "awaiting_repeated_clean_observation"
        elif presence in {PRESENCE_NOT_OBSERVED} and base_status == VERIFYING and not open_action:
            # Absent without positive evidence: verification does not advance.
            target_reason = f"verification_paused:{result['basis']}"
        elif open_action is not None and presence != PRESENCE_CLEAN and base_status != RESOLVED_VERIFIED:
            status, reason, update = _status_with_action(open_action, None)
            if open_action.get("route") != ROUTE_RESEARCH:
                target_status, target_reason, action_update = status, reason, update

    if target_status != base_status:
        if not any(event["to_status"] == target_status for event in events):
            events.append(_event("status_changed", actor=actor, from_status=base_status, to_status=target_status,
                                 reason=target_reason))
    if analyzing:
        row["status_before_analysis"] = target_status
    else:
        row["status"] = target_status
    row["status_reason"] = target_reason
    if action_update is not None and open_action is not None:
        if action_update.get("status") == "failed":
            events.append(_event("action_failed", actor=actor, from_status=None, to_status=None,
                                 action_id=str(open_action.get("id")), reason=action_update.get("status_reason")))
        elif action_update.get("status") == "completed":
            events.append(_event("action_completed", actor=actor, from_status=None, to_status=None,
                                 action_id=str(open_action.get("id")), reason=action_update.get("status_reason")))
        elif action_update.get("status") == "cancelled":
            events.append(_event("action_cancelled", actor=actor, from_status=None, to_status=None,
                                 action_id=str(open_action.get("id")), reason=action_update.get("status_reason")))
        elif action_update.get("status") == "executing":
            events.append(_event("action_started", actor=actor, from_status=None, to_status=None,
                                 action_id=str(open_action.get("id")), reason=action_update.get("status_reason")))
    return {"row": row, "events": events, "action_update": action_update, "created": False}


def ledger_window(report: dict[str, Any]) -> bool:
    window = report.get("window") or {}
    return (
        int(window.get("decision_hours") or 0) == LEDGER_DECISION_HOURS
        and int(window.get("outcome_days") or 0) == LEDGER_OUTCOME_DAYS
    )


# ---------------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------------


def displayed_evidence_label(issue: dict[str, Any], *, now: datetime | None = None) -> str:
    now = now or _now()
    last = _as_dt(issue.get("last_observed_at"))
    if (
        issue.get("status") != RESOLVED_VERIFIED
        and issue.get("presence") != PRESENCE_OBSERVED
        and last is not None
        and now - last > STALE_AFTER
    ):
        return LABEL_STALE
    return str(issue.get("evidence_label") or LABEL_OBSERVED)


def filter_bucket(issue: dict[str, Any]) -> str:
    if issue.get("status") == RESOLVED_VERIFIED:
        return "resolved"
    if issue.get("presence") == PRESENCE_SUPERSEDED:
        return "superseded"
    return "active"


def split_analyses(
    analyses: list[dict[str, Any]],
    *,
    evidence_fingerprint: str,
    prompt_version: str,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """(current, previous): only an analysis of the current evidence is current."""
    current = None
    previous = None
    for row in analyses:
        if row.get("status") != "valid":
            continue
        if (
            current is None
            and row.get("evidence_fingerprint") == evidence_fingerprint
            and row.get("prompt_version") == prompt_version
        ):
            current = row
        elif previous is None and row is not current:
            previous = row
    return current, previous




def _iso(value: Any) -> Any:
    return value.isoformat() if hasattr(value, "isoformat") else value


def action_for_issue(issue: dict[str, Any]) -> dict[str, Any]:
    """Re-derive the issue's current action plan from its stored evidence."""
    return plan_action(
        issue_key=str(issue.get("issue_key")),
        finding=issue.get("latest_finding") or {},
        route=str(issue.get("route")),
        label=str(issue.get("evidence_label")),
        evidence_fp=str(issue.get("evidence_fingerprint")),
        linked=issue.get("linked") or {},
    )


def action_view(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "id": str(row.get("id")),
        "route": row.get("route"),
        "status": row.get("status"),
        "status_reason": row.get("status_reason"),
        "action_fingerprint": row.get("action_fingerprint"),
        "plan": row.get("plan") or {},
        "prompt_sha256": row.get("prompt_sha256"),
        "decided_by_email": row.get("decided_by_email"),
        "decided_at": _iso(row.get("decided_at")),
        "evolution_run_id": row.get("evolution_run_id"),
        "candidate_id": row.get("candidate_id"),
        "pr_number": row.get("pr_number"),
        "pr_url": row.get("pr_url"),
        "pr_state": row.get("pr_state"),
        "pr_merged_at": _iso(row.get("pr_merged_at")),
        "merge_commit_sha": row.get("merge_commit_sha"),
        "deployed_release_sha": row.get("deployed_release_sha"),
        "deployed_at": _iso(row.get("deployed_at")),
        "result": row.get("result") or {},
        "merge_allowed": False,
    }


def analysis_view(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "id": str(row.get("id")),
        "status": row.get("status"),
        "evidence_fingerprint": row.get("evidence_fingerprint"),
        "prompt_version": row.get("prompt_version"),
        "analysis": row.get("analysis") or {},
        "validation": row.get("validation") or {},
        "provider": row.get("provider"),
        "model": row.get("model"),
        "estimated_cost_usd": row.get("estimated_cost_usd"),
        "created_at": _iso(row.get("created_at")),
    }


def build_issue_view(
    issue: dict[str, Any],
    *,
    analyses: list[dict[str, Any]],
    open_action: dict[str, Any] | None,
    rejected_fingerprints: set[str],
    prompt_version: str,
    can_decide: bool,
    ai_enabled: bool,
    now: datetime | None = None,
) -> dict[str, Any]:
    """API shape of one issue, with only the buttons that have a backend flow."""
    now = now or _now()
    finding = issue.get("latest_finding") or {}
    action = action_for_issue(issue)
    current, previous = split_analyses(
        analyses, evidence_fingerprint=str(issue.get("evidence_fingerprint")), prompt_version=prompt_version
    )
    status = str(issue.get("status"))
    closed = status == RESOLVED_VERIFIED
    rejected = action["action_fingerprint"] in rejected_fingerprints
    decidable = (
        can_decide
        and action["approvable"]
        and open_action is None
        and not rejected
        and not closed
        and status != ANALYZING
        and issue.get("presence") == PRESENCE_OBSERVED
    )
    buttons = {
        "analyze": ai_enabled and not closed and status != ANALYZING,
        "generate_prompt": True,
        "approve": decidable,
        "reject": decidable,
        "link_pull_request": bool(
            can_decide and open_action is not None and open_action.get("route") == ROUTE_CODE
            and not open_action.get("pr_number")
        ),
        "reopen": bool(can_decide and (closed or issue.get("presence") == PRESENCE_SUPERSEDED)),
    }
    return to_json_compatible(
        {
            "id": str(issue.get("id")),
            "issue_key": issue.get("issue_key"),
            "problem_type": issue.get("problem_type"),
            "problem_kind": issue.get("problem_kind"),
            "category": issue.get("category"),
            "scope": {
                "type": issue.get("scope_type"),
                "agent_id": str(issue["agent_id"]) if issue.get("agent_id") else None,
                "agent_number": issue.get("agent_number"),
                "lineage": issue.get("lineage"),
                "component": issue.get("component"),
                "symbol": issue.get("symbol"),
                "strategy_version_id": issue.get("strategy_version_id"),
                "genome_fingerprint": issue.get("genome_fingerprint"),
            },
            "status": status,
            "status_reason": issue.get("status_reason"),
            "presence": issue.get("presence"),
            "bucket": filter_bucket(issue),
            "severity": issue.get("severity"),
            "evidence_label": displayed_evidence_label(issue, now=now),
            "stored_evidence_label": issue.get("evidence_label"),
            "data_completeness": issue.get("data_completeness") or {},
            "route": issue.get("route"),
            "duplicate_of_key": issue.get("duplicate_of_key"),
            "title": issue.get("title") or {},
            "finding": {
                "id": finding.get("id"),
                "code": finding.get("code"),
                "detail": finding.get("detail") or {},
                "action": finding.get("action") or {},
                "evidence": finding.get("evidence") or {},
                "evidence_tier": finding.get("evidence_tier"),
                "validation_path": finding.get("validation_path"),
            },
            "linked": issue.get("linked") or {},
            "first_observed_at": _iso(issue.get("first_observed_at")),
            "last_observed_at": _iso(issue.get("last_observed_at")),
            "last_evaluated_at": _iso(issue.get("last_evaluated_at")),
            "observation_count": issue.get("observation_count"),
            "verification": issue.get("verification") or {},
            "resolved_at": _iso(issue.get("resolved_at")),
            "reopen_count": issue.get("reopen_count"),
            "evidence_fingerprint": issue.get("evidence_fingerprint"),
            "proposed_action": {
                key: action[key]
                for key in (
                    "route", "requires_approval", "approvable", "blockers", "executes", "steps", "files",
                    "classified_in", "code_repair", "safety", "action_fingerprint",
                    "approval_effect", "starts_ai_repair",
                )
            }
            | {"rejected_by_operator": rejected},
            "open_action": action_view(open_action),
            "analysis": {"current": analysis_view(current), "previous": analysis_view(previous)},
            "buttons": buttons,
        }
    )


def issue_summary(issues: list[dict[str, Any]]) -> dict[str, Any]:
    by_bucket: dict[str, int] = {"active": 0, "resolved": 0, "superseded": 0}
    by_status: dict[str, int] = {}
    for issue in issues:
        by_bucket[issue["bucket"]] = by_bucket.get(issue["bucket"], 0) + 1
        by_status[issue["status"]] = by_status.get(issue["status"], 0) + 1
    return {"buckets": by_bucket, "statuses": by_status, "total": len(issues)}


__all__ = [
    "ACTION_PLAN_VERSION",
    "action_for_issue",
    "build_issue_view",
    "issue_summary",
    "APPROVABLE_ROUTES",
    "AdvisorIssueError",
    "IDENTITY_VERSION",
    "ISSUE_LEDGER_VERSION",
    "STATUSES",
    "displayed_evidence_label",
    "evidence_label",
    "filter_bucket",
    "issue_identity",
    "ledger_window",
    "observe_report",
    "plan_action",
    "probe",
    "reconcile_issue",
    "split_analyses",
]
