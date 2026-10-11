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
    queue_inconclusive_advisor_retry,
)
from app.services.agent_inactivity_learning import (
    CLASS_INSUFFICIENT_EVIDENCE,
    CLASS_STRUCTURAL,
    CLASS_TECHNICAL_FAULT,
    CLASS_TRADING,
    HYPOTHESIS_PARAMETER,
)
from app.services.knowledge_bank import to_json_compatible
from app.services.market_structure import MARKET_STRUCTURE_VERSION
from app.services.agent_advisor_retry import (
    MIN_NEW_DAYS,
    MAX_RETRIES,
    next_retry_window,
    complete_interval_coverage,
    required_retry_intervals,
    retry_has_new_holdout_window,
)


AUTONOMY_VERSION = "agent-advisor-autonomy-v2"
AUTONOMY_DECISION_HOURS = 168
AUTONOMY_OUTCOME_DAYS = 30
# A blocked cycle (evidence source down, run failed) is retried sooner than
# a completed one, but never on every 5-minute learning poll: each attempt
# reads 90 days of decisions.
BLOCKED_RETRY_AFTER = timedelta(hours=1)
# Never pile hypotheses up behind an idle or disabled research runner: at
# most this many advisor runs may wait unclaimed before new hand-offs defer.
MAX_ADVISOR_RUNS_AWAITING_RUNNER = 1
SETTINGS_RECORDED = (
    "learning_enabled",
    "advisor_validation_queue_enabled",
    "advisor_auto_hypothesis_enabled",
    "advisor_followup_enabled",
    "advisor_auto_hypothesis_daily_limit",
    "advisor_auto_hypothesis_interval_hours",
    "advisor_inactivity_window_days",
    "research_isolated_runner_enabled",
    "research_auto_parameter_evolution_enabled",
    "research_auto_challenger_enabled",
    "learning_auto_paper_analysis_enabled",
    "learning_auto_strategy_evolution_enabled",
)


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


