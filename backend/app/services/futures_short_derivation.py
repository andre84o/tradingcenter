"""Derived SHORT futures candidates from parked research ideas (B1).

docs/multi-venue-inventory.md, "SHORT-kandidater ur parkerade idéer (B1)".
Research Learning parks every SHORT candidate (``needs_feature`` with
``feature_gap.feature = 'short_side_execution'``, migration 099) because the
spot adapter is long-only. The futures validation (P8c2) can run a SHORT
strategy but requires a stop-loss, and no parked idea has one. This module
derives, from one parked idea with complete rules, a new frozen candidate
that adds only an ATR stop-loss (``atr-entry-risk-v1``) and an optional
take-profit:

* only an explicit ``direction = short`` idea (never ``both`` or
  unspecified, and never a mirrored LONG), with entry and exit rules, no
  missing features and no exit policy the futures engine cannot run;
* the rules, the side and every other genome key are copied unchanged;
* the parked idea stays parked and frozen; the derived candidate is a
  ``manual`` draft without a research source, so no research worker
  validates it on its own. A futures validation of it is the owner's
  decision per run (``validate_futures_candidate.py``).

Nothing here touches PAPER, Risk Guard, permissions or LIVE.
"""
from __future__ import annotations

from copy import deepcopy
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping
from uuid import NAMESPACE_URL, UUID, uuid5

from app.services.futures_research_validation import (
    FuturesValidationRefused,
    futures_strategy_plan,
)
from app.services.knowledge_bank import canonical_fingerprint
from app.services.research_direction import SHORT_SIDE_FEATURE
from app.services.strategy_registry import (
    RESEARCH_ENTRY_RISK_ATR_V1,
    required_timeframes_for_genome,
)

DERIVATION_VERSION = "futures-short-derivation-v1"
# Bounds follow the Research Hub's allow-listed ATR stop
# (research_parameter_overrides.atr_stop_multiple).
ATR_MULTIPLE_BOUNDS = (Decimal("0.5"), Decimal("6"))
TAKE_PROFIT_RR_BOUNDS = (Decimal("0.5"), Decimal("10"))


class ShortDerivationRefused(ValueError):
    def __init__(self, reason_code: str, detail: str = "") -> None:
        self.reason_code = reason_code
        super().__init__(f"{reason_code}: {detail}" if detail else reason_code)


def _rule_spec(candidate: Mapping[str, Any]) -> dict[str, Any]:
    genome = candidate.get("genome") or {}
    spec = genome.get("rule_spec")
    return spec if isinstance(spec, dict) else {}


def parked_short_refusal(candidate: Mapping[str, Any]) -> str | None:
    """Why this candidate cannot be derived, or None when it can."""
    summary = candidate.get("validation_summary") or {}
    gap = summary.get("feature_gap") if isinstance(summary, dict) else None
    if candidate.get("status") != "needs_feature" or not (
        isinstance(gap, dict) and gap.get("feature") == SHORT_SIDE_FEATURE
    ):
        return "not_parked_for_short_side"
    genome = candidate.get("genome") or {}
    if (candidate.get("strategy_type") or genome.get("strategy_type")) != (
        "research_rule_spec_v1"
    ):
        return "strategy_type_not_supported"
    spec = _rule_spec(candidate)
    direction = str(spec.get("direction") or "").strip().lower()
    if direction != "short":
        # "both" and unspecified ideas are never turned into SHORT here.
        return "direction_not_short"
    if [f for f in spec.get("required_features") or [] if str(f).strip()]:
        return "required_features_missing"
    if not spec.get("entry_rules"):
        return "entry_rules_missing"
    if not spec.get("exit_rules"):
        return "exit_rules_missing"
    if genome.get("research_exit_policy"):
        return "futures_exit_policy_not_supported"
    if genome.get("research_entry_risk"):
        # Already has a stop: validate it directly, nothing to derive.
        return "entry_risk_present"
    if not required_timeframes_for_genome(genome):
        return "timeframes_missing"
    return None


