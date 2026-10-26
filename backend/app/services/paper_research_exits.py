"""PAPER execution of research-validated exits for rule-spec Champions.

Decision 2026-10-20: PAPER runs trend-following v3's validated exits. The
entry stop reuses the replay plan (``build_research_entry_risk_plan``) on
the colony's point-in-time quant snapshots, so PAPER and replay compute the
same ATR stop from the same ``atr_14`` field. Only ``research_rule_spec_v1``
genomes are eligible; anything else carrying the fields fails closed.

Owner decision 2026-10-26: PAPER also runs a validated ``partial_exit``
(scale-out) next to the ATR trail, behind
``PAPER_RESEARCH_PARTIAL_EXIT_ENABLED`` (off by default; off = refused as
before). The trigger price is fixed at the BUY, entry + trigger_r × R with
R = entry − initial stop (replay's ``_new_research_exit_v2_state``), and
stored on the position (migration 115) because the trail later overwrites
the initial stop. The protective exit sells ``fraction`` of the position
once, on the live bid at or above that price, like a take-profit
(``paper_protective_execution``).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.services.backtest_analysis import build_research_entry_risk_plan
from app.services.strategy_registry import (
    RESEARCH_EXIT_POLICY_V2,
    RESEARCH_RULE_SPEC_V1,
    required_timeframes_for_genome,
    research_entry_risk_for_genome,
    research_exit_policy_for_genome,
)

PAPER_RESEARCH_ENTRY_RISK_VERSION = "paper-research-entry-risk-v1"
# v2 (2026-10-24, operator decision): also runs an ``activation_r`` trail,
# which starts only once the high is that many R above the entry.
PAPER_RESEARCH_ATR_TRAIL_VERSION = "paper-research-atr-trail-v2"
RESEARCH_ATR_TRAILING_STOP_EXIT = "research_atr_trailing_stop_exit"
PAPER_RESEARCH_PARTIAL_EXIT_VERSION = "paper-research-partial-exit-v1"
RESEARCH_PARTIAL_EXIT = "research_partial_exit"
# Genome fields whose validated semantics PAPER reproduces for a rule-spec
# Champion. Such a Champion never adds to an open position (replay enters
# only when flat).
PAPER_RESEARCH_EXIT_FIELDS = (
    "research_entry_risk",
    "research_exit_policy",
    "research_max_hold_minutes",
)


def uses_research_entry_risk(genome: dict[str, Any]) -> bool:
    return isinstance(genome, dict) and (
        genome.get("research_entry_risk") is not None
    )


def is_rule_spec_genome(genome: dict[str, Any]) -> bool:
    return (
        str((genome or {}).get("strategy_type") or "")
        == RESEARCH_RULE_SPEC_V1.strategy_type
    )


def partial_exit_enabled_setting() -> bool:
    """``PAPER_RESEARCH_PARTIAL_EXIT_ENABLED``; unreadable settings = off."""
    try:
        from app.config import get_settings

        return bool(
            getattr(get_settings(), "paper_research_partial_exit_enabled", False)
        )
    except Exception:  # noqa: BLE001 - fail closed
        return False


def paper_entry_risk_plan(
    *,
    genome: dict[str, Any],
    price: Decimal,
    snapshots: dict[Any, Any],
    partial_exit_enabled: bool | None = None,
) -> dict[str, Any] | None:
    """The ATR entry plan for a BUY, or None when the genome has none.

    ``snapshots`` are the symbol's quant snapshots keyed by timeframe (the
    colony's ``quant_context[symbol]``). A plan that cannot be built is
    returned unapproved with its reason; Risk Guard then rejects the entry.
    With PAPER partial exits enabled and a supported ``partial_exit`` the
    plan carries it (``partial_exit``), so the fill stores its trigger.
    """
    if not uses_research_entry_risk(genome):
        return None
    if not is_rule_spec_genome(genome):
        return {
            "approved": False,
            "reason": "research_entry_risk_not_paper_supported",
            "version": PAPER_RESEARCH_ENTRY_RISK_VERSION,
        }
    try:
        policy = research_entry_risk_for_genome(genome)
        if policy["policy_version"] != "atr-entry-risk-v1":
            return {
                "approved": False,
                "reason": "research_structure_stop_not_paper_supported",
                "version": PAPER_RESEARCH_ENTRY_RISK_VERSION,
            }
        plan = build_research_entry_risk_plan(policy)
    except ValueError:
        return {
            "approved": False,
            "reason": "invalid_research_entry_risk",
            "version": PAPER_RESEARCH_ENTRY_RISK_VERSION,
        }
    result = plan(
        {
            "price": price,
            "snapshots": snapshots if isinstance(snapshots, dict) else {},
        }
    )
    out = {**result, "version": PAPER_RESEARCH_ENTRY_RISK_VERSION}
    try:
        partial = paper_partial_exit(genome, enabled=partial_exit_enabled)
    except ValueError:
        # Activation refuses such a genome; never scale out unvalidated.
        partial = None
    if partial is not None:
        out["partial_exit"] = {
            "version": partial["version"],
            "trigger_r": str(partial["trigger_r"]),
            "fraction": str(partial["fraction"]),
        }
    return out


def uses_research_exits(genome: dict[str, Any]) -> bool:
    """A rule-spec genome PAPER runs with its validated exit semantics."""
    return is_rule_spec_genome(genome) and any(
        (genome or {}).get(field) is not None
        for field in PAPER_RESEARCH_EXIT_FIELDS
    )


def paper_atr_trail(
    genome: dict[str, Any],
    *,
    partial_exit_enabled: bool | None = None,
) -> dict[str, Any] | None:
    """The ATR chandelier trail PAPER runs for a genome, or None.

    PAPER supports exactly one research exit policy shape: a
    ``research-exit-policy-v2`` with only ``atr_trail`` (trend-following
    v3), optionally with ``activation_r`` (since 2026-10-24, e.g.
    multi-factor 4h A): the trail starts once the high water is
    ``activation_r`` R above the entry, R = entry − initial stop, exactly as
    replay (``backtest._update_research_exit_state``). With PAPER partial
    exits enabled (default: the setting) it may also carry ``partial_exit``
    (multi-factor 4h A partial), returned as ``partial_exit``. Everything
    else raises ValueError, so activation refuses it instead of trading
    other exits than were validated.
    """
    if (genome or {}).get("research_exit_policy") is None:
        return None
    if not is_rule_spec_genome(genome):
        raise ValueError("research_exit_policy_not_paper_supported")
    policy = research_exit_policy_for_genome(genome)
    if policy.get("policy_version") != RESEARCH_EXIT_POLICY_V2:
        raise ValueError("research_exit_policy_version_not_paper_supported")
    if partial_exit_enabled is None:
        partial_exit_enabled = partial_exit_enabled_setting()
    supported = {"policy_version", "atr_trail"}
    if partial_exit_enabled:
        supported.add("partial_exit")
    unsupported = sorted(
        key
        for key in policy
        if key not in supported
    )
    if unsupported:
        raise ValueError(
            "research_exit_policy_not_paper_supported:" + ",".join(unsupported)
        )
    trail = policy.get("atr_trail")
    if not isinstance(trail, dict):
        raise ValueError("research_exit_policy_not_paper_supported:no_atr_trail")
    activation_r = trail.get("activation_r")
    if activation_r is not None:
        activation_r = Decimal(str(activation_r))
        if activation_r <= 0:
            raise ValueError("research_exit_policy_not_paper_supported:activation_r")
    timeframes = required_timeframes_for_genome(genome)
    if not timeframes:
        raise ValueError("research_exit_policy_not_paper_supported:no_base")
    partial = policy.get("partial_exit")
    return {
        "version": PAPER_RESEARCH_ATR_TRAIL_VERSION,
        "atr_multiple": Decimal(str(trail["atr_multiple"])),
        "atr_timeframe": int(trail["atr_timeframe"]),
        "activation_r": activation_r,
        # Replay walks the strategy's base candles: the lowest timeframe.
        "base_interval_minutes": min(timeframes),
        "partial_exit": (
            {
                "version": PAPER_RESEARCH_PARTIAL_EXIT_VERSION,
                "trigger_r": Decimal(str(partial["trigger_r"])),
                "fraction": Decimal(str(partial["fraction"])),
            }
            if partial is not None
            else None
        ),
    }


def paper_partial_exit(
    genome: dict[str, Any],
    *,
    enabled: bool | None = None,
) -> dict[str, Any] | None:
    """The scale-out PAPER runs for a genome (``trigger_r``, ``fraction``),
    or None without one. Raises ValueError like ``paper_atr_trail`` when
    PAPER cannot run the genome's exit policy (also: partial exits off)."""
    trail = paper_atr_trail(genome, partial_exit_enabled=enabled)
    return None if trail is None else trail["partial_exit"]