async def _retry_after_inconclusive(
    *,
    recommendation: dict[str, Any], prior: dict[str, Any],
    settings: Any, advisor_repository: Any,
    candidate_repository: Any, evolution_repository: Any,
    daily_budget_available: bool,
    budget_reason: str = "daily_limit_reached",
) -> dict[str, Any]:
    """Resubmit only after an independently evidenced new historical window.

    A growing PAPER fingerprint by itself is never grounds to rerun the
    identical historical experiment. The previous run is immutable.
    """
    validation = recommendation.get("validation") or {}
    base = str(validation.get("hypothesis_identity_fingerprint") or "")
    context = await advisor_repository.latest_advisor_retry_context(base_identity=base)
    if not context or str(context.get("run_id") or "") != str(validation.get("run_id") or ""):
        return _hand_off("blocked", "retry_run_provenance_mismatch")
    if (
        context.get("run_status") != "completed"
        or context.get("candidate_status") != "rejected"
        or context.get("classification") != "INCONCLUSIVE"
    ):
        return _hand_off("existing", "retry_not_supported_for_latest_run")
    if context.get("decision") != "INSUFFICIENT_EVIDENCE":
        return _hand_off("blocked", "inconclusive_requires_research_integrity_review")
    attempt = int(context.get("attempt") or 0) + 1
    if attempt > MAX_RETRIES:
        return _hand_off("blocked", "inconclusive_retry_limit_reached")
    plan = context.get("prior_plan")
    if not isinstance(plan, dict) or not isinstance(plan.get("periods"), dict):
        return _hand_off("blocked", "inconclusive_retry_prior_plan_missing")
    try:
        previous_end = datetime.fromisoformat(
            str(plan["periods"]["holdout"]["evaluation_end"])
        )
        if previous_end.tzinfo is None:
            previous_end = previous_end.replace(tzinfo=timezone.utc)
        previous_end = previous_end.astimezone(timezone.utc)
    except (ValueError, TypeError, KeyError):
        return _hand_off("blocked", "inconclusive_retry_prior_end_invalid")
    symbols = list(dict.fromkeys(settings.market_data_symbol_list))
    if not symbols:
        return _hand_off("blocked", "inconclusive_retry_symbols_missing")
    if str(settings.market_data_provider).strip().lower() != "kraken":
        return _hand_off("blocked", "inconclusive_retry_unsupported_market_provider")
    try:
        source_intervals, structure_intervals = required_retry_intervals(
            lineage=str(recommendation.get("lineage") or ""),
        )
    except (ValueError, KeyError, TypeError) as exc:
        return _hand_off("blocked", f"inconclusive_retry_invalid_replay_requirements:{exc}")
    # A frozen 90-day boundary, not a rolling latest-candle date, makes
    # overlapping workers enqueue the same attempt identity.
    target_end = previous_end + timedelta(days=MIN_NEW_DAYS)
    four_hour = await advisor_repository.advisor_retry_candle_coverage(
        symbols=symbols, previous_end=previous_end, through=target_end,
    )
    proposed = next_retry_window(
        prior_plan=plan, coverage=four_hour, symbols=symbols,
    )
    if proposed is None:
        return _hand_off(
            "waiting_for_evidence", "inconclusive_retry_requires_90d_new_4h_history",
            retry_attempt=attempt, previous_end=previous_end.date().isoformat(),
        )
    prior_day, new_day = proposed
    if not retry_has_new_holdout_window(
        prior_plan=plan, new_end=new_day, settings=settings,
    ):
        return _hand_off("waiting_for_evidence", "inconclusive_retry_no_new_holdout_window", retry_attempt=attempt)
    # A complete 4h archive does not prove that faithful 1m-based replay
    # can evaluate this new window. Check each real source interval.
    for interval in source_intervals:
        if interval == 240:
            coverage = four_hour
        else:
            coverage = await advisor_repository.advisor_retry_candle_coverage(
                symbols=symbols, previous_end=previous_end,
                through=target_end, interval_minutes=interval,
            )
        if not complete_interval_coverage(
            coverage=coverage, symbols=symbols, previous_end=prior_day,
            new_end=new_day, interval_minutes=interval,
        ):
            return _hand_off(
                "waiting_for_evidence", "inconclusive_retry_missing_replay_candles",
                missing_interval_minutes=interval, retry_attempt=attempt,
            )
    # The existing research execution protocol requires point-in-time
    # structure cache rows at its exact version and warmup depth.
    for interval in structure_intervals:
        coverage = await advisor_repository.advisor_retry_structure_coverage(
            symbols=symbols, previous_end=previous_end, through=target_end,
            interval_minutes=interval,
            history_candles=int(settings.quant_history_candles),
            market_structure_version=MARKET_STRUCTURE_VERSION,
        )
        if not complete_interval_coverage(
            coverage=coverage, symbols=symbols, previous_end=prior_day,
            new_end=new_day, interval_minutes=interval,
        ):
            return _hand_off(
                "waiting_for_evidence", "inconclusive_retry_missing_structure_cache",
                missing_interval_minutes=interval, retry_attempt=attempt,
            )
    if validation.get("blockers"):
        return _hand_off("blocked", "inconclusive_retry_recommendation_blocked")
    if not daily_budget_available:
        return _hand_off("deferred", budget_reason)
    try:
        queued = await queue_inconclusive_advisor_retry(
            recommendation=recommendation,
            queue_enabled=bool(getattr(settings, "advisor_validation_queue_enabled", False)),
            previous_run_id=str(context["run_id"]),
            previous_end=prior_day, new_end=new_day, attempt=attempt,
            candidate_repository=candidate_repository,
            evolution_repository=evolution_repository,
        )
    except (AdvisorQueueBlocked, ValueError) as exc:
        return _hand_off("blocked", f"inconclusive_retry_refused:{exc}")
    return _hand_off(
        queued.get("status") or "queued", "inconclusive_new_historical_evidence",
        evolution_run_id=queued.get("evolution_run_id"),
        candidate_id=queued.get("candidate_id"),
        hypothesis_identity_fingerprint=queued.get("hypothesis_identity_fingerprint"),
        retry_attempt=attempt, historical_end_date=new_day.isoformat(),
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
        "agents_auto_recovering": 0,
        "errors": 0,
        "authority": _authority(),
    }
    if not enabled:
        return result

    # Interval/backoff guard on the persisted heartbeat of the last cycle,
    # whatever its outcome; falls back to the last persisted analysis on a
    # database without the run log.
    last_run: dict[str, Any] | None = None
    try:
        last_run = await advisor_repository.latest_autonomy_run()
    except Exception:
        last_run = None
    if last_run is not None and last_run.get("observed_at") is not None:
        wait = (
            timedelta(hours=interval_hours)
            if last_run.get("status") == "ran"
            else min(BLOCKED_RETRY_AFTER, timedelta(hours=interval_hours))
        )
        if now - last_run["observed_at"] < wait:
            result["status"] = "skipped_interval"
            result["last_status"] = last_run.get("status")
            result["next_run_after"] = last_run["observed_at"] + wait
            return result
    elif last_run is None:
        last_run_at = await advisor_repository.latest_inactivity_analysis_at()
        if last_run_at is not None and now - last_run_at < timedelta(hours=interval_hours):
            result["status"] = "skipped_interval"
            result["next_run_after"] = last_run_at + timedelta(hours=interval_hours)
            return result

    try:
        cycle = await _run_cycle(
            settings=settings,
            advisor_repository=advisor_repository,
            candidate_repository=candidate_repository,
            evolution_repository=evolution_repository,
            now=now,
            result=result,
            queue_enabled=queue_enabled,
            daily_limit=daily_limit,
            window_days=window_days,
        )
    except Exception as exc:
        result["status"] = "failed"
        result["errors"] = int(result.get("errors") or 0) + 1
        result["error"] = f"{type(exc).__name__}: {str(exc)[:500]}"
        cycle = {"agents": []}
    await _record_run(advisor_repository, result=result, agents=cycle.get("agents") or [], settings=settings, now=now)
    return result


