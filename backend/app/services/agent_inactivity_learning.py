"""Inactive-agent learning across market periods (Strategy Advisor phase 3).

The 24-hour root cause explains why an agent did not trade *today*. This
module asks the longer question: why has an agent not traded across many
weeks and market regimes, and is that legitimate waiting, a miscalibrated
threshold or a structural problem?

Input is a read-only aggregate of ``agent_decisions`` and
``risk_evaluations`` per ISO week and deterministic market regime for the
agent's current strategy identity. Output is a descriptive classification
with its evidence, an evidence tier from the shared statistics helpers and,
when the evidence warrants it, one research hypothesis expressed in the
same hypothesis identity the autonomous parameter track uses. The module
never mutates a genome, a threshold, Risk Guard, PAPER or LIVE state; a
hypothesis is a proposal for the existing validation chain.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from app.services.agent_advisor_statistics import (
    TIER_DETERMINISTIC,
    TIER_OBSERVATION,
    proportion_test,
)
from app.services.agent_root_cause import (
    COLONY_NOT_DECIDING,
    EXECUTION_HALTED,
    LIFECYCLE_NO_NEW_ENTRY,
    MATHEMATICALLY_UNREACHABLE,
    MISSING_AI_COMPONENT,
    NOT_EVALUATED,
    TECHNICALLY_BROKEN,
)
from app.services.autonomous_strategy_evolution import (
    MUTATION_KIND_NUMERIC,
    genome_fingerprint,
    hypothesis_identity,
)
from app.services.knowledge_bank import canonical_fingerprint, to_json_compatible
from app.services.legacy_genome import SIGNAL_RUNTIME_DEFAULTS
from app.services.legacy_runtime_parent import resolve_validation_parent


INACTIVITY_ANALYSIS_VERSION = "agent-inactivity-learning-v2"

CLASS_LEGITIMATE_WAITING = "legitimate_waiting"
CLASS_MISCALIBRATED_THRESHOLD = "miscalibrated_threshold"
CLASS_STRUCTURAL = "structural"
CLASS_TECHNICAL_FAULT = "technical_fault"
CLASS_TRADING = "trading"
CLASS_INSUFFICIENT_EVIDENCE = "insufficient_evidence"

CONFIDENCE_HIGH = "high"
CONFIDENCE_MEDIUM = "medium"
CONFIDENCE_LOW = "low"

HYPOTHESIS_PARAMETER = "parameter"
HYPOTHESIS_RESEARCH = "research"

# Evidence floors. A period is one ISO week; it qualifies when the colony
# produced enough decisions in it to say anything about the signal.
MIN_DECISIONS_TOTAL = 100
MIN_DECISIONS_PER_PERIOD = 20
MIN_QUALIFIED_PERIODS = 3
MIN_REGIMES = 2
NEAR_MISS_BAND = Decimal("0.05")
STRUCTURAL_GAP = Decimal("0.15")
# Share of qualified periods in which the score came within the near-miss
# band; above this the threshold, not the market, is the limiting factor.
MISCALIBRATION_PERIOD_SHARE = Decimal("0.5")
# Near misses are compared with a 5 % null share: a signal that merely
# brushes the band now and then is waiting, not miscalibrated.
NEAR_MISS_NULL_SHARE = 0.05
# Structural: the signal arithmetic cannot produce an entry (component gone,
# threshold unreachable). Technical: the flow itself is broken or halted, so
# the absence of entries says nothing about the strategy.
STRUCTURAL_ROOT_CAUSES = frozenset(
    {
        MISSING_AI_COMPONENT,
        MATHEMATICALLY_UNREACHABLE,
    }
)
TECHNICAL_ROOT_CAUSES = frozenset(
    {
        TECHNICALLY_BROKEN,
        NOT_EVALUATED,
        EXECUTION_HALTED,
        LIFECYCLE_NO_NEW_ENTRY,
        COLONY_NOT_DECIDING,
    }
)
UNKNOWN_REGIMES = frozenset({"unknown", "missing", "unavailable", ""})
# Evidence floors expressed as gaps so the system can say what is missing.
GAP_DECISIONS_TOTAL = "decisions_total"
GAP_QUALIFIED_PERIODS = "qualified_periods"
GAP_REGIME_DIVERSITY = "regimes_with_near_misses"
GAP_NEAR_MISS_TIER = "near_miss_evidence_tier"
GAP_REGIME_DATA = "regime_data_coverage"
GAP_PERIODS_WITH_NEAR_MISSES = "periods_with_near_misses"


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


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _period_key(row: dict[str, Any]) -> str:
    start = row.get("period_start")
    if isinstance(start, datetime):
        return start.date().isoformat()
    return str(start or "")


def _merge_periods(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge decision and risk rows for one agent into period x regime cells."""

    cells: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        key = (_period_key(row), str(row.get("regime") or "unknown"))
        cell = cells.setdefault(
            key,
            {
                "period_start": key[0],
                "regime": key[1],
                "decisions": 0,
                "buy_signals": 0,
                "near_misses": 0,
                "max_score": None,
                "p90_score": None,
                "approved_entries": 0,
                "rejected_entries": 0,
                "rejected_confidence_below_threshold": 0,
                "higher_timeframe_vetoes": 0,
                "critic_vetoes": 0,
                "required_component_vetoes": 0,
            },
        )
        for field in (
            "decisions",
            "buy_signals",
            "near_misses",
            "approved_entries",
            "rejected_entries",
            "rejected_confidence_below_threshold",
            "higher_timeframe_vetoes",
            "critic_vetoes",
            "required_component_vetoes",
        ):
            cell[field] += _int(row.get(field))
        for field in ("max_score", "p90_score"):
            value = _d(row.get(field))
            if value is not None:
                current = cell[field]
                cell[field] = value if current is None else max(current, value)
    return sorted(cells.values(), key=lambda cell: (cell["period_start"], cell["regime"]))


