"""Automatic follow-up ledger for advisor hypotheses (phase 3).

Every hypothesis the Strategy Advisor handed to the validation chain is
tracked in ``agent_advisor_hypothesis_outcomes`` from queue to PAPER
monitoring. The ledger is derived, never authored: each row is a pure
function of the persisted chain (evolution run, candidate, autonomous
challenger bridge decision, challenger events, PAPER Shadow events,
Promotion Gate decision, Champion history, Champion Health). The
advisor consults it so a hypothesis that was already not supported is not
proposed again, and the dashboard shows where each hypothesis is and what
blocks it. Nothing here changes a run, a candidate, a challenger, a genome,
Risk Guard, PAPER or LIVE.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from app.services.knowledge_bank import to_json_compatible


FOLLOWUP_VERSION = "agent-advisor-followup-v1"

STAGE_QUEUED = "queued"
STAGE_RUNNING = "running"
STAGE_VALIDATED = "validated"
STAGE_REJECTED = "rejected"
STAGE_BLOCKED = "blocked"
STAGE_FAILED = "failed"
STAGE_BRIDGE_WAITING = "bridge_waiting"
STAGE_BRIDGE_BLOCKED = "bridge_blocked"
STAGE_CHALLENGER = "challenger"
STAGE_SHADOW = "shadow"
STAGE_SHADOW_COMPLETED = "shadow_completed"
STAGE_PROMOTION_DEFERRED = "promotion_deferred"
STAGE_PROMOTION_INVALIDATED = "promotion_invalidated"
STAGE_PROMOTION_REJECTED = "promotion_rejected"
STAGE_PROMOTED = "promoted"
STAGE_ROLLED_BACK = "rolled_back"
STAGE_ARCHIVED = "archived"

OUTCOME_PENDING = "pending"
OUTCOME_SUPPORTED = "supported"
OUTCOME_NOT_SUPPORTED = "not_supported"
OUTCOME_INCONCLUSIVE = "inconclusive"
OUTCOME_BLOCKED = "blocked"

TERMINAL_OUTCOMES = frozenset({OUTCOME_SUPPORTED, OUTCOME_NOT_SUPPORTED})
ECONOMIC_REJECTION_CODES = frozenset({
    "shadow_underperformance",
    "negative_economic_evidence",
    "benchmark_underperformance",
    "excessive_drawdown",
    "poor_window_consistency",
    "historical_validation_failed",
    "non_positive_challenger_quality",
    "challenger_positive_rate_below_floor",
    "mean_action_quality_not_superior",
    "positive_action_rate_not_superior",
})
# A bridge WAITING decision older than this is reported as stale so an
# operator sees that the chain stopped without a terminal verdict.
BRIDGE_WAITING_STALE_AFTER = timedelta(days=14)
QUEUE_STALE_AFTER = timedelta(days=7)


def _text(sv: str, en: str) -> dict[str, str]:
    return {"sv": sv, "en": en}


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _age(timestamp: Any, now: datetime) -> timedelta | None:
    if not isinstance(timestamp, datetime):
        return None
    try:
        return now - timestamp
    except TypeError:
        return None


def _lesson(code: str, sv: str, en: str, **facts: Any) -> dict[str, Any]:
    return {"code": code, "text": _text(sv, en), "facts": to_json_compatible(facts)}


def derive_hypothesis_outcome(
    row: dict[str, Any],
    *,
    now: datetime,
) -> dict[str, Any]:
    """Map one persisted chain row to ``(stage, outcome, reason_code, lesson)``.

    ``row`` carries: ``run_status``, ``stage`` (run stage), ``error_metadata``,
    ``bridge`` (``artifacts.autonomous_bridge``), ``bridge_decided_at``,
    ``candidate_status``, ``validation_summary``, ``challenger_id``,
    ``challenger_event``, ``challenger_reason_code``, ``shadow_event``,
    ``promotion_decision``, ``promotion_reason_code``,
    ``champion_action``, ``champion_reason_code``, ``run_created_at``,
    ``run_updated_at``, ``champion_health``. Later chain stages win.
    """

    parameter = row.get("parameter")
    direction = row.get("direction")
    run_status = str(row.get("run_status") or "")
    run_stage = str(row.get("stage") or "")
    error = _dict(row.get("error_metadata"))
    bridge = _dict(row.get("bridge"))
    summary = _dict(row.get("validation_summary"))
    candidate_status = str(row.get("candidate_status") or "")
    challenger_event = str(row.get("challenger_event") or "")
    shadow_event = str(row.get("shadow_event") or "")
    promotion = str(row.get("promotion_decision") or "").upper()
    champion_action = str(row.get("champion_action") or "")
    health = _dict(row.get("champion_health"))

    stage: str
    outcome: str
    reason: str | None = None
    lesson: dict[str, Any] | None = None
    monitoring: dict[str, Any] | None = None

    if champion_action == "rollback":
        stage, outcome = STAGE_ROLLED_BACK, OUTCOME_NOT_SUPPORTED
        reason = str(row.get("champion_reason_code") or "paper_rollback")
        lesson = _lesson(
            "promoted_then_rolled_back",
            f"{parameter} {direction} klarade historisk validering och Promotion Gate men rullades tillbaka i PAPER ({reason}). Historisk evidens räckte inte; samma hypotes ska inte köas igen utan nya PAPER-data.",
            f"{parameter} {direction} passed historical validation and the Promotion Gate but was rolled back in PAPER ({reason}). Historical evidence was insufficient; do not requeue the same hypothesis without new PAPER data.",
            parameter=parameter, direction=direction, reason=reason,
        )
    elif champion_action == "promoted" or promotion == "PROMOTED" or challenger_event == "promoted":
        stage, outcome = STAGE_PROMOTED, OUTCOME_SUPPORTED
        reason = str(row.get("promotion_reason_code") or "promoted")
        monitoring = {
            "champion_health_status": health.get("status") or health.get("health_status"),
            "champion_health_checked_at": now,
            "monitor": "champion_health + automatic rollback policy",
        }
        lesson = _lesson(
            "promoted_monitoring_paper",
            f"{parameter} {direction} är Champion i PAPER. Champion Health och den automatiska rollback-policyn avgör om förbättringen håller.",
            f"{parameter} {direction} is Champion in PAPER. Champion Health and the automatic rollback policy decide whether the improvement holds.",
            parameter=parameter, direction=direction,
        )
    elif promotion == "REJECTED":
        reason = str(row.get("promotion_reason_code") or "promotion_rejected")
        stage = STAGE_PROMOTION_REJECTED
        # Promotion Gate may reject for policy/operational reasons; only
        # known economic verdicts count as negative strategy evidence.
        if reason in ECONOMIC_REJECTION_CODES:
            outcome = OUTCOME_NOT_SUPPORTED
            lesson = _lesson(
                "promotion_gate_economic_rejection",
                f"{parameter} {direction} klarade inte Promotion Gates ekonomiska krav ({reason}). Ny evidens krävs innan samma hypotes omprövas.",
                f"{parameter} {direction} did not pass Promotion Gate's economic criteria ({reason}). New evidence is required before reconsidering this hypothesis.",
                parameter=parameter, direction=direction, reason=reason,
            )
        else:
            outcome = OUTCOME_BLOCKED
            lesson = _lesson(
                "promotion_gate_policy_blocked",
                f"{parameter} {direction} stoppades av Promotion Gate ({reason}). Detta är inte bevis för negativ avkastning.",
                f"{parameter} {direction} was blocked by Promotion Gate ({reason}). This is not evidence of negative returns.",
                parameter=parameter, direction=direction, reason=reason,
            )
    elif promotion == "INVALIDATED":
        stage, outcome = STAGE_PROMOTION_INVALIDATED, OUTCOME_INCONCLUSIVE
        reason = str(row.get("promotion_reason_code") or "promotion_invalidated")
        lesson = _lesson(
            "promotion_evidence_invalidated",
            "Promotion Gate ogiltigförklarade evidensen (Champion ändrades eller evidens föråldrades). Ingen slutsats om hypotesen.",
            "The Promotion Gate invalidated the evidence (the Champion changed or the evidence went stale). No conclusion about the hypothesis.",
            reason=reason,
        )
    elif promotion == "DEFERRED":
        stage, outcome = STAGE_PROMOTION_DEFERRED, OUTCOME_PENDING
        reason = str(row.get("promotion_reason_code") or "promotion_deferred")
    elif challenger_event == "rejected":
        stage, outcome = STAGE_REJECTED, OUTCOME_NOT_SUPPORTED
        reason = str(row.get("challenger_reason_code") or "challenger_rejected")
        lesson = _lesson(
            "challenger_rejected",
            f"Challengern för {parameter} {direction} avvisades ({reason}).",
            f"The challenger for {parameter} {direction} was rejected ({reason}).",
            parameter=parameter, direction=direction, reason=reason,
        )
    elif challenger_event == "archived":
        stage, outcome = STAGE_ARCHIVED, OUTCOME_INCONCLUSIVE
        reason = str(row.get("challenger_reason_code") or "archived")
    elif challenger_event == "shadow_completed" or shadow_event == "completed":
        stage, outcome = STAGE_SHADOW_COMPLETED, OUTCOME_PENDING
        reason = "awaiting_promotion_gate"
    elif challenger_event == "shadow_started" or shadow_event == "started":
        stage, outcome = STAGE_SHADOW, OUTCOME_PENDING
        reason = "paper_shadow_observing"
    elif shadow_event in {"failed", "cancelled"}:
        stage, outcome = STAGE_SHADOW, OUTCOME_INCONCLUSIVE
        reason = f"shadow_{shadow_event}"
    elif row.get("challenger_id") or challenger_event:
        stage, outcome = STAGE_CHALLENGER, OUTCOME_PENDING
        reason = challenger_event or "challenger_registered"
    elif bridge:
        status = str(bridge.get("status") or "").upper()
        if status in {"CREATED", "EXISTING"}:
            stage, outcome = STAGE_CHALLENGER, OUTCOME_PENDING
            reason = "challenger_registered"
        elif status == "WAITING":
            stage, outcome = STAGE_BRIDGE_WAITING, OUTCOME_PENDING
            reason = str(bridge.get("reason") or bridge.get("first_failed_gate") or "bridge_waiting")
            if reason == "evidence_policy_not_enough_evidence":
                lesson = _lesson(
                    "evidence_policy_waiting",
                    "Evidence Policy har inte tillräckligt många oberoende replikationer ännu. Systemet väntar på fler analyser, ingen operatörsåtgärd krävs än.",
                    "Evidence Policy does not yet have enough independent replications. The system waits for more analyses; no operator action is needed yet.",
                    missing_evidence=["independent_replications"],
                )
            age = _age(row.get("bridge_decided_at"), now)
            if age is not None and age > BRIDGE_WAITING_STALE_AFTER:
                reason = f"bridge_waiting_stale:{reason}"
                lesson = _lesson(
                    "bridge_waiting_stale",
                    f"Bron har väntat mer än {BRIDGE_WAITING_STALE_AFTER.days} dagar på {bridge.get('first_failed_gate') or bridge.get('reason')}. Kedjan avslutar inte sig själv; en operatör behöver avgöra.",
                    f"The bridge has waited more than {BRIDGE_WAITING_STALE_AFTER.days} days on {bridge.get('first_failed_gate') or bridge.get('reason')}. The chain does not resolve by itself; an operator must decide.",
                    first_failed_gate=bridge.get("first_failed_gate"), decided_at=row.get("bridge_decided_at"),
                )
        elif status == "DUPLICATE_CHILD_GENOME":
            stage, outcome = STAGE_BRIDGE_BLOCKED, OUTCOME_INCONCLUSIVE
            reason = "duplicate_child_genome"
        else:
            # Policy and operational blockers are not evidence of negative P&L.
            stage, outcome = STAGE_BRIDGE_BLOCKED, OUTCOME_BLOCKED
            reason = str(bridge.get("first_failed_gate") or bridge.get("reason") or "bridge_blocked")
            lesson = _lesson(
                "bridge_gate_blocked",
                f"{parameter} {direction} stoppades av challenger-bron ({reason}). Detta bevisar inte dålig avkastning; åtgärda blockeringen och ompröva evidensen.",
                f"{parameter} {direction} was blocked by the challenger bridge ({reason}). This does not prove underperformance; resolve the blocker and re-evaluate evidence.",
                parameter=parameter, direction=direction, reason=reason,
            )
    elif run_status == "completed":
        final = str(summary.get("final_status") or "")
        if candidate_status in {"validated", "challenger", "promoted"} or final == "validated":
            stage, outcome = STAGE_VALIDATED, OUTCOME_PENDING
            reason = "awaiting_challenger_bridge"
        elif (
            (candidate_status == "rejected" or final == "rejected")
            and str(summary.get("classification") or "") == "INCONCLUSIVE"
        ):
            # Not enough holdout evidence is a gap to close, not a verdict.
            stage, outcome = STAGE_REJECTED, OUTCOME_INCONCLUSIVE
            reason = str(summary.get("decision") or "INSUFFICIENT_EVIDENCE").lower()
            lesson = _lesson(
                "validation_inconclusive",
                f"{parameter} {direction} fick inget avgörande i walk-forward ({reason}): för få fönster eller affärer för att skilja barn från förälder. Hypotesen förkastas inte; den omprövas när mer historik eller fler symboler finns.",
                f"{parameter} {direction} was inconclusive in walk-forward ({reason}): too few windows or trades to separate child from parent. The hypothesis is not refuted; it is reassessed when more history or symbols exist.",
                parameter=parameter, direction=direction, reason=reason,
                missing_evidence=["holdout_windows_or_trades"],
            )
        elif candidate_status == "rejected" or final == "rejected":
            stage, outcome = STAGE_REJECTED, OUTCOME_NOT_SUPPORTED
            reason = str(summary.get("classification") or summary.get("decision") or summary.get("reason") or "rejected")
            lesson = _lesson(
                "walk_forward_rejected",
                f"{parameter} {direction} generaliserade inte i purged walk-forward ({reason}). Samma hypotesidentitet köas inte igen; nästa steg är motsatt riktning eller nytt dataset.",
                f"{parameter} {direction} did not generalise in purged walk-forward ({reason}). The same hypothesis identity is not requeued; the next step is the opposite direction or a new dataset.",
                parameter=parameter, direction=direction, reason=reason,
            )
        elif final == "blocked":
            stage, outcome = STAGE_BLOCKED, OUTCOME_BLOCKED
            reason = str(summary.get("reason") or summary.get("blocked_reason") or "evidence_policy_blocked")
        else:
            stage, outcome = STAGE_VALIDATED if candidate_status == "validated" else STAGE_RUNNING, OUTCOME_PENDING
            reason = final or candidate_status or "completed"
    elif run_status == "blocked":
        stage, outcome = STAGE_BLOCKED, OUTCOME_BLOCKED
        reason = str(error.get("reason") or error.get("code") or run_stage or "blocked")
        lesson = _lesson(
            "validation_blocked",
            f"Valideringen stoppades ({reason}) innan ett resultat fanns. Blockeringen är inte evidens mot hypotesen.",
            f"Validation was blocked ({reason}) before a result existed. The block is not evidence against the hypothesis.",
            reason=reason, stage=run_stage,
        )
    elif run_status == "failed":
        stage, outcome = STAGE_FAILED, OUTCOME_INCONCLUSIVE
        reason = str(error.get("reason") or error.get("error") or error.get("code") or run_stage or "failed")
    elif run_status == "running":
        stage, outcome = STAGE_RUNNING, OUTCOME_PENDING
        reason = run_stage or "running"
    else:
        stage, outcome = STAGE_QUEUED, OUTCOME_PENDING
        reason = "queued"
        age = _age(row.get("run_created_at"), now)
        if age is not None and age > QUEUE_STALE_AFTER:
            reason = "queued_not_claimed"

    economic = economic_result(row.get("comparison"))
    if economic and economic.get("verdict") == "higher_return_with_disproportionate_risk" and outcome == OUTCOME_NOT_SUPPORTED:
        lesson = _lesson(
            "not_better_risk_adjusted",
            f"{parameter} {direction} gav högre avkastning än föräldern men till oproportionerligt högre risk (drawdown eller fler förlustfönster). Det räknas inte som en förbättring.",
            f"{parameter} {direction} returned more than the parent but at disproportionately higher risk (drawdown or more losing windows). That does not count as an improvement.",
            parameter=parameter, direction=direction, economic_result=economic,
        )
    return to_json_compatible(
        {
            "version": FOLLOWUP_VERSION,
            "stage": stage,
            "outcome": outcome,
            "reason_code": reason,
            "lesson": lesson,
            "paper_monitoring": monitoring,
            "economic_result": economic,
            "terminal": outcome in TERMINAL_OUTCOMES,
        }
    )


def economic_result(comparison: Any) -> dict[str, Any] | None:
    """Did the tested change improve net profit and risk against its parent?

    Derived from the holdout comparison the research runner persisted
    (``artifacts.p5_comparison``): per-symbol mean return delta and the
    risk-adjusted check. ``None`` before a comparison exists.
    """

    if not isinstance(comparison, dict) or not comparison:
        return None
    decision = str(comparison.get("decision") or "")
    classification = str(comparison.get("classification") or "")
    per_symbol = {
        symbol: {
            "mean_return_delta_pct": item.get("mean_child_minus_parent_return_pct"),
            "paired_windows": item.get("paired_windows"),
        }
        for symbol, item in (comparison.get("holdout_per_symbol") or {}).items()
        if isinstance(item, dict)
    }
    risk = {
        symbol: {
            "passed": item.get("passed"),
            "deltas": item.get("deltas"),
            "reason": item.get("reason"),
        }
        for symbol, item in (comparison.get("holdout_economic_risk_check") or {}).items()
        if isinstance(item, dict)
    }
    if classification == "SUCCESS":
        verdict = "improved_net_return_and_risk"
    elif decision == "CHILD_NOT_BETTER_RISK_ADJUSTED":
        verdict = "higher_return_with_disproportionate_risk"
    elif classification == "INCONCLUSIVE":
        verdict = "insufficient_evidence"
    elif classification:
        verdict = "did_not_improve_net_return"
    else:
        verdict = "pending"
    return {
        "verdict": verdict,
        "classification": classification or None,
        "decision": decision or None,
        "holdout_per_symbol": per_symbol,
        "risk_adjusted": risk,
        "historical_only": True,
        "note": "Historical holdout against the frozen parent; PAPER Shadow and Promotion Gate decide forward evidence.",
    }


async def run_advisor_followup_once(
    *,
    repository: Any,
    now: datetime,
) -> dict[str, Any]:
    """Derive and upsert the outcome ledger for every advisor hypothesis."""

    rows = await repository.followup_chain_rows()
    health: dict[str, Any] | None = None
    updated = 0
    errors = 0
    terminal = 0
    for row in rows:
        try:
            if health is None and str(row.get("champion_action") or "") == "promoted":
                try:
                    health = await repository.champion_health() or {}
                except Exception:
                    health = {}
            derived = derive_hypothesis_outcome(
                {**row, "champion_health": health or {}}, now=now
            )
            await repository.upsert_hypothesis_outcome(
                hypothesis_identity_fingerprint=str(row["hypothesis_identity_fingerprint"]),
                evolution_run_id=row.get("run_id"),
                candidate_id=row.get("candidate_id"),
                lineage=row.get("lineage"),
                parameter=row.get("parameter"),
                direction=row.get("direction"),
                created_by=row.get("created_by"),
                stage=derived["stage"],
                outcome=derived["outcome"],
                reason_code=derived["reason_code"],
                lesson={
                    **(derived["lesson"] or {}),
                    **({"paper_monitoring": derived["paper_monitoring"]} if derived["paper_monitoring"] else {}),
                    **({"economic_result": derived["economic_result"]} if derived.get("economic_result") else {}),
                },
                observed_at=now,
            )
            updated += 1
            if derived["terminal"]:
                terminal += 1
        except Exception as exc:
            errors += 1
            print(
                "[learning] advisor_followup_error="
                f"{type(exc).__name__}: {exc} "
                f"hypothesis={row.get('hypothesis_identity_fingerprint')}",
                flush=True,
            )
    return {"rows": len(rows), "updated": updated, "terminal": terminal, "errors": errors}


__all__ = [
    "economic_result",
    "BRIDGE_WAITING_STALE_AFTER",
    "FOLLOWUP_VERSION",
    "OUTCOME_BLOCKED",
    "OUTCOME_INCONCLUSIVE",
    "OUTCOME_NOT_SUPPORTED",
    "OUTCOME_PENDING",
    "OUTCOME_SUPPORTED",
    "derive_hypothesis_outcome",
    "run_advisor_followup_once",
]
