"""Agent root-cause analysis for the Strategy Advisor (v2).

Explains, per PAPER agent and purely from persisted evidence, why the agent
does not open positions. The analysis separates:

* ``missing_ai_component``   a component the genome weights is unavailable
                             (kill switch, budget, missing output);
* ``neutral_market_signal``  every component is available but the current
                             News/Macro state cannot lift the score to the
                             threshold even with Quant at +1;
* ``weak_signal``            the threshold is reachable, the score simply has
                             not crossed it;
* ``safety_filter_block``    the score crossed but a critic, higher-timeframe
                             or required-component veto stopped the BUY;
* ``risk_guard_block``       BUY intents reached Risk Guard and were rejected;
* ``mathematically_unreachable`` / ``technically_broken`` from the existing
                             reachability audit.

It also compares ``legacy-retained-v1`` with ``active-contributors-v2`` score
normalization for the agent's live genome and verifies that v2 can never let
the agent BUY without its required components (required-component-gate-v1 is
enforced under v2). Everything here is descriptive; nothing is mutated.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from app.services.agent_strategy import (
    SCORE_NORMALIZATION_ACTIVE_V2,
    SCORE_NORMALIZATION_LEGACY_V1,
    evaluate_required_component_gate,
)


ROOT_CAUSE_VERSION = "agent-root-cause-v1"

# Classifications, most structural first.
EXECUTION_HALTED = "execution_halted"
LIFECYCLE_NO_NEW_ENTRY = "lifecycle_no_new_entry"
COLONY_NOT_DECIDING = "colony_not_deciding"
NOT_EVALUATED = "not_evaluated"
TECHNICALLY_BROKEN = "technically_broken"
MISSING_AI_COMPONENT = "missing_ai_component"
MATHEMATICALLY_UNREACHABLE = "mathematically_unreachable"
RISK_GUARD_BLOCK = "risk_guard_block"
SAFETY_FILTER_BLOCK = "safety_filter_block"
NEUTRAL_MARKET_SIGNAL = "neutral_market_signal"
WEAK_SIGNAL = "weak_signal"
TRADING = "trading"
INSUFFICIENT_EVIDENCE = "insufficient_evidence"

STRUCTURAL = frozenset(
    {TECHNICALLY_BROKEN, MISSING_AI_COMPONENT, MATHEMATICALLY_UNREACHABLE}
)

# Decisions needed before a no-trade classification is called confident.
MIN_DECISIONS_LOW = 30
MIN_DECISIONS_HIGH = 200
NEAR_MISS_BAND = Decimal("0.05")

_COMPONENTS = ("quant", "news", "macro")


def _d(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _text(sv: str, en: str) -> dict[str, str]:
    return {"sv": sv, "en": en}


def _fmt(value: Any, digits: int = 3) -> str:
    parsed = _d(value)
    return "?" if parsed is None else f"{float(parsed):.{digits}f}"


# ---------------------------------------------------------------------------
# Normalization comparison and safety check
# ---------------------------------------------------------------------------


def _policy_row(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(row, dict):
        return None
    gate = row.get("required_component_gate") or {}
    return {
        "max_reachable_buy_score": row.get("max_reachable_buy_score"),
        "threshold_margin": row.get("threshold_margin"),
        "buy_reachable": bool(row.get("buy_reachable")),
        "reachability_status": row.get("reachability_status"),
        "classification": row.get("classification"),
        "blocking_gate_by_symbol": row.get("blocking_gate_by_symbol") or {},
        "denominator_weight": row.get("denominator_weight"),
        "contributing_weight": row.get("contributing_weight"),
        "unavailable_weight": row.get("unavailable_weight"),
        "required_component_gate": {
            "mode": gate.get("mode"),
            "passed": gate.get("passed"),
            "reason": gate.get("reason"),
            "required_components": list(gate.get("required_components") or []),
            "missing_required_components": list(
                gate.get("missing_required_components") or []
            ),
        },
    }


def compare_normalization(
    *,
    genome: dict[str, Any],
    legacy: dict[str, Any] | None,
    v2: dict[str, Any] | None,
    contribution_available: dict[str, bool],
) -> dict[str, Any]:
    """Compare both normalization policies and prove the gate holds under v2.

    The safety claim is evaluated directly against the runtime gate function,
    not inferred from the audit rows, so the advisor can never report a v2
    "unlock" that the required-component gate would veto at runtime.
    """

    live_policy = str(
        genome.get("score_normalization_policy") or SCORE_NORMALIZATION_LEGACY_V1
    )
    legacy_row = _policy_row(legacy)
    v2_row = _policy_row(v2)
    gate_under_v2 = evaluate_required_component_gate(
        genome=genome,
        normalization_policy=SCORE_NORMALIZATION_ACTIVE_V2,
        contribution_available=contribution_available,
    )
    gate_under_legacy = evaluate_required_component_gate(
        genome=genome,
        normalization_policy=SCORE_NORMALIZATION_LEGACY_V1,
        contribution_available=contribution_available,
    )
    enforced_under_v2 = gate_under_v2.get("mode") == "enforced"
    gate_passes_under_v2 = bool(gate_under_v2.get("passed"))
    legacy_reachable = bool(legacy_row and legacy_row["buy_reachable"])
    v2_reachable = bool(v2_row and v2_row["buy_reachable"])
    v2_unlocks_score = (not legacy_reachable) and v2_reachable
    # v2 may only unlock a BUY when the required-component gate also passes;
    # a score unlock behind a failing enforced gate is not an unlock.
    v2_unlocks_buy = v2_unlocks_score and gate_passes_under_v2
    integrity_ok = enforced_under_v2
    return {
        "live_policy": live_policy,
        "legacy_retained_v1": legacy_row,
        "active_contributors_v2": v2_row,
        "required_component_gate_under_legacy": {
            "mode": gate_under_legacy.get("mode"),
            "passed": gate_under_legacy.get("passed"),
            "missing_required_components": list(
                gate_under_legacy.get("missing_required_components") or []
            ),
        },
        "required_component_gate_under_v2": {
            "mode": gate_under_v2.get("mode"),
            "passed": gate_under_v2.get("passed"),
            "reason": gate_under_v2.get("reason"),
            "required_components": list(
                gate_under_v2.get("required_components") or []
            ),
            "missing_required_components": list(
                gate_under_v2.get("missing_required_components") or []
            ),
        },
        "v2_unlocks_score_threshold": v2_unlocks_score,
        "v2_blocked_by_required_gate": v2_unlocks_score and not gate_passes_under_v2,
        "v2_unlocks_buy": v2_unlocks_buy,
        "safety_check": {
            "required_component_gate_enforced_under_v2": enforced_under_v2,
            "normalization_cannot_bypass_required_components": integrity_ok,
            "basis": (
                "evaluate_required_component_gate(normalization_policy="
                "active-contributors-v2) must report mode=enforced"
            ),
        },
    }


# ---------------------------------------------------------------------------
# Threshold analysis
# ---------------------------------------------------------------------------


def analyze_threshold(
    *,
    entry_threshold: Decimal | None,
    min_confidence: Decimal | None,
    buckets: list[dict[str, Any]],
    decisions: dict[str, Any],
) -> dict[str, Any]:
    """Describe where the score distribution sits relative to the threshold."""

    total = 0
    at_or_above = 0
    near_miss = 0
    for bucket in buckets:
        score = _d(bucket.get("score"))
        count = int(bucket.get("n") or 0)
        if score is None:
            continue
        total += count
        if entry_threshold is not None:
            if score >= entry_threshold:
                at_or_above += count
            elif score >= entry_threshold - NEAR_MISS_BAND:
                near_miss += count
    max_score = _d(decisions.get("max_score"))
    gap = (
        entry_threshold - max_score
        if entry_threshold is not None and max_score is not None
        else None
    )
    return {
        "entry_threshold": entry_threshold,
        "min_confidence": min_confidence,
        "min_confidence_above_entry_threshold": (
            entry_threshold is not None
            and min_confidence is not None
            and min_confidence > entry_threshold
        ),
        "decisions": int(decisions.get("decisions") or 0),
        "scored_decisions": total,
        "max_score": max_score,
        "p90_score": _d(decisions.get("p90_score")),
        "gap_to_threshold": gap,
        "decisions_at_or_above_threshold": at_or_above,
        "near_misses_within_0_05": near_miss,
        "near_miss_rate_pct": (
            round(near_miss * 100 / total, 1) if total else None
        ),
        "band": str(NEAR_MISS_BAND),
    }


def decisions_crossing(
    buckets: list[dict[str, Any]],
    threshold: Decimal,
) -> int:
    """Count persisted decisions whose score would cross ``threshold``."""

    return sum(
        int(bucket.get("n") or 0)
        for bucket in buckets
        if (score := _d(bucket.get("score"))) is not None and score >= threshold
    )


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------


def _confidence(decisions: int, structural: bool) -> str:
    if structural:
        return "high"
    if decisions >= MIN_DECISIONS_HIGH:
        return "high"
    if decisions >= MIN_DECISIONS_LOW:
        return "medium"
    return "low"


def analyze_agent_root_cause(
    *,
    agent: dict[str, Any],
    risk: dict[str, Any],
    decisions: dict[str, Any],
    buckets: list[dict[str, Any]],
    components: dict[str, dict[str, Any]] | None,
    colony_fresh: bool,
) -> dict[str, Any]:
    genome = agent.get("genome") if isinstance(agent.get("genome"), dict) else {}
    entry_threshold = _d(agent.get("entry_threshold"))
    min_confidence = _d(agent.get("min_confidence"))
    reachability = agent.get("reachability") or {}
    comparison_rows = agent.get("normalization_comparison") or {}
    contribution_available = {
        role: bool(((components or {}).get(role) or {}).get("contribution_available"))
        for role in _COMPONENTS
    }
    # The required-component contract resolves through the lineage, which
    # persisted genomes do not always carry; the agent row always does.
    gate_genome = {**genome, "lineage": genome.get("lineage") or agent.get("lineage")}
    normalization = compare_normalization(
        genome=gate_genome,
        legacy=comparison_rows.get("legacy_retained_v1"),
        v2=comparison_rows.get("active_contributors_v2"),
        contribution_available=contribution_available,
    )
    threshold = analyze_threshold(
        entry_threshold=entry_threshold,
        min_confidence=min_confidence,
        buckets=buckets,
        decisions=decisions,
    )

    evaluations = int(risk.get("evaluations") or 0)
    buy_requests = int(risk.get("buy_requests") or 0)
    approved = int(risk.get("approved_entries") or 0)
    rejected = dict(risk.get("rejected_entry_reasons") or {})
    decision_count = int(decisions.get("decisions") or 0)
    vetoes = {
        "critic": int(decisions.get("critic_vetoes") or 0),
        "higher_timeframe": int(decisions.get("higher_timeframe_vetoes") or 0),
        "required_component": int(decisions.get("required_component_vetoes") or 0),
    }
    vetoed = sum(vetoes.values())
    classification_audit = str(reachability.get("classification") or "")
    gates = reachability.get("blocking_gate_by_symbol") or {}
    missing_required = list(
        normalization["required_component_gate_under_v2"][
            "missing_required_components"
        ]
    )
    weighted_missing = [
        role
        for role in _COMPONENTS
        if not contribution_available[role]
        and (_d((genome.get("weights") or {}).get(role)) or Decimal("0")) != 0
    ]

    blockers: list[str] = []
    detail: dict[str, Any] = {}
    lifecycle_state = str(agent.get("lifecycle_state") or "").upper()

    if agent.get("execution_halted"):
        code = EXECUTION_HALTED
        detail["execution_halt_reason"] = agent.get("execution_halt_reason")
        summary = _text(
            "Agenten är haltad och får inte öppna positioner.",
            "The agent is halted and may not open positions.",
        )
    elif lifecycle_state in {"RETIRED", "DEAD"}:
        code = LIFECYCLE_NO_NEW_ENTRY
        summary = _text(
            f"Lifecycle-status {lifecycle_state} tillåter inga nya köp.",
            f"Lifecycle state {lifecycle_state} allows no new entries.",
        )
    elif evaluations == 0 and decision_count > 0:
        code = TECHNICALLY_BROKEN
        blockers = ["risk_evaluations_missing_for_persisted_decisions"]
        detail["persisted_decisions_without_risk_evaluations"] = decision_count
        summary = _text(
            f"{decision_count} agentbeslut finns men inga Risk Guard-utvärderingar "
            "för samma agent och period. Kontrollera riskpersistensen; "
            "agenten är inte 'ej utvärderad'.",
            f"{decision_count} agent decisions exist but no Risk Guard "
            "evaluations for the same agent and window. Inspect risk persistence; "
            "the agent is not 'unevaluated'.",
        )
    elif evaluations == 0 and not colony_fresh:
        code = COLONY_NOT_DECIDING
        summary = _text(
            "Kolonin fattar inga beslut alls just nu. Se flödesfynden.",
            "The colony is not making any decisions right now. See the flow findings.",
        )
    elif evaluations == 0:
        code = NOT_EVALUATED
        summary = _text(
            "Kolonin är aktiv men utvärderar inte denna agent.",
            "The colony is active but does not evaluate this agent.",
        )
    elif approved > 0:
        code = TRADING
        summary = _text(
            f"{approved} köp godkändes i fönstret. Agenten handlar.",
            f"{approved} entries were approved in the window. The agent trades.",
        )
    elif buy_requests > 0 and rejected:
        code = RISK_GUARD_BLOCK
        top_reason, top_count = next(iter(rejected.items()))
        blockers = [f"risk_guard:{top_reason}"]
        detail["top_reason"] = top_reason
        detail["top_reason_count"] = top_count
        detail["rejected_entry_reasons"] = rejected
        if (
            top_reason == "confidence_below_threshold"
            and threshold["min_confidence_above_entry_threshold"]
        ):
            blockers.append("genome:min_confidence_above_entry_threshold")
            summary = _text(
                f"Signalen passerar entry_threshold {_fmt(entry_threshold)} "
                f"men Risk Guard kräver confidence ≥ min_confidence "
                f"{_fmt(min_confidence)}. För BUY är confidence = |score|, "
                "så genomet blockerar sina egna köpsignaler.",
                f"The signal crosses entry_threshold {_fmt(entry_threshold)} "
                f"but Risk Guard requires confidence ≥ min_confidence "
                f"{_fmt(min_confidence)}. For BUY, confidence = |score|, so "
                "the genome blocks its own buy signals.",
            )
        else:
            summary = _text(
                f"{buy_requests} köpintentioner nådde Risk Guard och alla "
                f"avslogs, oftast med {top_reason}.",
                f"{buy_requests} buy intents reached Risk Guard and all were "
                f"rejected, most often with {top_reason}.",
            )
    elif classification_audit == "technically_broken":
        code = TECHNICALLY_BROKEN
        blockers = [str(gate) for gate in gates.values()] or ["quant_context_missing"]
        summary = _text(
            "Deterministisk Quant-kontext saknas. Ingen linje kan få en "
            "score utan den.",
            "Deterministic Quant context is missing. No lineage can score "
            "without it.",
        )
    elif classification_audit == "component_blocked":
        code = MISSING_AI_COMPONENT
        live_gate = reachability.get("required_component_gate") or {}
        missing_live = list(live_gate.get("missing_required_components") or [])
        missing = missing_live or missing_required
        blockers = [f"required_component:{role}" for role in missing]
        detail["missing_required_components"] = missing
        detail["required_component_gate_mode"] = live_gate.get("mode")
        summary = _text(
            "En komponent som strategin kräver bidrar inte: "
            f"{', '.join(missing) or 'okänd'}. Köp är omöjliga tills den "
            "finns, oavsett score.",
            "A component the strategy requires does not contribute: "
            f"{', '.join(missing) or 'unknown'}. Entries are impossible "
            "until it is available, regardless of score.",
        )
    else:
        code = None
        summary = _text("", "")

    if code is None:
        if classification_audit == "mathematically_unreachable" or (
            not bool(reachability.get("buy_reachable", True))
        ):
            code = MATHEMATICALLY_UNREACHABLE
            blockers = ["structural_max_below_threshold"] + [
                f"component_unavailable:{role}" for role in weighted_missing
            ]
            detail["unavailable_weighted_components"] = weighted_missing
            summary = _text(
                f"Med tillgängliga komponenter kan score som mest bli "
                f"{_fmt(reachability.get('max_reachable_buy_score'))} under "
                f"{normalization['live_policy']}, men entry_threshold är "
                f"{_fmt(entry_threshold)}. Saknade viktade komponenter: "
                f"{', '.join(weighted_missing) or 'inga'}.",
                "With the available components the score can reach at most "
                f"{_fmt(reachability.get('max_reachable_buy_score'))} under "
                f"{normalization['live_policy']}, but entry_threshold is "
                f"{_fmt(entry_threshold)}. Missing weighted components: "
                f"{', '.join(weighted_missing) or 'none'}.",
            )
        elif decision_count < MIN_DECISIONS_LOW:
            code = INSUFFICIENT_EVIDENCE
            summary = _text(
                f"Bara {decision_count} beslut i fönstret. För lite för att "
                "skilja svag signal från tillfällig marknad.",
                f"Only {decision_count} decisions in the window. Too few to "
                "separate a weak signal from a temporary market state.",
            )
        elif vetoed > 0 and int(decisions.get("buy_signals") or 0) == 0:
            code = SAFETY_FILTER_BLOCK
            blockers = [f"{name}_veto" for name, count in vetoes.items() if count]
            detail["vetoes"] = vetoes
            summary = _text(
                f"Score passerade tröskeln {vetoed} gånger men stoppades av "
                "säkerhetsfilter (critic, högre tidsram eller krävd komponent). "
                "Det är avsiktligt skydd, inte ett fel.",
                f"The score crossed the threshold {vetoed} times but was stopped "
                "by safety filters (critic, higher timeframe or required "
                "component). That is intentional protection, not a defect.",
            )
        elif str(gates.get(next(iter(gates), ""), "")).startswith(
            "current_component_state"
        ) or classification_audit == "legitimately_hold":
            code = NEUTRAL_MARKET_SIGNAL
            blockers = ["current_component_state"]
            detail["current_state_max_score"] = reachability.get(
                "current_state_max_score"
            )
            detail["required_macro_state"] = reachability.get("required_macro_state")
            summary = _text(
                "Alla komponenter finns, men med nuvarande News/Macro-läge når "
                "score inte tröskeln ens om Quant vore +1 "
                f"(max {_fmt(reachability.get('current_state_max_score'))} mot "
                f"{_fmt(entry_threshold)}). Agenten väntar legitimt på "
                "stödjande marknadsläge.",
                "Every component is available, but with the current News/Macro "
                "state the score cannot reach the threshold even if Quant were "
                f"+1 (max {_fmt(reachability.get('current_state_max_score'))} vs "
                f"{_fmt(entry_threshold)}). The agent legitimately waits for a "
                "supportive market state.",
            )
        else:
            code = WEAK_SIGNAL
            blockers = ["score_below_threshold"]
            summary = _text(
                f"Tröskeln {_fmt(entry_threshold)} är nåbar men högsta score i "
                f"fönstret var {_fmt(threshold['max_score'])} "
                f"(gap {_fmt(threshold['gap_to_threshold'])}, "
                f"{threshold['near_misses_within_0_05']} nästan-träffar inom "
                "0.05). Signalen är verkligt svag i denna period.",
                f"The threshold {_fmt(entry_threshold)} is reachable but the "
                f"highest score in the window was {_fmt(threshold['max_score'])} "
                f"(gap {_fmt(threshold['gap_to_threshold'])}, "
                f"{threshold['near_misses_within_0_05']} near misses within "
                "0.05). The signal is genuinely weak in this period.",
            )

    structural = code in STRUCTURAL or code in {
        EXECUTION_HALTED,
        LIFECYCLE_NO_NEW_ENTRY,
        RISK_GUARD_BLOCK,
    }
    confidence = _confidence(decision_count, structural)
    if code in {INSUFFICIENT_EVIDENCE, COLONY_NOT_DECIDING, NOT_EVALUATED}:
        confidence = "low"

    integrity = normalization["safety_check"]
    return {
        "version": ROOT_CAUSE_VERSION,
        "classification": code,
        "confidence": confidence,
        "summary": summary,
        "blockers": blockers,
        "detail": detail,
        "trading": code == TRADING,
        "structural": code in STRUCTURAL,
        "insufficient_evidence": code == INSUFFICIENT_EVIDENCE,
        "threshold_analysis": threshold,
        "normalization": normalization,
        "component_availability": contribution_available,
        "weighted_unavailable_components": weighted_missing,
        "safety_filter_vetoes": vetoes,
        "gate_integrity_ok": bool(
            integrity["normalization_cannot_bypass_required_components"]
        ),
        "evidence": {
            "evaluations": evaluations,
            "buy_requests": buy_requests,
            "approved_entries": approved,
            "decisions": decision_count,
            "buy_signals": int(decisions.get("buy_signals") or 0),
            "reachability_classification": classification_audit or None,
            "blocking_gate_by_symbol": gates,
        },
    }


__all__ = [
    "ROOT_CAUSE_VERSION",
    "analyze_agent_root_cause",
    "analyze_threshold",
    "compare_normalization",
    "decisions_crossing",
]