def _aggregate(cells: list[dict[str, Any]], key: str) -> dict[str, dict[str, Any]]:
    groups: dict[str, dict[str, Any]] = {}
    for cell in cells:
        group = groups.setdefault(
            str(cell[key]),
            {
                "decisions": 0,
                "buy_signals": 0,
                "near_misses": 0,
                "approved_entries": 0,
                "rejected_entries": 0,
                "rejected_confidence_below_threshold": 0,
                "max_score": None,
                "regimes": set(),
                "periods": set(),
            },
        )
        for field in (
            "decisions",
            "buy_signals",
            "near_misses",
            "approved_entries",
            "rejected_entries",
            "rejected_confidence_below_threshold",
        ):
            group[field] += cell[field]
        if cell["max_score"] is not None:
            group["max_score"] = (
                cell["max_score"]
                if group["max_score"] is None
                else max(group["max_score"], cell["max_score"])
            )
        group["regimes"].add(cell["regime"])
        group["periods"].add(cell["period_start"])
    for group in groups.values():
        group["regimes"] = sorted(group["regimes"])
        group["periods"] = sorted(group["periods"])
    return groups


def _parameter_hypothesis(
    *,
    agent: dict[str, Any],
    parameter: str,
    direction: str,
    reason: dict[str, str],
    evidence_tier: str,
    periods_supporting: int,
    regimes_supporting: int,
) -> dict[str, Any]:
    """Express a hypothesis in the autonomous parameter track's identity."""

    lineage = str(agent.get("lineage") or "").strip()
    genome = agent.get("genome") if isinstance(agent.get("genome"), dict) else {}
    resolved = resolve_validation_parent(lineage=lineage, agent_genome=genome)
    blockers: list[str] = list(resolved.blockers)
    identity = None
    parent_fingerprint = None
    genome_identity = None
    parent_block = resolved.parent_block()
    if resolved.baseline is not None and not resolved.blockers:
        parent_fingerprint = genome_fingerprint(resolved.baseline.genome)
        identity = hypothesis_identity(
            lineage=resolved.baseline.lineage,
            parent_genome_fingerprint=parent_fingerprint,
            mutation_kind=MUTATION_KIND_NUMERIC,
            parameter=parameter,
            direction=direction,
        )
    if resolved.relation is not None:
        genome_identity = {
            "relation": resolved.relation["relation"],
            "legacy": resolved.relation["legacy"],
            "missing_keys": resolved.relation["missing_keys"],
            "validation_parent_kind": resolved.kind,
        }
    if evidence_tier == TIER_OBSERVATION:
        blockers.append("insufficient_evidence_observation_only")
    return {
        "kind": HYPOTHESIS_PARAMETER,
        "mechanism": "parameter_track",
        "parameter": parameter,
        "direction": direction,
        "mutation_kind": MUTATION_KIND_NUMERIC,
        "lineage": lineage or None,
        "parent_genome_fingerprint": parent_fingerprint,
        "parent": parent_block,
        "hypothesis_identity_fingerprint": identity,
        "genome_identity": genome_identity,
        "evidence_tier": evidence_tier,
        "periods_supporting": periods_supporting,
        "regimes_supporting": regimes_supporting,
        "reason": reason,
        "blockers": blockers,
        "eligible_for_autonomous_validation": not blockers,
        "authority": {
            "genome_mutation": False,
            "threshold_mutation": False,
            "promotion": False,
            "paper_live_mutation": False,
        },
    }


