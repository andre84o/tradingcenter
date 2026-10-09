"""Autonomous hypothesis hand-off for inactive agents (phase 3).

Runs inside ``tradingcenter-learning.service`` behind
``ADVISOR_AUTO_HYPOTHESIS_ENABLED`` (default off). Once per interval it
builds the deterministic advisor report over a week of decisions, runs the
multi-period inactivity analysis for every PAPER agent, persists the
analysis when its dataset fingerprint is new, and hands at most
``ADVISOR_AUTO_HYPOTHESIS_DAILY_LIMIT`` eligible parameter hypotheses to the
existing validation chain through the very same
``queue_recommendation_validation`` an operator uses from the dashboard.

Every safety check of that path applies unchanged: the hypothesis must be a
queueable parameter-track recommendation (seed parent resolved, replay
faithful for the parameter, registry sweep allowed, evidence above
observation tier, not previously not-supported in the follow-up ledger, not
already queued). No AI call is made. No genome, threshold, Risk Guard,
PAPER, Champion or LIVE state is touched; the isolated research runner
decides later whether to execute the queued run.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from app.services.agent_advisor import build_agent_advisor_report
from app.services.agent_advisor_queue import (
    AdvisorQueueBlocked,
    queue_recommendation_validation,
)
from app.services.agent_inactivity_learning import (
    CLASS_INSUFFICIENT_EVIDENCE,
    HYPOTHESIS_PARAMETER,
)
from app.services.knowledge_bank import to_json_compatible


AUTONOMY_VERSION = "agent-advisor-autonomy-v1"
AUTONOMY_DECISION_HOURS = 168
AUTONOMY_OUTCOME_DAYS = 30


def _authority() -> dict[str, bool]:
    return {
        "execution_authority": False,
        "genome_mutation": False,
        "threshold_mutation": False,
        "promotion_authority": False,
        "paper_live_mutation": False,
        "ai_calls": False,
    }


def _hand_off(status: str, reason: str | None = None, **extra: Any) -> dict[str, Any]:
    return to_json_compatible(
        {"status": status, "reason": reason, **extra, "authority": _authority()}
    )


async def run_advisor_autonomous_learning_once(
    *,
    settings: Any,
    advisor_repository: Any,
    candidate_repository: Any,
    evolution_repository: Any,
    now: datetime,
) -> dict[str, Any]:
    enabled = bool(getattr(settings, "advisor_auto_hypothesis_enabled", False))
    queue_enabled = bool(getattr(settings, "advisor_validation_queue_enabled", False))
    interval_hours = int(getattr(settings, "advisor_auto_hypothesis_interval_hours", 24))
    daily_limit = int(getattr(settings, "advisor_auto_hypothesis_daily_limit", 1))
    window_days = int(getattr(settings, "advisor_inactivity_window_days", 90))
    result: dict[str, Any] = {
        "version": AUTONOMY_VERSION,
        "status": "disabled",
        "analyses_persisted": 0,
        "analyses_reused": 0,
        "hypotheses_queued": 0,
        "hypotheses_existing": 0,
        "hypotheses_blocked": 0,
        "agents_waiting_for_evidence": 0,
        "errors": 0,
        "authority": _authority(),
    }
    if not enabled:
        return result
    if not queue_enabled:
        result["status"] = "blocked_queue_disabled"
        return result

    last_run_at = await advisor_repository.latest_inactivity_analysis_at()
    if last_run_at is not None and now - last_run_at < timedelta(hours=interval_hours):
        result["status"] = "skipped_interval"
        result["next_run_after"] = last_run_at + timedelta(hours=interval_hours)
        return result

    evidence = await advisor_repository.collect_evidence(
        decision_hours=AUTONOMY_DECISION_HOURS,
        outcome_days=AUTONOMY_OUTCOME_DAYS,
        inactivity_window_days=window_days,
    )
    # Read-only reports may degrade gracefully; automatic queueing must not.
    required_sources = ("agents", "inactivity_periods", "validation_runs", "hypothesis_outcomes")
    sections = evidence.get("sections") or {}
    unavailable = [
        name for name in required_sources
        if not (sections.get(name) or {}).get("available", False)
    ]
    if unavailable:
        result["status"] = "blocked_evidence_unavailable"
        result["missing_sources"] = unavailable
        result["errors"] = len(unavailable)
        return result
    report = build_agent_advisor_report(evidence)
    recommendations_by_identity: dict[tuple[str, str], dict[str, Any]] = {}
    for item in report.get("recommendations") or []:
        identity = item.get("hypothesis_identity_fingerprint")
        if identity:
            recommendations_by_identity.setdefault((str(item.get("agent_id")), str(identity)), item)

    # Persisted runs enforce the UTC daily cap even after worker restarts.
    # Operator-queued advisor runs count conservatively towards this budget.
    utc_day_start = now.astimezone(timezone.utc).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    queued_today = await advisor_repository.count_advisor_hypotheses_queued_since(
        since=utc_day_start
    )
    queued_this_run = 0
    result["status"] = "ran"
    for row in report.get("agents") or []:
        analysis = row.get("inactivity")
        if not analysis:
            continue
        hypothesis = analysis.get("hypothesis") or {}
        gaps = list(analysis.get("evidence_gaps") or [])
        hand_off: dict[str, Any]
        if analysis.get("classification") == CLASS_INSUFFICIENT_EVIDENCE or (
            hypothesis.get("kind") != HYPOTHESIS_PARAMETER and gaps
        ):
            # Register what is missing and keep collecting; the next cycle
            # reassesses as soon as the dataset fingerprint changes.
            hand_off = _hand_off(
                "waiting_for_evidence",
                ",".join(str(gap.get("code")) for gap in gaps) or "evidence_floor",
                evidence_gaps=gaps,
                reassessment=analysis.get("reassessment"),
            )
        elif hypothesis.get("kind") != HYPOTHESIS_PARAMETER:
            hand_off = _hand_off("not_applicable", "no_parameter_hypothesis")
        elif hypothesis.get("blockers"):
            hand_off = _hand_off(
                "waiting_for_evidence" if "insufficient_evidence_observation_only" in hypothesis["blockers"] else "blocked",
                ",".join(hypothesis["blockers"]),
                evidence_gaps=gaps or None,
                reassessment=analysis.get("reassessment"),
            )
        elif analysis.get("confidence") not in {"high", "medium"}:
            hand_off = _hand_off("blocked", "low_confidence")
        else:
            identity = str(hypothesis.get("hypothesis_identity_fingerprint") or "")
            recommendation = recommendations_by_identity.get((str(row.get("agent_id")), identity))
            validation = (recommendation or {}).get("validation") or {}
            if recommendation is None:
                hand_off = _hand_off("blocked", "no_matching_recommendation_in_report")
            elif validation.get("status") not in {None, "not_queued"}:
                hand_off = _hand_off(
                    "existing",
                    validation.get("status"),
                    evolution_run_id=validation.get("run_id"),
                    candidate_id=validation.get("candidate_id"),
                    recommendation_id=recommendation.get("id"),
                )
            elif not validation.get("queueable"):
                hand_off = _hand_off(
                    "blocked",
                    ",".join(validation.get("blockers") or []) or "not_queueable",
                    recommendation_id=recommendation.get("id"),
                )
            elif queued_today + queued_this_run >= daily_limit:
                hand_off = _hand_off("deferred", "daily_limit_reached", recommendation_id=recommendation.get("id"))
            else:
                try:
                    queued = await queue_recommendation_validation(
                        recommendation=recommendation,
                        queue_enabled=queue_enabled,
                        candidate_repository=candidate_repository,
                        evolution_repository=evolution_repository,
                    )
                    hand_off = _hand_off(
                        str(queued.get("status") or "queued"),
                        queued.get("validation_status"),
                        evolution_run_id=queued.get("evolution_run_id"),
                        candidate_id=queued.get("candidate_id"),
                        recommendation_id=recommendation.get("id"),
                        runner_requirements=queued.get("runner_requirements"),
                    )
                    if hand_off["status"] == "queued":
                        queued_this_run += 1
                except AdvisorQueueBlocked as exc:
                    hand_off = _hand_off("blocked", str(exc), recommendation_id=recommendation.get("id"))
        if hand_off["status"] == "queued":
            result["hypotheses_queued"] += 1
        elif hand_off["status"] == "existing":
            result["hypotheses_existing"] += 1
        elif hand_off["status"] in {"blocked", "deferred"}:
            result["hypotheses_blocked"] += 1
        elif hand_off["status"] == "waiting_for_evidence":
            result["agents_waiting_for_evidence"] = int(result.get("agents_waiting_for_evidence") or 0) + 1
        try:
            saved, created = await advisor_repository.save_inactivity_analysis(
                analysis=analysis,
                hand_off=hand_off,
                observed_at=now,
            )
            if created:
                result["analyses_persisted"] += 1
            else:
                result["analyses_reused"] += 1
        except Exception as exc:
            result["errors"] += 1
            print(
                "[learning] advisor_inactivity_persist_error="
                f"{type(exc).__name__}: {exc} agent={row.get('agent_id')}",
                flush=True,
            )
    return result


__all__ = [
    "AUTONOMY_DECISION_HOURS",
    "AUTONOMY_OUTCOME_DAYS",
    "AUTONOMY_VERSION",
    "run_advisor_autonomous_learning_once",
]
