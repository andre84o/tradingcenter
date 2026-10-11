"""Per-agent learning process view (phase 4).

Turns the pieces the advisor already computes (24-hour root cause,
multi-period inactivity analysis with evidence gaps, recommendations with
their validation state, the follow-up ledger) into one ordered process so
the dashboard can show where an agent is in the chain and what blocks the
next step. Purely derived; it has no state and no authority.
"""

from __future__ import annotations

from typing import Any

from app.services.agent_advisor_followup import (
    OUTCOME_BLOCKED,
    OUTCOME_INCONCLUSIVE,
    OUTCOME_NOT_SUPPORTED,
    OUTCOME_SUPPORTED,
)
from app.services.agent_inactivity_learning import (
    CLASS_INSUFFICIENT_EVIDENCE,
    CLASS_LEGITIMATE_WAITING,
    CLASS_MISCALIBRATED_THRESHOLD,
    CLASS_STRUCTURAL,
    CLASS_TECHNICAL_FAULT,
    CLASS_TRADING,
    HYPOTHESIS_PARAMETER,
)
from app.services.knowledge_bank import to_json_compatible


PROCESS_VERSION = "agent-advisor-process-v1"

STEP_DIAGNOSIS = "diagnosis_24h"
STEP_INACTIVITY = "inactivity_multi_period"
STEP_EVIDENCE = "evidence_floor"
STEP_HYPOTHESIS = "hypothesis"
STEP_HAND_OFF = "hand_off"
STEP_VALIDATION = "historical_validation"
STEP_EVIDENCE_POLICY = "evidence_policy"
STEP_BRIDGE = "challenger_bridge"
STEP_CHALLENGER = "challenger"
STEP_SHADOW = "paper_shadow"
STEP_GATE = "promotion_gate"
STEP_PAPER = "paper_monitoring"
STEPS = (
    STEP_DIAGNOSIS,
    STEP_INACTIVITY,
    STEP_EVIDENCE,
    STEP_HYPOTHESIS,
    STEP_HAND_OFF,
    STEP_VALIDATION,
    STEP_EVIDENCE_POLICY,
    STEP_BRIDGE,
    STEP_CHALLENGER,
    STEP_SHADOW,
    STEP_GATE,
    STEP_PAPER,
)

STATUS_DONE = "done"
STATUS_ACTIVE = "active"
STATUS_WAITING = "waiting"
STATUS_BLOCKED = "blocked"
STATUS_NOT_STARTED = "not_started"
STATUS_NOT_APPLICABLE = "not_applicable"
STATUS_FAILED = "failed"

# Ledger stage -> (step reached, status of that step)
_STAGE_STEP: dict[str, tuple[str, str]] = {
    "queued": (STEP_VALIDATION, STATUS_WAITING),
    "running": (STEP_VALIDATION, STATUS_ACTIVE),
    "validated": (STEP_EVIDENCE_POLICY, STATUS_WAITING),
    "rejected": (STEP_VALIDATION, STATUS_FAILED),
    "blocked": (STEP_VALIDATION, STATUS_BLOCKED),
    "failed": (STEP_VALIDATION, STATUS_FAILED),
    "bridge_waiting": (STEP_BRIDGE, STATUS_WAITING),
    "bridge_blocked": (STEP_BRIDGE, STATUS_BLOCKED),
    "challenger": (STEP_CHALLENGER, STATUS_ACTIVE),
    "shadow": (STEP_SHADOW, STATUS_ACTIVE),
    "shadow_completed": (STEP_GATE, STATUS_WAITING),
    "promotion_deferred": (STEP_GATE, STATUS_WAITING),
    "promotion_invalidated": (STEP_GATE, STATUS_BLOCKED),
    "promotion_rejected": (STEP_GATE, STATUS_FAILED),
    "promoted": (STEP_PAPER, STATUS_ACTIVE),
    "rolled_back": (STEP_PAPER, STATUS_FAILED),
    "archived": (STEP_CHALLENGER, STATUS_NOT_APPLICABLE),
}


def _text(sv: str, en: str) -> dict[str, str]:
    return {"sv": sv, "en": en}


