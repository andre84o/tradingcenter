"""Economic case for Strategy Advisor hypotheses.

TradingCenter's objective is long-term risk-adjusted net profit with as
few and as small losses, drawdowns and loss days as possible. Every
improvement the advisor proposes must therefore answer, from existing
evidence:

* which economic problem limits this agent (entries, exits, fees and
  slippage, parameters, regime, missed profitable opportunities), or
  whether there is none (a profitable agent, or an inactive agent whose
  missed trades would have lost money, should keep doing what it does);
* why the proposed change addresses that problem and what net effect it is
  expected to have;
* which evidence exists now, and which proof the existing validation chain
  requires before anything reaches PAPER.

Sources are reused, not rebuilt: the advisor's closed-outcome profile and
profitability findings (with their statistical tiers), the round-trip cost
break-even move, ``decision_forward_outcomes`` labelled by the learning
worker, and the agent's own effective stop and take-profit (runtime defaults
for legacy genomes). This module is descriptive and has no authority: it
never changes a genome, threshold, Risk Guard, PAPER or LIVE state.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from app.services.agent_advisor_statistics import (
    TIER_DETERMINISTIC,
    TIER_INDICATIVE,
    TIER_OBSERVATION,
    TIER_SUPPORTED,
    mean_test,
)
from app.services.knowledge_bank import to_json_compatible
from app.services.legacy_genome import effective_runtime_genome


ECONOMIC_CASE_VERSION = "agent-economic-case-v1"
ECONOMIC_OBJECTIVE = "long_term_risk_adjusted_net_profit"

STATUS_LOSING = "losing"
STATUS_PROFITABLE = "profitable"
STATUS_INACTIVE = "inactive"
STATUS_INSUFFICIENT = "insufficient_evidence"

PROBLEM_FLOW_FAULT = "flow_fault"
PROBLEM_FEES = "fees_and_slippage"
PROBLEM_BAD_ENTRIES = "bad_entries"
PROBLEM_BAD_EXITS = "bad_exits"
PROBLEM_STOPS = "stop_losses_dominate"
PROBLEM_REGIME = "regime_mismatch"
PROBLEM_NO_EDGE = "signal_adds_no_value"
PROBLEM_AI_COST = "ai_cost_exceeds_profit"
PROBLEM_LOSING_UNEXPLAINED = "losing_unexplained"
PROBLEM_MISSED_PROFIT = "missed_profitable_opportunities"
PROBLEM_NO_OPPORTUNITY = "no_profitable_opportunities"
PROBLEM_MISSED_UNKNOWN = "missed_opportunity_value_unknown"
PROBLEM_UNREACHABLE = "signal_cannot_reach_threshold"
PROBLEM_NONE = "none_profitable"
PROBLEM_UNKNOWN = "unknown_insufficient_evidence"

VERDICT_PROFITABLE = "profitable"
VERDICT_UNPROFITABLE = "unprofitable"
VERDICT_UNKNOWN = "unknown"

KIND_NEAR_MISS = "near_miss"
KIND_COLD_NORMALIZATION = "normalization_v2_candidate"
KIND_REJECTED_LOW_CONFIDENCE = "rejected_low_confidence"

# Minimum number of closed trades before outcome economics name a problem
# (same floor as the advisor's profitability rules).
MIN_OUTCOMES = 5
FORWARD_HORIZON_BY_STYLE = {"day": 240, "swing": 1440}
DEFAULT_FORWARD_HORIZON = 240

# Profitability finding code -> economic problem, in priority order.
_FINDING_PROBLEMS: tuple[tuple[str, str], ...] = (
    ("ai_cost_exceeds_profit", PROBLEM_AI_COST),
    ("friction_destroys_edge", PROBLEM_FEES),
    ("entries_without_opportunity", PROBLEM_BAD_ENTRIES),
    ("profit_giveback", PROBLEM_BAD_EXITS),
    ("max_hold_exits_losing", PROBLEM_BAD_EXITS),
    ("stop_loss_dominates", PROBLEM_STOPS),
    ("regime_concentrated_losses", PROBLEM_REGIME),
    ("underperforms_holding", PROBLEM_NO_EDGE),
    ("high_friction_drag", PROBLEM_FEES),
)
_TIER_RANK = {TIER_OBSERVATION: 0, TIER_INDICATIVE: 1, TIER_SUPPORTED: 2, TIER_DETERMINISTIC: 3}

# Changes that create more trades. They are only an improvement when the
# trades they would add are shown to be profitable net of costs; inactivity
# alone is never a reason to trade.
ACTIVITY_INCREASING = {
    ("entry_threshold", "decrease"): KIND_NEAR_MISS,
    ("score_normalization_policy", "active-contributors-v2"): KIND_NEAR_MISS,
    ("min_confidence", "decrease"): KIND_REJECTED_LOW_CONFIDENCE,
}

# What the existing chain must show before a change counts as better.
REQUIRED_PROOF = (
    "purged_walk_forward_discovery_and_holdout",
    "child_beats_parent_mean_return_on_every_symbol",
    "child_drawdown_adjusted_return_not_worse_than_parent",
    "child_loss_window_share_not_worse_than_parent",
    "positive_mean_return_and_beats_buy_and_hold_and_sma",
    "worst_drawdown_within_research_limit",
    "minimum_windows_and_trades",
    "no_regime_with_negative_paired_delta",
    "evidence_policy_supported",
    "paper_shadow_and_promotion_gate_economic_criteria",
)

_TEXT = {
    PROBLEM_FLOW_FAULT: ("Flödet är trasigt; inga ekonomiska slutsatser förrän det fungerar.",
                         "The flow is broken; no economic conclusion until it works."),
    PROBLEM_FEES: ("Avgifter och slippage äter upp bruttovinsten.",
                   "Fees and slippage consume the gross edge."),
    PROBLEM_BAD_ENTRIES: ("Förlusterna kommer från entries som aldrig fick ett lönsamt prisutslag.",
                          "Losses come from entries that never moved far enough to cover costs."),
    PROBLEM_BAD_EXITS: ("Affärer som var i vinst lämnar tillbaka vinsten innan exit.",
                        "Trades that were in profit give the profit back before exit."),
    PROBLEM_STOPS: ("Stop-loss står för huvuddelen av förlusterna.",
                    "Stop losses account for most of the losses."),
    PROBLEM_REGIME: ("Förlusterna är koncentrerade till en marknadsregim.",
                     "Losses are concentrated in one market regime."),
    PROBLEM_NO_EDGE: ("Strategin presterar sämre än att bara hålla tillgången.",
                      "The strategy underperforms simply holding the asset."),
    PROBLEM_AI_COST: ("AI-kostnaden per affär överstiger vinsten.",
                      "AI cost per trade exceeds the profit."),
    PROBLEM_LOSING_UNEXPLAINED: ("Agenten förlorar pengar men ingen enskild orsak är ännu belagd.",
                                 "The agent loses money but no single cause is established yet."),
    PROBLEM_MISSED_PROFIT: ("Agenten avstår från affärer som efter kostnader hade varit lönsamma.",
                            "The agent passes on trades that would have been profitable after costs."),
    PROBLEM_NO_OPPORTUNITY: ("De affärer agenten avstod från hade förlorat pengar efter kostnader. Att inte handla är rätt beslut.",
                             "The trades the agent passed on would have lost money after costs. Not trading is the right decision."),
    PROBLEM_MISSED_UNKNOWN: ("Det är ännu inte belagt om de affärer agenten avstår från hade varit lönsamma.",
                             "It is not yet established whether the trades the agent passes on would have been profitable."),
    PROBLEM_UNREACHABLE: ("Signalen når aldrig tröskeln; frågan är signalens struktur, inte priset.",
                          "The signal never reaches the threshold; the issue is signal structure, not price."),
    PROBLEM_NONE: ("Agenten är lönsam. Förändringar är frivilliga och måste slå nuvarande strategi riskjusterat.",
                   "The agent is profitable. Changes are optional and must beat the current strategy risk-adjusted."),
    PROBLEM_UNKNOWN: ("För lite evidens för att peka ut ett ekonomiskt problem.",
                      "Too little evidence to name an economic problem."),
}


def _d(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _text(code: str) -> dict[str, str]:
    sv, en = _TEXT.get(code, (code, code))
    return {"sv": sv, "en": en}


def forward_horizon_for(genome: dict[str, Any]) -> int:
    return FORWARD_HORIZON_BY_STYLE.get(str((genome or {}).get("trading_style") or ""), DEFAULT_FORWARD_HORIZON)


def conservative_trade_value_pct(
    *,
    forward_return_pct: Any,
    mfe_pct: Any,
    mae_pct: Any,
    stop_loss_pct: Decimal,
    take_profit_rr: Decimal,
    break_even_pct: Decimal,
) -> Decimal | None:
    """Net value of a long entry at the decision price, conservatively.

    If the adverse move reached the agent's stop, the trade is counted as
    stopped even when the target was also reached (order unknown → assume
    the worse outcome). If only the target was reached it is counted at the
    target. Otherwise the horizon return is used. The round-trip cost
    (fees + slippage break-even move) is always subtracted.
    """

    forward = _d(forward_return_pct)
    mfe = _d(mfe_pct)
    mae = _d(mae_pct)
    if forward is None or mfe is None or mae is None:
        return None
    stop = stop_loss_pct * Decimal("100")
    target = stop * take_profit_rr
    if stop > 0 and mae >= stop:
        gross = -stop
    elif target > 0 and mfe >= target:
        gross = target
    else:
        gross = forward
    return gross - break_even_pct


def missed_opportunity_evidence(
    *,
    rows: list[dict[str, Any]],
    genome: dict[str, Any],
    break_even_pct: Decimal,
    kind: str,
    window_weeks: Decimal | None = None,
) -> dict[str, Any]:
    """Would the trades the agent passed on have made money after costs?"""

    effective, _ = effective_runtime_genome(genome or {})
    stop = _d(effective.get("stop_loss_pct")) or Decimal("0.02")
    rr = _d(effective.get("take_profit_rr")) or Decimal("2")
    horizon = forward_horizon_for(effective)
    values = [
        value
        for row in rows
        if str(row.get("kind")) == kind
        and int(row.get("horizon_minutes") or 0) == horizon
        and (value := conservative_trade_value_pct(
            forward_return_pct=row.get("forward_return_pct"),
            mfe_pct=row.get("mfe_pct"),
            mae_pct=row.get("mae_pct"),
            stop_loss_pct=stop,
            take_profit_rr=rr,
            break_even_pct=break_even_pct,
        )) is not None
    ]
    test = mean_test(values)
    mean = _d(test.get("mean"))
    tier = str(test.get("tier") or TIER_OBSERVATION)
    if mean is not None and tier != TIER_OBSERVATION:
        verdict = VERDICT_PROFITABLE if mean > 0 else VERDICT_UNPROFITABLE
    else:
        verdict = VERDICT_UNKNOWN
    per_week = (
        Decimal(len(values)) / window_weeks
        if window_weeks and window_weeks > 0 else None
    )
    return to_json_compatible({
        "kind": kind,
        "horizon_minutes": horizon,
        "n": len(values),
        "mean_net_value_pct": mean,
        "profitable_share": (
            Decimal(sum(1 for value in values if value > 0)) / Decimal(len(values))
            if values else None
        ),
        "test": test,
        "verdict": verdict,
        "trades_per_week": per_week,
        "expected_net_pct_per_week": (
            mean * per_week if mean is not None and per_week is not None else None
        ),
        "assumptions": {
            "stop_loss_pct": stop,
            "take_profit_rr": rr,
            "round_trip_cost_pct": break_even_pct,
            "stop_wins_ties": True,
            "method": "stop_or_target_else_horizon_return_minus_round_trip_cost",
        },
    })


def _strongest_problem(findings: list[dict[str, Any]]) -> tuple[str | None, dict[str, Any] | None]:
    by_code = {finding.get("code"): finding for finding in findings}
    best: tuple[int, int, str, dict[str, Any]] | None = None
    for order, (code, problem) in enumerate(_FINDING_PROBLEMS):
        finding = by_code.get(code)
        if not finding:
            continue
        rank = _TIER_RANK.get(str(finding.get("evidence_tier") or TIER_OBSERVATION), 0)
        key = (-rank, order, problem, finding)
        if best is None or key[:2] < best[:2]:
            best = key
    if best is None:
        return None, None
    return best[2], best[3]


def build_agent_economic_case(
    *,
    agent: dict[str, Any],
    profile: dict[str, Any] | None,
    profit_findings: list[dict[str, Any]],
    root_cause: dict[str, Any] | None,
    inactivity: dict[str, Any] | None,
    missed_rows: list[dict[str, Any]] | None,
    cold_normalization: dict[str, Any] | None = None,
    break_even_pct: Decimal,
    window_days: int,
) -> dict[str, Any]:
    genome = agent.get("genome") if isinstance(agent.get("genome"), dict) else {}
    profile = profile or {}
    n = int(profile.get("n") or 0)
    net = _d(profile.get("net_pnl_usd")) or Decimal("0")
    friction = _d(profile.get("friction_usd")) or Decimal("0")
    gross = _d(profile.get("gross_pnl_before_friction_usd"))
    weeks = Decimal(max(1, int(window_days or 0))) / Decimal(7) if window_days else None
    missed: dict[str, Any] = {}
    if missed_rows is not None:
        for kind in (KIND_NEAR_MISS, KIND_REJECTED_LOW_CONFIDENCE):
            missed[kind] = missed_opportunity_evidence(
                rows=missed_rows, genome=genome, break_even_pct=break_even_pct,
                kind=kind, window_weeks=weeks,
            )
    if cold_normalization is not None:
        supported = cold_normalization.get("status") == "profitable_candidate"
        rejected = cold_normalization.get("status") == "no_profitable_evidence"
        missed[KIND_COLD_NORMALIZATION] = {
            "kind": KIND_COLD_NORMALIZATION,
            "verdict": (
                VERDICT_PROFITABLE if supported
                else VERDICT_UNPROFITABLE if rejected
                else VERDICT_UNKNOWN
            ),
            "mean_net_value_pct": cold_normalization.get("mean_net_pct"),
            "test": cold_normalization.get("test"),
            "n": cold_normalization.get("non_overlapping_samples"),
            "trades_per_week": None,
            "expected_net_pct_per_week": None,
            "prospective_evidence": cold_normalization,
        }
    classification = str((inactivity or {}).get("classification") or "")
    finding_problem, finding = _strongest_problem(profit_findings)

    if classification == "technical_fault" or str((root_cause or {}).get("classification") or "") in {
        "technically_broken", "not_evaluated", "colony_not_deciding",
    }:
        status, problem = (STATUS_LOSING if n >= MIN_OUTCOMES and net < 0 else STATUS_INACTIVE), PROBLEM_FLOW_FAULT
    elif n >= MIN_OUTCOMES and net < 0:
        status, problem = STATUS_LOSING, finding_problem or PROBLEM_LOSING_UNEXPLAINED
    elif n >= MIN_OUTCOMES:
        status, problem = STATUS_PROFITABLE, PROBLEM_NONE
    elif classification == "structural":
        status, problem = STATUS_INACTIVE, PROBLEM_UNREACHABLE
    elif missed:
        near = missed.get(KIND_NEAR_MISS) or {}
        low_conf = missed.get(KIND_REJECTED_LOW_CONFIDENCE) or {}
        verdicts = {
            near.get("verdict"), low_conf.get("verdict"),
            (missed.get(KIND_COLD_NORMALIZATION) or {}).get("verdict"),
        }
        status = STATUS_INACTIVE
        if VERDICT_PROFITABLE in verdicts:
            problem = PROBLEM_MISSED_PROFIT
        elif VERDICT_UNPROFITABLE in verdicts:
            problem = PROBLEM_NO_OPPORTUNITY
        else:
            problem = PROBLEM_MISSED_UNKNOWN
    else:
        status, problem = STATUS_INSUFFICIENT, PROBLEM_UNKNOWN

    return to_json_compatible({
        "version": ECONOMIC_CASE_VERSION,
        "objective": ECONOMIC_OBJECTIVE,
        "status": status,
        "problem": problem,
        "problem_text": _text(problem),
        "problem_finding": (
            {"code": finding.get("code"), "evidence_tier": finding.get("evidence_tier"),
             "domain": finding.get("problem_domain")}
            if finding and problem == finding_problem else None
        ),
        # Every established loss cause, so a change can be tied to the cause
        # in its own domain rather than only to the strongest one.
        "loss_causes": [
            {
                "code": item.get("code"),
                "problem": dict(_FINDING_PROBLEMS).get(str(item.get("code"))),
                "domain": item.get("problem_domain"),
                "evidence_tier": item.get("evidence_tier"),
            }
            for item in profit_findings
            if dict(_FINDING_PROBLEMS).get(str(item.get("code")))
        ],
        "metrics": {
            "closed_trades": n,
            "net_pnl_usd": net if n else None,
            "gross_pnl_before_costs_usd": gross if n else None,
            "costs_usd": friction if n else None,
            "expected_net_value_per_trade_usd": (net / Decimal(n)) if n else None,
            "mean_net_return_pct": profile.get("mean_net_return_pct"),
            "return_test": profile.get("return_test"),
            "win_rate_pct": profile.get("win_rate_pct"),
            "losses": profile.get("losses"),
            "losses_without_opportunity": profile.get("losses_without_opportunity"),
            "losses_after_giveback": profile.get("losses_after_giveback"),
            "economic_pnl_after_ai_cost_usd": profile.get("economic_pnl_after_ai_cost_usd"),
            "round_trip_cost_pct": break_even_pct,
        },
        "missed_opportunities": missed or None,
        "principles": [
            "never_raise_risk_to_recover_losses",
            "never_lower_safety_requirements_to_create_trades",
            "inactivity_is_not_a_reason_to_trade",
            "more_trades_or_higher_win_rate_is_not_by_itself_better",
            "higher_return_with_disproportionate_risk_is_not_better",
        ],
        "authority": {"genome_mutation": False, "risk_guard_mutation": False, "paper_live_mutation": False},
    })


def economic_rationale(
    *,
    case: dict[str, Any],
    parameter: str | None,
    direction: str | None,
    domain: str | None = None,
    evidence_tier: str | None = None,
    missed_kind_override: str | None = None,
) -> dict[str, Any]:
    """Why this change, what it should do, and what blocks it economically."""

    problem = str(case.get("problem") or PROBLEM_UNKNOWN)
    status = str(case.get("status") or STATUS_INSUFFICIENT)
    blockers: list[str] = []
    missed_kind = missed_kind_override or ACTIVITY_INCREASING.get((str(parameter or ""), str(direction or "")))
    expected: dict[str, Any] = {}
    mechanism: dict[str, str]
    priority = Decimal("0")

    if problem == PROBLEM_FLOW_FAULT:
        blockers.append("no_economic_case:flow_fault")
        mechanism = {"sv": "Ingen strategiändring förrän flödet fungerar.",
                     "en": "No strategy change until the flow works."}
    elif missed_kind is not None:
        evidence = (case.get("missed_opportunities") or {}).get(missed_kind) or {}
        verdict = evidence.get("verdict") or VERDICT_UNKNOWN
        if status == STATUS_LOSING:
            # A losing agent must first improve existing entries or exits,
            # not compensate for losses by trading more often.
            blockers.append("no_economic_case:losing_agent_needs_better_trades_not_more")
        # Even a profitable agent may not admit additional trades unless
        # those specific missed trades have a positive net counterfactual.
        # Profit on its existing trades proves nothing about the new ones.
        if verdict == VERDICT_UNPROFITABLE:
            blockers.append("no_economic_case:missed_trades_unprofitable_abstaining_is_correct")
        elif verdict != VERDICT_PROFITABLE:
            blockers.append("no_economic_case:missed_trades_not_shown_profitable")
        mean = _d(evidence.get("mean_net_value_pct"))
        per_week = _d(evidence.get("expected_net_pct_per_week"))
        expected = {
            "kind": "net_value_of_added_trades",
            "mean_net_value_per_added_trade_pct": mean,
            "added_trades_per_week": evidence.get("trades_per_week"),
            "expected_net_pct_per_week": per_week,
            "basis": evidence.get("kind"),
            "evidence_tier": (evidence.get("test") or {}).get("tier"),
        }
        priority = per_week if per_week is not None and per_week > 0 and not blockers else Decimal("0")
        mechanism = {
            "sv": "Ändringen släpper igenom affärer som i dag avstås. Den är bara en förbättring om just de affärerna är lönsamma efter kostnader.",
            "en": "The change admits trades that are passed on today. It is only an improvement if exactly those trades are profitable after costs.",
        }
    elif status == STATUS_LOSING:
        # The change must target an established loss cause in its own domain
        # (at least indicative), not just any parameter of a losing agent.
        causes = [
            cause for cause in case.get("loss_causes") or []
            if (domain is None or cause.get("domain") == domain)
            and _TIER_RANK.get(str(cause.get("evidence_tier") or TIER_OBSERVATION), 0) >= _TIER_RANK[TIER_INDICATIVE]
        ]
        cause = causes[0] if causes else None
        if cause is None:
            blockers.append(f"no_economic_case:no_established_loss_cause_in_{domain or 'any'}_domain")
        else:
            problem = str(cause.get("problem") or problem)
        net = _d((case.get("metrics") or {}).get("net_pnl_usd")) or Decimal("0")
        expected = {
            "kind": "reduce_net_loss",
            "net_loss_addressed_usd": -net if net < 0 else Decimal("0"),
            "basis": problem,
            "loss_cause": cause,
        }
        priority = -net if net < 0 and cause is not None else Decimal("0")
        mechanism = _text(problem)
    elif status == STATUS_PROFITABLE:
        expected = {"kind": "improve_risk_adjusted_net_profit", "basis": PROBLEM_NONE}
        mechanism = _text(PROBLEM_NONE)
    else:
        blockers.append("no_economic_case:" + problem)
        mechanism = _text(problem)

    if evidence_tier == TIER_OBSERVATION:
        blockers.append("no_economic_case:observation_only")

    return to_json_compatible({
        "version": ECONOMIC_CASE_VERSION,
        "objective": ECONOMIC_OBJECTIVE,
        "agent_status": status,
        "problem": problem,
        "why": _text(problem),
        "mechanism": mechanism,
        "expected_effect": expected,
        "required_proof": list(REQUIRED_PROOF),
        "eligible": not blockers,
        "blockers": blockers,
        "abstain_is_correct": (
            problem == PROBLEM_NO_OPPORTUNITY
            or (
                missed_kind is not None
                and ((case.get("missed_opportunities") or {}).get(missed_kind) or {}).get("verdict")
                    == VERDICT_UNPROFITABLE
            )
        ),
        "priority_score": priority,
        "priority_unit": "expected_net_pct_per_week" if missed_kind else "net_loss_usd_addressed",
    })


__all__ = [
    "ACTIVITY_INCREASING",
    "ECONOMIC_CASE_VERSION",
    "ECONOMIC_OBJECTIVE",
    "KIND_NEAR_MISS",
    "KIND_COLD_NORMALIZATION",
    "KIND_REJECTED_LOW_CONFIDENCE",
    "PROBLEM_MISSED_PROFIT",
    "PROBLEM_NO_OPPORTUNITY",
    "REQUIRED_PROOF",
    "build_agent_economic_case",
    "conservative_trade_value_pct",
    "economic_rationale",
    "forward_horizon_for",
    "missed_opportunity_evidence",
]