async def _record_run(
    advisor_repository: Any,
    *,
    result: dict[str, Any],
    agents: list[dict[str, Any]],
    settings: Any,
    now: datetime,
) -> None:
    """Persist the cycle heartbeat and log it, so no status is silent."""

    counts = {
        key: result.get(key)
        for key in (
            "analyses_persisted", "analyses_reused", "hypotheses_queued",
            "hypotheses_existing", "hypotheses_blocked",
            "agents_waiting_for_evidence", "agents_auto_recovering",
            "agents_not_analysed", "advisor_runs_awaiting_runner", "errors",
        )
    }
    run = {
        "version": AUTONOMY_VERSION,
        "status": result["status"],
        "counts": counts,
        "missing_sources": result.get("missing_sources") or [],
        "agents": agents,
        "settings": {key: getattr(settings, key, None) for key in SETTINGS_RECORDED},
        "error": result.get("error"),
        "observed_at": now,
    }
    try:
        await advisor_repository.save_autonomy_run(run=run)
    except Exception as exc:
        result["errors"] = int(result.get("errors") or 0) + 1
        result["run_log_error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
    print(
        "[learning] advisor_autonomy "
        f"status={result['status']} "
        f"queued={result.get('hypotheses_queued')} "
        f"existing={result.get('hypotheses_existing')} "
        f"blocked={result.get('hypotheses_blocked')} "
        f"waiting_for_evidence={result.get('agents_waiting_for_evidence')} "
        f"auto_recovering={result.get('agents_auto_recovering')} "
        f"not_analysed={result.get('agents_not_analysed')} "
        f"awaiting_runner={result.get('advisor_runs_awaiting_runner')} "
        f"missing_sources={','.join(result.get('missing_sources') or []) or '-'} "
        f"error={result.get('error') or result.get('run_log_error') or '-'} "
        "execution_authority=false live_authority=false",
        flush=True,
    )


def _not_analysed_reason(row: dict[str, Any]) -> str:
    if row.get("root_cause") is None:
        if row.get("reachability_classification") is None:
            return "root_cause_unavailable_no_reachability_audit"
        return "root_cause_unavailable"
    return "inactivity_analysis_unavailable"


async def _run_cycle(
    *,
    settings: Any,
    advisor_repository: Any,
    candidate_repository: Any,
    evolution_repository: Any,
    now: datetime,
    result: dict[str, Any],
    queue_enabled: bool,
    daily_limit: int,
    window_days: int,
) -> dict[str, Any]:
    agents_log: list[dict[str, Any]] = []
    if not queue_enabled:
        result["status"] = "blocked_queue_disabled"
        return {"agents": agents_log}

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
        return {"agents": agents_log}
    # This optional research source must fail closed for v2 queueing, but
    # must not block other independently evidenced advisor hypotheses.
    if not (sections.get("cold_normalization_candidates") or {}).get("available", False):
        result.setdefault("missing_sources", []).append("cold_normalization_candidates")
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
    awaiting_runner = await advisor_repository.count_advisor_runs_awaiting_runner()
    result["advisor_runs_awaiting_runner"] = awaiting_runner
    result["agents_not_analysed"] = 0
    queued_this_run = 0
    result["status"] = "ran"

    def budget() -> tuple[bool, str]:
        if queued_today + queued_this_run >= daily_limit:
            return False, "daily_limit_reached"
        if awaiting_runner + queued_this_run >= MAX_ADVISOR_RUNS_AWAITING_RUNNER:
            # The previous hand-off has not been claimed by the research
            # runner yet (runner disabled, busy or down). Queueing more would
            # only pile up work nobody executes.
            return False, "research_runner_backlog"
        return True, ""

    def economic_priority(row: dict[str, Any]) -> float:
        rationale = ((row.get("inactivity") or {}).get("hypothesis") or {}).get("economic_rationale") or {}
        try:
            return float(rationale.get("priority_score") or 0)
        except (TypeError, ValueError):
            return 0.0

    # The daily slot goes to the hypothesis with the largest expected net
    # value, not to the lowest agent number. Ties keep report order.
    ranked_rows = sorted(report.get("agents") or [], key=lambda row: -economic_priority(row))
    for row in ranked_rows:
        analysis = row.get("inactivity")
        agent_entry = {
            "agent_id": row.get("agent_id"),
            "agent_number": row.get("agent_number"),
            "lineage": row.get("lineage"),
            "root_cause": (row.get("root_cause") or {}).get("classification"),
            "self_diagnosis": row.get("self_diagnosis"),
        }
        if not analysis:
            result["agents_not_analysed"] += 1
            agents_log.append({**agent_entry, "analysed": False, "reason": _not_analysed_reason(row)})
            continue
        hypothesis = analysis.get("hypothesis") or {}
        gaps = list(analysis.get("evidence_gaps") or [])
        hand_off: dict[str, Any]
        # Independent cold-signal evidence can replace the *near-miss*
        # discovery floor, never the runner's historical validation gates.
        # This is restricted to the versioned v2 normalization hypothesis
        # and requires a profitable, non-overlapping prospective sample.
        cold = row.get("cold_normalization") or {}
        cold_recommendation = next(
            (
                rec for rec in row.get("recommendations") or []
                if rec.get("code") == "test_active_contributors_v2_cold_signal"
            ),
            None,
        )
        current_recovery_guard = (
            (row.get("self_diagnosis") or {}).get("risk_guard") or {}
        )
        if (
            str(row.get("lifecycle_state") or "").upper() == "PROBATION"
            and bool(current_recovery_guard.get("unresolved_probation_min_notional"))
        ):
            # A formerly trading agent can be unable to open new PAPER
            # positions after PROBATION sizing shrinks an entry below the
            # Risk Guard minimum. Surface the blocker instead of silently
            # routing the agent to outcome-based learning with no new fills.
            # The existing realtime/colony protective exits already
            # release occupied capacity without bypassing any risk rule.
            # Distinguish that safe automatic path from a true flat-account
            # deadlock, and never create a stale trade or mutate risk policy.
            recovery = current_recovery_guard.get("recovery_plan") or {}
            if recovery.get("status") == "auto_recovering":
                hand_off = _hand_off(
                    "auto_recovering",
                    str(recovery.get("reason") or "probation_recovery_pending"),
                    recovery_action=recovery.get("action"),
                    recovery_path=recovery.get("automatic_path"),
                    requires_operator_review=False,
                )
            else:
                # Old evidence fixtures and temporarily missing audit sources
                # may still prove a recent Risk Guard rejection. Do not
                # replace that known blocker with the planner's
                # "no_current_probation_rejection" default, nor erase the
                # established operator-review requirement.
                plan_applies = recovery.get("status") in {"blocked", "incomplete"}
                hand_off = _hand_off(
                    "blocked",
                    (
                        str(recovery.get("reason"))
                        if plan_applies and recovery.get("reason")
                        else "risk_policy_below_min_notional_in_probation"
                    ),
                    recovery_action=recovery.get("action") if plan_applies else None,
                    rejected_entries=int(row["recovery_min_notional_rejections"]),
                    requires_operator_review=(
                        bool(recovery.get("requires_operator_review", True))
                        if plan_applies else True
                    ),
                )
        elif (
            cold.get("status") == "profitable_candidate"
            and cold_recommendation is not None
            and analysis.get("classification") not in {
                CLASS_TRADING, CLASS_TECHNICAL_FAULT,
            }
            and str(row.get("lifecycle_state") or "").upper() == "ACTIVE"
        ):
            validation = cold_recommendation.get("validation") or {}
            if validation.get("status") not in {None, "not_queued"}:
                hand_off = _hand_off(
                    "existing", validation.get("status"),
                    evolution_run_id=validation.get("run_id"),
                    candidate_id=validation.get("candidate_id"),
                )
            elif not validation.get("queueable"):
                hand_off = _hand_off(
                    "blocked",
                    ",".join(validation.get("blockers") or [])
                    or "cold_normalization_not_queueable",
                )
            elif not budget()[0]:
                hand_off = _hand_off("deferred", budget()[1])
            else:
                try:
                    queued = await queue_recommendation_validation(
                        recommendation=cold_recommendation,
                        queue_enabled=queue_enabled,
                        candidate_repository=candidate_repository,
                        evolution_repository=evolution_repository,
                    )
                    hand_off = _hand_off(
                        str(queued.get("status") or "queued"),
                        "cold_normalization_v2_net_evidence",
                        evolution_run_id=queued.get("evolution_run_id"),
                        candidate_id=queued.get("candidate_id"),
                        runner_requirements=queued.get("runner_requirements"),
                    )
                    if hand_off["status"] == "queued":
                        queued_this_run += 1
                except AdvisorQueueBlocked as exc:
                    hand_off = _hand_off("blocked", str(exc))
        elif analysis.get("classification") == CLASS_TRADING:
            # Trading agents are improved through the Learning Analyzer track
            # (LEARNING_AUTO_STRATEGY_EVOLUTION_ENABLED) on closed outcomes,
            # with its own evidence floors; the advisor does not duplicate it.
            hand_off = _hand_off(
                "not_applicable", "trading_agent_uses_learning_analyzer_track",
                analyzer_track_enabled=bool(
                    getattr(settings, "learning_auto_paper_analysis_enabled", False)
                    and getattr(settings, "learning_auto_strategy_evolution_enabled", False)
                ),
            )
        elif analysis.get("classification") in {CLASS_TECHNICAL_FAULT, CLASS_STRUCTURAL}:
            # A broken flow or an unreachable signal is not "waiting": more
            # decisions cannot fix it, so name the blocker instead of hiding
            # it behind evidence gaps.
            hand_off = _hand_off(
                "blocked",
                ",".join(hypothesis.get("blockers") or []) or str(analysis.get("classification")),
                classification=analysis.get("classification"),
            )
        elif analysis.get("classification") == CLASS_INSUFFICIENT_EVIDENCE or (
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
        elif any(
            str(blocker).startswith("no_economic_case:missed_trades_unprofitable")
            for blocker in hypothesis.get("blockers") or []
        ):
            # The trades a lower threshold would add lose money after costs:
            # not trading is the economically correct decision.
            hand_off = _hand_off(
                "not_applicable", "abstaining_is_economically_correct",
                economic_rationale=hypothesis.get("economic_rationale"),
            )
        elif hypothesis.get("blockers"):
            waiting = any(
                blocker == "insufficient_evidence_observation_only"
                or str(blocker).startswith("no_economic_case:missed_trades_not_shown_profitable")
                or str(blocker).startswith("no_economic_case:observation_only")
                for blocker in hypothesis["blockers"]
            )
            hand_off = _hand_off(
                "waiting_for_evidence" if waiting else "blocked",
                ",".join(hypothesis["blockers"]),
                evidence_gaps=gaps or None,
                reassessment=analysis.get("reassessment"),
                economic_rationale=hypothesis.get("economic_rationale"),
            )
        elif analysis.get("confidence") not in {"high", "medium"}:
            hand_off = _hand_off("blocked", "low_confidence")
        else:
            identity = str(hypothesis.get("hypothesis_identity_fingerprint") or "")
            recommendation = recommendations_by_identity.get((str(row.get("agent_id")), identity))
            validation = (recommendation or {}).get("validation") or {}
            if recommendation is None:
                hand_off = _hand_off("blocked", "no_matching_recommendation_in_report")
            elif (
                validation.get("status") == "rejected"
                and validation.get("candidate_status") == "rejected"
                and (validation.get("follow_up") or {}).get("outcome") == "inconclusive"
                and (validation.get("follow_up") or {}).get("stage") == "rejected"
            ):
                available, budget_reason = budget()
                hand_off = await _retry_after_inconclusive(
                    recommendation=recommendation, prior=validation.get("follow_up") or {},
                    settings=settings, advisor_repository=advisor_repository,
                    candidate_repository=candidate_repository,
                    evolution_repository=evolution_repository,
                    daily_budget_available=available,
                    budget_reason=budget_reason or "daily_limit_reached",
                )
                if hand_off["status"] == "queued":
                    queued_this_run += 1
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
            elif not budget()[0]:
                hand_off = _hand_off("deferred", budget()[1], recommendation_id=recommendation.get("id"))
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
        elif hand_off["status"] == "auto_recovering":
            result["agents_auto_recovering"] = int(result.get("agents_auto_recovering") or 0) + 1
        agents_log.append({
            **agent_entry,
            "analysed": True,
            "economic_problem": ((row.get("economics") or {}).get("problem")),
            "economic_priority": economic_priority(row),
            "classification": analysis.get("classification"),
            "confidence": analysis.get("confidence"),
            "dataset_fingerprint": analysis.get("dataset_fingerprint"),
            "hand_off_status": hand_off.get("status"),
            "reason": hand_off.get("reason"),
            "cold_research_status": (row.get("cold_normalization") or {}).get("status"),
            "cold_research_non_overlapping_samples": (
                (row.get("cold_normalization") or {}).get("non_overlapping_samples")
            ),
            "cold_research_qualified_weeks": (
                (row.get("cold_normalization") or {}).get("weeks")
            ),
            "cold_research_regimes": (
                (row.get("cold_normalization") or {}).get("known_regimes")
            ),
        })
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
    if result["errors"]:
        # A partially persisted cycle is not healthy. Keep the agent-level
        # audit in the heartbeat and use the one-hour failed-cycle backoff,
        # rather than silently delaying the retry for a full daily interval.
        result["status"] = "failed"
        result["error"] = f"{result['errors']} agent_analysis_persistence_errors"
    return {"agents": agents_log}


__all__ = [
    "BLOCKED_RETRY_AFTER",
    "MAX_ADVISOR_RUNS_AWAITING_RUNNER",
    "AUTONOMY_DECISION_HOURS",
    "AUTONOMY_OUTCOME_DAYS",
    "AUTONOMY_VERSION",
    "run_advisor_autonomous_learning_once",
]