def partial_exit_trigger_price(
    *,
    entry_price: Any,
    initial_stop: Any,
    trigger_r: Any,
) -> Decimal | None:
    """entry + trigger_r × R, R = entry − initial stop (replay's r_unit);
    None without a valid R, as replay then never scales out."""
    try:
        entry = Decimal(str(entry_price))
        stop = Decimal(str(initial_stop))
        r = Decimal(str(trigger_r))
    except (ArithmeticError, TypeError, ValueError):
        return None
    if not (Decimal("0") < stop < entry) or r <= 0:
        return None
    return entry + r * (entry - stop)


def research_trail_active(
    *,
    activation_r: Decimal | None,
    stop_source: str | None,
    entry_price: Any,
    initial_stop: Decimal | None,
    high_water: Decimal,
) -> bool:
    """Whether the ATR trail may move the stop (replay's rule).

    Without ``activation_r`` it always may. With it, once the trail has run
    (``stop_source == 'atr_trail'``) it stays active; before that the stored
    stop is still the initial one, so R = entry − that stop, and the trail
    starts when ``high_water >= entry + activation_r × R``. Without a valid
    R (no entry, no stop, stop at or above entry) it never starts.
    """
    if activation_r is None:
        return True
    if stop_source == "atr_trail":
        return True
    try:
        entry = Decimal(str(entry_price))
    except (ArithmeticError, TypeError, ValueError):
        return False
    if initial_stop is None or not (Decimal("0") < initial_stop < entry):
        return False
    return high_water >= entry + activation_r * (entry - initial_stop)