def _research_hypothesis(
    *,
    question: dict[str, str],
    blockers: list[str],
    evidence_tier: str,
) -> dict[str, Any]:
    return {
        "kind": HYPOTHESIS_RESEARCH,
        "mechanism": "operator_research",
        "parameter": None,
        "direction": None,
        "hypothesis_identity_fingerprint": None,
        "evidence_tier": evidence_tier,
        "reason": question,
        "blockers": blockers,
        "eligible_for_autonomous_validation": False,
        "authority": {
            "genome_mutation": False,
            "threshold_mutation": False,
            "promotion": False,
            "paper_live_mutation": False,
        },
    }


def _gap(
    code: str,
    *,
    required: Any,
    observed: Any,
    sv: str,
    en: str,
    blocks: str,
) -> dict[str, Any]:
    remaining = None
    try:
        remaining = max(0, int(required) - int(observed))
    except (TypeError, ValueError):
        remaining = None
    return {
        "code": code,
        "required": required,
        "observed": observed,
        "remaining": remaining,
        "blocks": blocks,
        "text": _text(sv, en),
    }


def evidence_gaps(
    *,
    total_decisions: int,
    qualified_periods: int,
    near_periods: int,
    near_regimes: int,
    near_tier: str,
    known_regime_share: Decimal | None,
) -> list[dict[str, Any]]:
    """What is still missing before the inactivity verdict can firm up.

    Each gap names the floor, the observation and what the gap blocks
    (``assessment`` = no verdict at all, ``hypothesis`` = no parameter
    hypothesis, ``hand_off`` = hypothesis exists but cannot be queued).
    """

    gaps: list[dict[str, Any]] = []
    if total_decisions < MIN_DECISIONS_TOTAL:
        gaps.append(_gap(
            GAP_DECISIONS_TOTAL, required=MIN_DECISIONS_TOTAL, observed=total_decisions,
            sv=f"{MIN_DECISIONS_TOTAL - total_decisions} fler persisterade beslut för agentens nuvarande strategiidentitet.",
            en=f"{MIN_DECISIONS_TOTAL - total_decisions} more persisted decisions for the agent's current strategy identity.",
            blocks="assessment",
        ))
    if qualified_periods < 2:
        gaps.append(_gap(
            GAP_QUALIFIED_PERIODS, required=2, observed=qualified_periods,
            sv=f"Minst 2 veckor med {MIN_DECISIONS_PER_PERIOD}+ beslut; {qualified_periods} finns.",
            en=f"At least 2 weeks with {MIN_DECISIONS_PER_PERIOD}+ decisions; {qualified_periods} exist.",
            blocks="assessment",
        ))
    elif qualified_periods < MIN_QUALIFIED_PERIODS:
        gaps.append(_gap(
            GAP_QUALIFIED_PERIODS, required=MIN_QUALIFIED_PERIODS, observed=qualified_periods,
            sv=f"Minst {MIN_QUALIFIED_PERIODS} kvalificerade veckor krävs för en tröskelhypotes; {qualified_periods} finns.",
            en=f"At least {MIN_QUALIFIED_PERIODS} qualified weeks are needed for a threshold hypothesis; {qualified_periods} exist.",
            blocks="hypothesis",
        ))
    if known_regime_share is not None and known_regime_share < Decimal("0.5"):
        gaps.append(_gap(
            GAP_REGIME_DATA, required="50%", observed=f"{float(known_regime_share) * 100:.0f}%",
            sv="Mer än hälften av besluten saknar deterministisk regim i strategisnapshot; regimdiversitet kan inte bedömas.",
            en="More than half of the decisions lack a deterministic regime in the strategy snapshot; regime diversity cannot be assessed.",
            blocks="hypothesis",
        ))
    if near_periods > 0 and near_regimes < MIN_REGIMES:
        gaps.append(_gap(
            GAP_REGIME_DIVERSITY, required=MIN_REGIMES, observed=near_regimes,
            sv=f"Nästan-träffar i minst {MIN_REGIMES} kända regimer krävs; {near_regimes} finns.",
            en=f"Near misses in at least {MIN_REGIMES} known regimes are needed; {near_regimes} exist.",
            blocks="hypothesis",
        ))
    if near_periods > 0 and near_tier == TIER_OBSERVATION:
        gaps.append(_gap(
            GAP_NEAR_MISS_TIER, required="indicative", observed=near_tier,
            sv="Andelen nästan-träffar är ännu inte skild från brus (Wilson 95 % mot 5 %); fler beslut krävs.",
            en="The near-miss share is not yet distinguishable from noise (Wilson 95 % against 5 %); more decisions are needed.",
            blocks="hand_off",
        ))
    return gaps