def _bounded(value: Any, bounds: tuple[Decimal, Decimal], name: str) -> Decimal:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ShortDerivationRefused(f"{name}_invalid", str(value)) from exc
    if not number.is_finite() or not bounds[0] <= number <= bounds[1]:
        raise ShortDerivationRefused(
            f"{name}_out_of_bounds", f"{value} not in {bounds[0]}..{bounds[1]}"
        )
    return number


def derive_short_futures_candidate(
    candidate: Mapping[str, Any],
    *,
    atr_multiple: Any = "2",
    take_profit_rr: Any | None = "2",
    atr_timeframe_minutes: int | None = None,
) -> dict[str, Any]:
    """The derived candidate's fields for
    ``create_manual_research_candidate``; refuses an ineligible idea."""
    refusal = parked_short_refusal(candidate)
    if refusal is not None:
        raise ShortDerivationRefused(refusal, str(candidate.get("id")))
    genome = deepcopy(candidate.get("genome") or {})
    timeframes = sorted(required_timeframes_for_genome(genome))
    timeframe = timeframes[0] if atr_timeframe_minutes is None else atr_timeframe_minutes
    if timeframe not in timeframes:
        raise ShortDerivationRefused(
            "atr_timeframe_not_in_strategy", f"{timeframe} not in {timeframes}"
        )
    multiple = _bounded(atr_multiple, ATR_MULTIPLE_BOUNDS, "atr_multiple")
    reward = (
        None if take_profit_rr is None
        else _bounded(take_profit_rr, TAKE_PROFIT_RR_BOUNDS, "take_profit_rr")
    )
    entry_risk = {
        "policy_version": RESEARCH_ENTRY_RISK_ATR_V1,
        "atr_timeframe_minutes": int(timeframe),
        "atr_multiple": str(multiple),
        "take_profit_rr": None if reward is None else str(reward),
    }
    genome["research_entry_risk"] = entry_risk
    base_id = str(candidate["id"])
    fingerprint = canonical_fingerprint({
        "derivation_version": DERIVATION_VERSION,
        "base_candidate_id": base_id,
        "base_genome_fingerprint": canonical_fingerprint(candidate.get("genome") or {}),
        "research_entry_risk": entry_risk,
    })
    derived = {
        "id": uuid5(NAMESPACE_URL, "tradingcenter:futures-short-derivation:" + fingerprint),
        "genome": genome,
        "strategy_type": "research_rule_spec_v1",
    }
    try:
        # The futures validation must accept it, or nothing is stored.
        plan = futures_strategy_plan(derived)
    except FuturesValidationRefused as exc:
        raise ShortDerivationRefused(exc.reason_code, str(exc)) from exc
    stop = f"ATR-stop {multiple}x{timeframe}m" + (
        "" if reward is None else f", TP {reward}R"
    )
    evidence = {
        "manual_design_fingerprint": fingerprint,
        "provenance": {
            "futures_short_derivation": {
                "version": DERIVATION_VERSION,
                "base_candidate_id": base_id,
                "base_title": candidate.get("title"),
                "base_research_source_id": (
                    None if candidate.get("research_source_id") is None
                    else str(candidate["research_source_id"])
                ),
                "added": {"research_entry_risk": entry_risk},
                "unchanged": "rule_spec and every other genome key",
                "market": "okx:FUTURES",
                "authority": {"paper": False, "promotion": False, "live": False},
            }
        },
    }
    hypothesis = deepcopy(candidate.get("hypothesis") or {})
    return {
        "candidate_id": UUID(str(derived["id"])),
        "design_fingerprint": fingerprint,
        "title": f"{candidate.get('title') or 'SHORT idea'} [SHORT futures, {stop}]",
        "strategy_type": "research_rule_spec_v1",
        "lineage": str(candidate.get("lineage") or "futures-short"),
        "hypothesis": hypothesis,
        "evidence": evidence,
        "genome": genome,
        "plan_side": plan["side"].value,
    }