def _step(code: str, status: str, reason: str | None = None, detail: dict[str, str] | None = None, **facts: Any) -> dict[str, Any]:
    return {
        "step": code,
        "status": status,
        "reason": reason,
        "detail": detail,
        "facts": to_json_compatible(facts) if facts else {},
    }


def build_agent_process(
    *,
    root_cause: dict[str, Any] | None,
    inactivity: dict[str, Any] | None,
    recommendations: list[dict[str, Any]],
    hypothesis_outcome: dict[str, Any] | None,
    settings: dict[str, Any],
    analyzer_track: dict[str, Any] | None = None,
) -> dict[str, Any]:
    steps: list[dict[str, Any]] = []
    challenger_enabled = bool(settings.get("research_auto_challenger_enabled"))
    shadow_enabled = bool(settings.get("paper_shadow_enabled"))
    gate_enabled = bool(settings.get("paper_promotion_gate_enabled"))
    hand_off: dict[str, Any] = {}
    auto_enabled = bool(settings.get("advisor_auto_hypothesis_enabled"))
    queue_enabled = bool(settings.get("advisor_validation_queue_enabled"))
    runner_enabled = bool(settings.get("research_auto_parameter_evolution_enabled"))

    # 1. 24h diagnosis
    if root_cause is None:
        steps.append(_step(STEP_DIAGNOSIS, STATUS_BLOCKED, "diagnostics_unavailable",
                           _text("Rotorsaksanalysen saknar evidenskällor.", "Root-cause analysis lacks evidence sources.")))
    elif root_cause.get("insufficient_evidence"):
        steps.append(_step(STEP_DIAGNOSIS, STATUS_WAITING, "insufficient_evidence",
                           _text("För få beslut senaste fönstret.", "Too few decisions in the latest window."),
                           classification=root_cause.get("classification")))
    else:
        steps.append(_step(STEP_DIAGNOSIS, STATUS_DONE, str(root_cause.get("classification") or ""),
                           None, confidence=root_cause.get("confidence")))

    # 2. multi-period inactivity
    classification = str((inactivity or {}).get("classification") or "")
    gaps = list((inactivity or {}).get("evidence_gaps") or [])
    hypothesis = (inactivity or {}).get("hypothesis") or {}
    if inactivity is None:
        steps.append(_step(STEP_INACTIVITY, STATUS_BLOCKED, "inactivity_periods_unavailable",
                           _text("Flerperiodsdata saknas.", "Multi-period data is unavailable.")))
    elif classification == CLASS_TRADING:
        steps.append(_step(STEP_INACTIVITY, STATUS_NOT_APPLICABLE, "agent_trading"))
    elif classification == CLASS_INSUFFICIENT_EVIDENCE:
        steps.append(_step(STEP_INACTIVITY, STATUS_WAITING, "insufficient_evidence",
                           _text("Ingen bedömning ännu; evidens samlas.", "No verdict yet; evidence is being collected."),
                           confidence=inactivity.get("confidence")))
    elif classification == CLASS_TECHNICAL_FAULT:
        steps.append(_step(STEP_INACTIVITY, STATUS_BLOCKED, "technical_fault",
                           _text("Tekniskt fel i flödet; inaktiviteten säger inget om strategin.",
                                 "Technical fault in the flow; inactivity says nothing about the strategy."),
                           blockers=hypothesis.get("blockers")))
    else:
        steps.append(_step(STEP_INACTIVITY, STATUS_DONE, classification, None,
                           confidence=inactivity.get("confidence")))

    # 3. evidence floor
    assessment_gaps = [g for g in gaps if g.get("blocks") == "assessment"]
    hypothesis_gaps = [g for g in gaps if g.get("blocks") == "hypothesis"]
    hand_off_gaps = [g for g in gaps if g.get("blocks") == "hand_off"]
    if inactivity is None or classification in {CLASS_TRADING, CLASS_TECHNICAL_FAULT}:
        steps.append(_step(STEP_EVIDENCE, STATUS_NOT_APPLICABLE, None))
    elif assessment_gaps or hypothesis_gaps:
        pending = assessment_gaps or hypothesis_gaps
        steps.append(_step(STEP_EVIDENCE, STATUS_WAITING, ",".join(str(g.get("code")) for g in pending),
                           _text("Systemet samlar evidens och omprövar när underlaget förändras.",
                                 "The system collects evidence and reassesses when the dataset changes."),
                           gaps=pending, reassessment=(inactivity or {}).get("reassessment")))
    else:
        steps.append(_step(STEP_EVIDENCE, STATUS_DONE, "evidence_floor_met", None,
                           remaining_gaps=hand_off_gaps))

    # 4-5. A trading agent is improved by the Learning Analyzer track on its
    # closed PAPER outcomes; the advisor shows that track instead of a
    # profitability proposal that no automatic job would ever queue.
    analyzer_mode = classification == CLASS_TRADING and analyzer_track is not None
    primary = None
    if analyzer_mode:
        track = analyzer_track or {}
        run = track.get("run")
        hand_off = {}
        if run:
            validation = dict(track.get("validation") or {})
            v_status = str(validation.get("status") or "queued")
            steps.append(_step(STEP_HYPOTHESIS, STATUS_DONE,
                               f"learning_analyzer:{run.get('parameter')}:{run.get('direction')}", None,
                               parameter=run.get("parameter"), direction=run.get("direction"),
                               track="learning_analyzer", parent_kind=track.get("parent_kind")))
            steps.append(_step(STEP_HAND_OFF, STATUS_DONE, v_status, None,
                               run_id=validation.get("run_id"), candidate_id=validation.get("candidate_id")))
        else:
            validation = {}
            v_status = "not_queued"
            if not track.get("enabled"):
                steps.append(_step(STEP_HYPOTHESIS, STATUS_BLOCKED, "learning_auto_strategy_evolution_disabled",
                                   _text("Handlande agenter förbättras via Learning Analyzer-spåret, som är avstängt (LEARNING_AUTO_PAPER_ANALYSIS_ENABLED + LEARNING_AUTO_STRATEGY_EVOLUTION_ENABLED).",
                                         "Trading agents are improved through the Learning Analyzer track, which is disabled (LEARNING_AUTO_PAPER_ANALYSIS_ENABLED + LEARNING_AUTO_STRATEGY_EVOLUTION_ENABLED).")))
            else:
                steps.append(_step(STEP_HYPOTHESIS, STATUS_WAITING, "learning_analyzer_evidence_floor",
                                   _text("Learning Analyzer bildar en hypotes först när stängda affärer når evidensgolven (urval, vinnare, förlorare, effekt, rank-IC).",
                                         "The Learning Analyzer forms a hypothesis only once closed trades meet its evidence floors (sample, winners, losers, effect, rank IC)."),
                                   closed_outcomes_in_window=track.get("closed_outcomes_in_window"),
                                   min_sample_size=track.get("min_sample_size"),
                                   min_winner_samples=track.get("min_winner_samples"),
                                   min_loser_samples=track.get("min_loser_samples")))
            steps.append(_step(STEP_HAND_OFF, STATUS_NOT_STARTED, None))
    else:
        # 4. hypothesis
        parameter_recs = [
            rec for rec in recommendations
            if (rec.get("validation") or {}).get("mechanism") == "autonomous_parameter_track"
        ]
        primary = None
        identity = hypothesis.get("hypothesis_identity_fingerprint")
        if identity:
            primary = next((rec for rec in parameter_recs if rec.get("hypothesis_identity_fingerprint") == identity), None)
        if primary is None and parameter_recs:
            primary = parameter_recs[0]
        if classification in {CLASS_STRUCTURAL, CLASS_TECHNICAL_FAULT} and hypothesis.get("kind") != HYPOTHESIS_PARAMETER:
            steps.append(_step(STEP_HYPOTHESIS, STATUS_BLOCKED, ",".join(hypothesis.get("blockers") or []) or classification,
                               hypothesis.get("reason")))
        elif ((hypothesis.get("economic_rationale") or {}).get("abstain_is_correct")):
            steps.append(_step(STEP_HYPOTHESIS, STATUS_NOT_APPLICABLE, "abstaining_is_economically_correct",
                               _text("De affärer en lägre tröskel skulle släppa igenom hade förlorat pengar efter kostnader. Att inte handla är rätt.",
                                     "The trades a lower threshold would admit would have lost money after costs. Not trading is correct."),
                               economic_rationale=hypothesis.get("economic_rationale")))
        elif hypothesis.get("kind") == HYPOTHESIS_PARAMETER and any(
            str(blocker).startswith("no_economic_case:") for blocker in hypothesis.get("blockers") or []
        ):
            steps.append(_step(STEP_HYPOTHESIS, STATUS_WAITING,
                               ",".join(b for b in hypothesis.get("blockers") or [] if str(b).startswith("no_economic_case:")),
                               _text("Hypotesen saknar ännu ett belagt ekonomiskt syfte; systemet samlar framåtutfall.",
                                     "The hypothesis has no established economic purpose yet; the system is collecting forward outcomes."),
                               economic_rationale=hypothesis.get("economic_rationale")))
        elif hypothesis.get("kind") == HYPOTHESIS_PARAMETER or primary is not None:
            source = hypothesis if hypothesis.get("kind") == HYPOTHESIS_PARAMETER else (primary or {}).get("proposed_change") or {}
            parent = ((primary or {}).get("validation") or {}).get("parent") or hypothesis.get("parent")
            steps.append(_step(STEP_HYPOTHESIS, STATUS_DONE, f"{source.get('parameter')}:{source.get('direction')}", None,
                               parameter=source.get("parameter"), direction=source.get("direction"),
                               evidence_tier=hypothesis.get("evidence_tier") or (primary or {}).get("evidence_tier"),
                               parent_kind=parent.get("kind") if isinstance(parent, dict) else None))
        elif classification == CLASS_LEGITIMATE_WAITING:
            steps.append(_step(STEP_HYPOTHESIS, STATUS_NOT_APPLICABLE, "legitimate_waiting",
                               _text("Ingen hypotes: agenten väntar på sin regim.", "No hypothesis: the agent waits for its regime.")))
        else:
            steps.append(_step(STEP_HYPOTHESIS, STATUS_NOT_STARTED, None))

        # 5. hand-off
        validation = (primary or {}).get("validation") or {}
        v_status = str(validation.get("status") or "not_queued")
        blockers = list(validation.get("blockers") or [])
        persisted = (inactivity or {}).get("persisted") or {}
        hand_off = persisted.get("hand_off") or {}
        if primary is None:
            steps.append(_step(STEP_HAND_OFF, STATUS_NOT_STARTED, None))
        elif v_status != "not_queued":
            steps.append(_step(STEP_HAND_OFF, STATUS_DONE, v_status, None, run_id=validation.get("run_id"),
                               candidate_id=validation.get("candidate_id")))
        elif blockers:
            steps.append(_step(STEP_HAND_OFF, STATUS_BLOCKED, ",".join(blockers),
                               _text("Hypotesen kan inte köas förrän blockeringarna är lösta.",
                                     "The hypothesis cannot be queued until the blockers are resolved."),
                               persisted_hand_off=hand_off.get("status")))
        elif not queue_enabled:
            steps.append(_step(STEP_HAND_OFF, STATUS_BLOCKED, "advisor_validation_queue_disabled",
                               _text("ADVISOR_VALIDATION_QUEUE_ENABLED är av.", "ADVISOR_VALIDATION_QUEUE_ENABLED is off.")))
        elif not auto_enabled:
            steps.append(_step(STEP_HAND_OFF, STATUS_WAITING, "operator_or_auto_hypothesis",
                               _text("Köbar: operatör eller ADVISOR_AUTO_HYPOTHESIS_ENABLED.",
                                     "Queueable: operator or ADVISOR_AUTO_HYPOTHESIS_ENABLED.")))
        else:
            steps.append(_step(STEP_HAND_OFF, STATUS_WAITING, str(hand_off.get("status") or "awaiting_autonomy_cycle"),
                               None, persisted_hand_off=hand_off))

    # 6..12 from the follow-up ledger
    ledger = hypothesis_outcome or {}
    stage = str(ledger.get("stage") or "")
    outcome = str(ledger.get("outcome") or "")
    reached, reached_status = _STAGE_STEP.get(stage, (None, None))
    if stage == "rejected" and outcome == OUTCOME_INCONCLUSIVE:
        # The latest immutable run is inconclusive. The learning worker
        # records whether fresh historical data is being collected, a retry
        # was queued, or the finite retry policy exhausted its budget.
        reached_status = (
            STATUS_WAITING if hand_off.get("status") in {"waiting_for_evidence", "auto_recovering", "queued", "existing", "deferred"}
            else STATUS_BLOCKED
        )
    if reached is None and v_status in {"queued", "running"}:
        reached, reached_status = STEP_VALIDATION, (STATUS_WAITING if v_status == "queued" else STATUS_ACTIVE)
    if reached is None and v_status in {"validated", "rejected", "blocked", "failed"}:
        reached, reached_status = (
            (STEP_EVIDENCE_POLICY, STATUS_WAITING) if v_status == "validated"
            else (STEP_VALIDATION, STATUS_FAILED if v_status != "blocked" else STATUS_BLOCKED)
        )
    downstream = STEPS[STEPS.index(STEP_VALIDATION):]
    for code in downstream:
        if reached is None:
            steps.append(_step(code, STATUS_NOT_STARTED, None))
            continue
        position = STEPS.index(code)
        reached_position = STEPS.index(reached)
        if position < reached_position:
            steps.append(_step(code, STATUS_DONE, None))
        elif position == reached_position:
            reason = ledger.get("reason_code") or v_status
            if stage == "rejected" and outcome == OUTCOME_INCONCLUSIVE:
                reason = (
                    str(hand_off.get("reason"))
                    if hand_off.get("status") in {"waiting_for_evidence", "auto_recovering", "blocked", "queued", "existing", "deferred"}
                    else "inconclusive_retry_requires_new_hypothesis_identity"
                )
            if code == STEP_VALIDATION and reached_status == STATUS_WAITING and not runner_enabled:
                reason = "research_auto_parameter_evolution_disabled"
            # A downstream stage whose worker flag is off would otherwise look
            # like ordinary waiting; name the switch instead.
            if code == STEP_EVIDENCE_POLICY and stage == "validated" and not challenger_enabled:
                reason = "research_auto_challenger_disabled"
            if code == STEP_CHALLENGER and stage == "challenger" and not shadow_enabled:
                reached_status, reason = STATUS_WAITING, "paper_shadow_disabled"
            if code == STEP_GATE and stage in {"shadow_completed", "promotion_deferred"} and not gate_enabled:
                reason = "paper_promotion_gate_disabled"
            if code == STEP_PAPER and stage == "promoted":
                # Promotion creates a PENDING activation only; PENDING to
                # ACTIVE is an explicit operator transition.
                reason = "promoted_activation_requires_operator_approval"
            lesson = ledger.get("lesson") if isinstance(ledger.get("lesson"), dict) else None
            steps.append(_step(code, reached_status, str(reason) if reason else None,
                               (lesson or {}).get("text") if lesson else None,
                               outcome=outcome or None, missing_evidence=((lesson or {}).get("facts") or {}).get("missing_evidence")))
        else:
            steps.append(_step(code, STATUS_NOT_STARTED, None))

    blocked = next((s for s in steps if s["status"] in {STATUS_BLOCKED, STATUS_FAILED}), None)
    waiting = next((s for s in steps if s["status"] in {STATUS_WAITING, STATUS_ACTIVE}), None)
    current = blocked or waiting or next((s for s in reversed(steps) if s["status"] == STATUS_DONE), None)
    terminal = outcome in {OUTCOME_SUPPORTED, OUTCOME_NOT_SUPPORTED}
    return to_json_compatible(
        {
            "version": PROCESS_VERSION,
            "steps": steps,
            "current_step": current["step"] if current else None,
            "current_status": current["status"] if current else None,
            "blocked_at": blocked["step"] if blocked else None,
            "blocking_reason": blocked["reason"] if blocked else None,
            "outcome": outcome or None,
            "terminal": terminal,
            "inconclusive": outcome in {OUTCOME_INCONCLUSIVE, OUTCOME_BLOCKED},
            "authority": {"genome_mutation": False, "paper_live_mutation": False, "promotion": False},
        }
    )


__all__ = ["PROCESS_VERSION", "STEPS", "build_agent_process"]