def analyze_agent_inactivity(
    *,
    agent: dict[str, Any],
    period_rows: list[dict[str, Any]],
    root_cause: dict[str, Any] | None,
    window_days: int,
    excluded_decisions: int = 0,
) -> dict[str, Any]:
    """Classify why one agent has not traded across ``period_rows``.

    ``period_rows`` are already filtered to the agent's current strategy
    identity. The result is purely descriptive.
    """

    genome = agent.get("genome") if isinstance(agent.get("genome"), dict) else {}
    threshold = _d(genome.get("entry_threshold")) or _d(
        SIGNAL_RUNTIME_DEFAULTS["entry_threshold"]
    )
    min_confidence = _d(genome.get("min_confidence"))
    cells = _merge_periods(period_rows)
    by_period = _aggregate(cells, "period_start")
    by_regime = _aggregate(cells, "regime")
    total_decisions = sum(cell["decisions"] for cell in cells)
    total_buy_signals = sum(cell["buy_signals"] for cell in cells)
    total_near = sum(cell["near_misses"] for cell in cells)
    total_approved = sum(cell["approved_entries"] for cell in cells)
    total_rejected = sum(cell["rejected_entries"] for cell in cells)
    rejected_confidence = sum(
        cell["rejected_confidence_below_threshold"] for cell in cells
    )
    max_score = max(
        (cell["max_score"] for cell in cells if cell["max_score"] is not None),
        default=None,
    )
    qualified = {
        key: group
        for key, group in by_period.items()
        if group["decisions"] >= MIN_DECISIONS_PER_PERIOD
    }
    near_periods = [
        key for key, group in qualified.items() if group["near_misses"] > 0
    ]
    # An unknown regime must never qualify as an independent second regime.
    near_regimes = [
        key for key, group in by_regime.items()
        if group["near_misses"] > 0 and key not in {"unknown", "missing", "unavailable"}
    ]
    crossing_periods = [
        key for key, group in qualified.items() if group["buy_signals"] > 0
    ]
    regimes_seen = sorted(by_regime)
    gap = (threshold - max_score) if (threshold is not None and max_score is not None) else None
    near_share = proportion_test(
        total_near, total_decisions, null_p=NEAR_MISS_NULL_SHARE
    )
    root_code = str((root_cause or {}).get("classification") or "")
    known_regime_decisions = sum(
        group["decisions"] for key, group in by_regime.items() if key not in UNKNOWN_REGIMES
    )
    known_regime_share = (
        Decimal(known_regime_decisions) / Decimal(total_decisions) if total_decisions else None
    )
    gaps = evidence_gaps(
        total_decisions=total_decisions,
        qualified_periods=len(qualified),
        near_periods=len(near_periods),
        near_regimes=len(near_regimes),
        near_tier=str(near_share.get("tier") or TIER_OBSERVATION),
        known_regime_share=known_regime_share,
    )
    covered_days = max(1, min(int(window_days), len(by_period) * 7)) if by_period else max(1, int(window_days))
    decision_rate_per_day = Decimal(total_decisions) / Decimal(covered_days)
    missing_decisions = max(0, MIN_DECISIONS_TOTAL - total_decisions)
    reassessment = {
        "trigger": "dataset_fingerprint_change",
        "cadence": "learning_worker_interval",
        "decision_rate_per_day": decision_rate_per_day,
        "estimated_days_to_decision_floor": (
            int((Decimal(missing_decisions) / decision_rate_per_day).to_integral_value(rounding="ROUND_CEILING"))
            if missing_decisions and decision_rate_per_day > 0 else (0 if not missing_decisions else None)
        ),
    }

    summary = {
        "window_days": window_days,
        "entry_threshold": threshold,
        "min_confidence": min_confidence,
        "decisions": total_decisions,
        "buy_signals": total_buy_signals,
        "near_misses_within_0_05": total_near,
        "near_miss_share": near_share,
        "approved_entries": total_approved,
        "rejected_entries": total_rejected,
        "rejected_confidence_below_threshold": rejected_confidence,
        "max_score": max_score,
        "gap_to_threshold": gap,
        "periods_total": len(by_period),
        "periods_qualified": len(qualified),
        "periods_with_near_misses": len(near_periods),
        "periods_with_buy_signals": len(crossing_periods),
        "regimes_seen": regimes_seen,
        "regimes_with_near_misses": sorted(near_regimes),
        "known_regime_share": known_regime_share,
        "excluded_decisions_other_identity": int(excluded_decisions or 0),
        "root_cause_24h": root_code or None,
    }
    periods = [
        {
            "period_start": key,
            "qualified": key in qualified,
            "decisions": group["decisions"],
            "buy_signals": group["buy_signals"],
            "near_misses": group["near_misses"],
            "approved_entries": group["approved_entries"],
            "rejected_entries": group["rejected_entries"],
            "max_score": group["max_score"],
            "gap_to_threshold": (
                threshold - group["max_score"]
                if threshold is not None and group["max_score"] is not None
                else None
            ),
            "regimes": group["regimes"],
        }
        for key, group in sorted(by_period.items())
    ]
    regimes = [
        {
            "regime": key,
            "decisions": group["decisions"],
            "buy_signals": group["buy_signals"],
            "near_misses": group["near_misses"],
            "approved_entries": group["approved_entries"],
            "max_score": group["max_score"],
            "periods": len(group["periods"]),
        }
        for key, group in sorted(by_regime.items())
    ]

    hypothesis: dict[str, Any] | None = None
    classification: str
    confidence: str
    explanation: dict[str, str]

    if total_approved > 0:
        classification = CLASS_TRADING
        confidence = CONFIDENCE_HIGH
        explanation = _text(
            f"Agenten fick {total_approved} godkända köp under {window_days} dagar; inaktivitetsanalysen gäller inte.",
            f"The agent had {total_approved} approved entries in {window_days} days; the inactivity analysis does not apply.",
        )
    elif root_code in TECHNICAL_ROOT_CAUSES:
        classification = CLASS_TECHNICAL_FAULT
        confidence = CONFIDENCE_HIGH
        explanation = _text(
            f"Rotorsaken {root_code} är ett tekniskt fel i flödet, inte en strategiegenskap. Frånvaron av köp över {len(qualified)} veckor säger inget om tröskeln förrän flödet fungerar.",
            f"Root cause {root_code} is a technical fault in the flow, not a strategy property. The absence of entries over {len(qualified)} weeks says nothing about the threshold until the flow works.",
        )
        hypothesis = _research_hypothesis(
            question=_text(
                "Åtgärda det tekniska felet (tjänst, lifecycle, halt) och låt systemet ompröva när beslut åter persisteras.",
                "Fix the technical fault (service, lifecycle, halt) and let the system reassess once decisions are persisted again.",
            ),
            blockers=[f"technical_root_cause:{root_code}"],
            evidence_tier=TIER_DETERMINISTIC,
        )
    elif total_decisions == 0 and int(excluded_decisions or 0) > 0:
        classification = CLASS_TECHNICAL_FAULT
        confidence = CONFIDENCE_HIGH
        explanation = _text(
            f"{excluded_decisions} beslut i fönstret bär en annan strategiidentitet än agentens nuvarande genom; inga beslut hör till den aktiva identiteten. Identitetsdrift i persistensen är ett tekniskt fel, inte väntan.",
            f"{excluded_decisions} decisions in the window carry a strategy identity other than the agent's current genome; none belong to the active identity. Identity drift in persistence is a technical fault, not waiting.",
        )
        hypothesis = _research_hypothesis(
            question=_text(
                "Verifiera att agent_decisions.genome_fingerprint/strategy_version_id skrivs för den aktiva identiteten.",
                "Verify that agent_decisions.genome_fingerprint/strategy_version_id are written for the active identity.",
            ),
            blockers=["strategy_identity_mismatch"],
            evidence_tier=TIER_DETERMINISTIC,
        )
    elif total_decisions < MIN_DECISIONS_TOTAL or len(qualified) < 2:
        classification = CLASS_INSUFFICIENT_EVIDENCE
        confidence = CONFIDENCE_LOW
        explanation = _text(
            f"Bara {total_decisions} beslut i {len(qualified)} kvalificerade veckor; minst {MIN_DECISIONS_TOTAL} beslut och 2 veckor krävs.",
            f"Only {total_decisions} decisions over {len(qualified)} qualified weeks; at least {MIN_DECISIONS_TOTAL} decisions and 2 weeks are required.",
        )
    elif root_code in STRUCTURAL_ROOT_CAUSES:
        classification = CLASS_STRUCTURAL
        confidence = CONFIDENCE_HIGH
        explanation = _text(
            f"Rotorsaken {root_code} är strukturell: ingen tröskel eller marknadsperiod ändrar det. Inaktiviteten över {len(qualified)} veckor bekräftar det.",
            f"Root cause {root_code} is structural: no threshold or market period changes it. Inactivity over {len(qualified)} weeks confirms it.",
        )
        hypothesis = _research_hypothesis(
            question=_text(
                "Åtgärda flödet/komponenterna först; en parameterhypotes är meningslös tills tröskeln är nåbar.",
                "Fix the flow/components first; a parameter hypothesis is meaningless until the threshold is reachable.",
            ),
            blockers=[f"structural_root_cause:{root_code}"],
            evidence_tier=TIER_DETERMINISTIC,
        )
    elif (
        total_buy_signals > 0
        and total_rejected > 0
        and rejected_confidence >= max(1, int(total_rejected * 0.8))
        and min_confidence is not None
        and threshold is not None
        and min_confidence > threshold
        and len([k for k, g in qualified.items() if g["rejected_confidence_below_threshold"] > 0]) >= 2
    ):
        classification = CLASS_MISCALIBRATED_THRESHOLD
        confidence = CONFIDENCE_HIGH
        periods_supporting = len(
            [k for k, g in qualified.items() if g["rejected_confidence_below_threshold"] > 0]
        )
        explanation = _text(
            f"{total_buy_signals} köpsignaler i {periods_supporting} veckor avslogs deterministiskt eftersom min_confidence {min_confidence} ligger över entry_threshold {threshold}.",
            f"{total_buy_signals} buy signals over {periods_supporting} weeks were deterministically rejected because min_confidence {min_confidence} is above entry_threshold {threshold}.",
        )
        hypothesis = _parameter_hypothesis(
            agent=agent,
            parameter="min_confidence",
            direction="decrease",
            reason=explanation,
            evidence_tier=TIER_DETERMINISTIC,
            periods_supporting=periods_supporting,
            regimes_supporting=len(
                [k for k, g in by_regime.items() if g["rejected_confidence_below_threshold"] > 0]
            ),
        )
    elif (
        gap is not None
        and gap > STRUCTURAL_GAP
        and not near_periods
        and len(qualified) < MIN_QUALIFIED_PERIODS
    ):
        # A large gap in only two weeks is not proof of a persistent
        # structural failure. Keep collecting point-in-time evidence; the
        # autonomous advisor will re-evaluate without operator intervention.
        classification = CLASS_INSUFFICIENT_EVIDENCE
        confidence = CONFIDENCE_LOW
        explanation = _text(
            f"Stor score-skillnad {gap}, men bara {len(qualified)} kvalificerade veckor av {MIN_QUALIFIED_PERIODS}; klassificera inte strategin som strukturellt blockerad ännu.",
            f"Large score gap {gap}, but only {len(qualified)} of {MIN_QUALIFIED_PERIODS} qualified weeks; do not classify the strategy as structurally blocked yet.",
        )
    elif gap is not None and gap > STRUCTURAL_GAP and not near_periods:
        classification = CLASS_STRUCTURAL
        confidence = CONFIDENCE_MEDIUM if len(qualified) >= MIN_QUALIFIED_PERIODS else CONFIDENCE_LOW
        explanation = _text(
            f"Högsta score {max_score} nådde aldrig närmare än {gap} tröskeln {threshold} i {len(qualified)} veckor och {len(regimes_seen)} regimer. Det är inte en kalibreringsfråga utan en signalstruktur som inte producerar köp.",
            f"The highest score {max_score} never came closer than {gap} to the threshold {threshold} over {len(qualified)} weeks and {len(regimes_seen)} regimes. That is not calibration but a signal structure that does not produce entries.",
        )
        hypothesis = _research_hypothesis(
            question=_text(
                "Undersök viktning/komponenter för linjen i forskningsspåret; en tröskelsänkning på mer än 0.15 är utanför registrets autonoma svep.",
                "Investigate the lineage's weighting/components in the research track; a threshold cut above 0.15 is outside the registry's autonomous sweep.",
            ),
            blockers=["gap_exceeds_autonomous_sweep"],
            evidence_tier=near_share["tier"],
        )
    elif (
        len(qualified) >= MIN_QUALIFIED_PERIODS
        and Decimal(len(near_periods)) >= Decimal(len(qualified)) * MISCALIBRATION_PERIOD_SHARE
        and len(near_regimes) >= MIN_REGIMES
    ):
        classification = CLASS_MISCALIBRATED_THRESHOLD
        tier = near_share["tier"]
        confidence = (
            CONFIDENCE_HIGH
            if len(near_periods) >= 2 * MIN_QUALIFIED_PERIODS and tier != TIER_OBSERVATION
            else CONFIDENCE_MEDIUM
        )
        explanation = _text(
            f"Signalen kom inom {NEAR_MISS_BAND} av tröskeln {threshold} i {len(near_periods)} av {len(qualified)} veckor och i {len(near_regimes)} regimer ({', '.join(sorted(near_regimes))}) utan att korsa. Tröskeln, inte marknaden, är den begränsande faktorn.",
            f"The signal came within {NEAR_MISS_BAND} of the threshold {threshold} in {len(near_periods)} of {len(qualified)} weeks and in {len(near_regimes)} regimes ({', '.join(sorted(near_regimes))}) without crossing. The threshold, not the market, is the limiting factor.",
        )
        hypothesis = _parameter_hypothesis(
            agent=agent,
            parameter="entry_threshold",
            direction="decrease",
            reason=explanation,
            evidence_tier=tier,
            periods_supporting=len(near_periods),
            regimes_supporting=len(near_regimes),
        )
    else:
        classification = CLASS_LEGITIMATE_WAITING
        confidence = CONFIDENCE_MEDIUM if len(qualified) >= MIN_QUALIFIED_PERIODS else CONFIDENCE_LOW
        if near_periods:
            explanation = _text(
                f"Nästan-träffar förekom bara i {len(near_periods)} av {len(qualified)} veckor och i regimerna {', '.join(sorted(near_regimes)) or 'inga'}; resten av tiden låg signalen klart under tröskeln. Agenten väntar på sin regim.",
                f"Near misses occurred in only {len(near_periods)} of {len(qualified)} weeks and in regimes {', '.join(sorted(near_regimes)) or 'none'}; the rest of the time the signal was well below the threshold. The agent is waiting for its regime.",
            )
        else:
            explanation = _text(
                f"Signalen nådde som högst {max_score} mot tröskeln {threshold} ({gap} under) utan nästan-träffar i {len(qualified)} veckor; för få regimer eller perioder för att kalla tröskeln felkalibrerad.",
                f"The signal peaked at {max_score} against the threshold {threshold} ({gap} below) with no near misses over {len(qualified)} weeks; too few regimes or periods to call the threshold miscalibrated.",
            )

    # A hypothesis is not safe to hand off while any assessment, regime or
    # evidence-tier prerequisite is still missing.  Do not turn a descriptive
    # multi-period pattern into a runnable experiment just because one metric
    # (such as near-miss frequency) happened to pass.
    if hypothesis is not None and hypothesis.get("kind") == HYPOTHESIS_PARAMETER:
        for evidence_gap in gaps:
            if evidence_gap.get("blocks") in {"assessment", "hypothesis", "hand_off"}:
                blocker = f"evidence_gap:{evidence_gap['code']}"
                if blocker not in hypothesis["blockers"]:
                    hypothesis["blockers"].append(blocker)
        hypothesis["eligible_for_autonomous_validation"] = not hypothesis["blockers"]

    hypothesis_identity_fingerprint = (
        hypothesis.get("hypothesis_identity_fingerprint") if hypothesis else None
    )
    dataset_source = {
        "version": INACTIVITY_ANALYSIS_VERSION,
        "agent_id": str(agent.get("id")),
        "genome_fingerprint": agent.get("genome_fingerprint"),
        "strategy_version_id": (
            str(agent.get("strategy_version_id")) if agent.get("strategy_version_id") else None
        ),
        "window_days": window_days,
        "root_cause_24h": root_code or None,
        "excluded_decisions_other_identity": int(excluded_decisions or 0),
        "cells": to_json_compatible(cells),
    }
    return to_json_compatible(
        {
            "version": INACTIVITY_ANALYSIS_VERSION,
            "agent_id": str(agent.get("id")),
            "agent_number": agent.get("agent_number"),
            "lineage": agent.get("lineage"),
            "window_days": window_days,
            "dataset_fingerprint": canonical_fingerprint(dataset_source),
            "classification": classification,
            "confidence": confidence,
            "explanation": explanation,
            "summary": summary,
            "periods": periods,
            "regimes": regimes,
            "hypothesis": hypothesis,
            "hypothesis_identity_fingerprint": hypothesis_identity_fingerprint,
            "evidence_gaps": gaps,
            "reassessment": reassessment,
            "execution_authority": False,
        }
    )


__all__ = [
    "CLASS_INSUFFICIENT_EVIDENCE",
    "CLASS_LEGITIMATE_WAITING",
    "CLASS_MISCALIBRATED_THRESHOLD",
    "CLASS_STRUCTURAL",
    "CLASS_TECHNICAL_FAULT",
    "CLASS_TRADING",
    "HYPOTHESIS_PARAMETER",
    "HYPOTHESIS_RESEARCH",
    "INACTIVITY_ANALYSIS_VERSION",
    "MIN_DECISIONS_PER_PERIOD",
    "MIN_DECISIONS_TOTAL",
    "MIN_QUALIFIED_PERIODS",
    "analyze_agent_inactivity",
    "evidence_gaps",
]
