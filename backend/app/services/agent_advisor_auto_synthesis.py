"""Automatic daily Strategy Advisor AI synthesis (learning worker track).

Once per ``ADVISOR_AI_AUTO_SYNTHESIS_INTERVAL_HOURS`` the learning worker
builds the deterministic advisor report, computes its semantic fingerprint
and, only when no synthesis exists for that fingerprint, makes one call to
the ``advisor`` AI role through the same ``synthesize_advisor_report`` path
the dashboard button uses. The result lands in the same cache table, so the
dashboard shows it on the next report load.

Bounds, all persisted or process-local:

- at most one provider call per interval, measured from the newest stored
  synthesis so the cap survives restarts;
- no call when the report diagnosis is unchanged (fingerprint hit);
- no call while the report is INCOMPLETE (a failing evidence source);
- the provider's own budget guard still applies.

Descriptive only: the synthesis has no authority over strategies, Risk
Guard, PAPER or LIVE.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from app.ai.budget import AIBudgetBlockedError
from app.ai.providers import ProviderCallError
from app.services.agent_advisor import build_agent_advisor_report
from app.services.agent_advisor_ai import (
    AdvisorSynthesisError,
    semantic_fingerprint,
    synthesize_advisor_report,
)
from app.services.agent_advisor_repository import AgentAdvisorRepositoryError

AUTO_SYNTHESIS_VERSION = "advisor-auto-synthesis-v1"
REPORT_DECISION_HOURS = 24
REPORT_OUTCOME_DAYS = 30

# Process-local: when this worker last built the report for this track.
# Restarts cost one extra report build, never an extra provider call.
_LAST_CHECK_AT: dict[str, datetime] = {}


def reset_auto_synthesis_state() -> None:
    _LAST_CHECK_AT.clear()


async def run_advisor_auto_synthesis_once(
    *,
    settings: Any,
    advisor_repository: Any,
    providers_factory: Callable[[], Any],
    now: datetime | None = None,
) -> dict[str, Any]:
    current = now or datetime.now(timezone.utc)
    interval = timedelta(
        hours=int(getattr(settings, "advisor_ai_auto_synthesis_interval_hours", 24))
    )
    result: dict[str, Any] = {
        "version": AUTO_SYNTHESIS_VERSION,
        "status": "disabled",
        "calls": 0,
        "errors": 0,
        "estimated_cost_usd": None,
        "semantic_fingerprint": None,
        "error": None,
    }

    if not getattr(settings, "advisor_ai_auto_synthesis_enabled", False):
        return result
    if not getattr(settings, "advisor_ai_enabled", False):
        result["status"] = "blocked_ai_disabled"
        return result

    last_check = _LAST_CHECK_AT.get("advisor")
    if last_check is not None and current - last_check < interval:
        result["status"] = "skipped_interval"
        result["next_check_after"] = last_check + interval
        return result
    _LAST_CHECK_AT["advisor"] = current

    try:
        evidence = await advisor_repository.collect_evidence(
            decision_hours=REPORT_DECISION_HOURS,
            outcome_days=REPORT_OUTCOME_DAYS,
        )
        report = build_agent_advisor_report(evidence)
    except AgentAdvisorRepositoryError as exc:
        result["status"] = "failed"
        result["errors"] = 1
        result["error"] = f"report_unavailable: {exc}"
        return result

    fingerprint = semantic_fingerprint(report)
    result["semantic_fingerprint"] = fingerprint
    result["report_status"] = report.get("status")

    if str(report.get("status") or "").upper() == "INCOMPLETE":
        result["status"] = "skipped_incomplete_report"
        return result

    try:
        cached = await advisor_repository.get_ai_synthesis(
            semantic_fingerprint=fingerprint
        )
    except AgentAdvisorRepositoryError as exc:
        result["status"] = "failed"
        result["errors"] = 1
        result["error"] = f"cache_unavailable: {exc}"
        return result
    if cached is not None:
        result["status"] = "unchanged"
        result["synthesis_created_at"] = cached.get("created_at")
        return result

    try:
        latest_at = await advisor_repository.latest_ai_synthesis_at()
    except AgentAdvisorRepositoryError as exc:
        result["status"] = "failed"
        result["errors"] = 1
        result["error"] = f"cap_check_unavailable: {exc}"
        return result
    if latest_at is not None and current - latest_at < interval:
        result["status"] = "skipped_spend_cap"
        result["next_call_after"] = latest_at + interval
        return result

    # ``calls`` counts provider calls attempted: a call that returns an
    # unusable answer (token limit, invalid JSON) is still billed.
    result["calls"] = 1
    try:
        synthesis = await synthesize_advisor_report(
            report=report,
            providers=providers_factory(),
            repository=advisor_repository,
        )
    except AIBudgetBlockedError as exc:
        # The budget guard refuses before any provider request is made.
        result["calls"] = 0
        result["status"] = "blocked_budget"
        result["errors"] = 1
        result["error"] = str(exc)[:300]
        return result
    except (ProviderCallError, AdvisorSynthesisError, AgentAdvisorRepositoryError) as exc:
        result["status"] = "failed"
        result["errors"] = 1
        result["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
        return result

    result["status"] = "synthesized"
    if synthesis.get("cached"):
        result["calls"] = 0
    result["estimated_cost_usd"] = synthesis.get("estimated_cost_usd")
    result["provider"] = synthesis.get("provider")
    result["model"] = synthesis.get("model")
    return result
