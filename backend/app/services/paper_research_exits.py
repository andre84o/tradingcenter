"""PAPER execution of research-validated exits for rule-spec Champions.

Decision 2026-10-20: PAPER runs trend-following v3's validated exits. The
entry stop reuses the replay plan (``build_research_entry_risk_plan``) on
the colony's point-in-time quant snapshots, so PAPER and replay compute the
same ATR stop from the same ``atr_14`` field. Only ``research_rule_spec_v1``
genomes are eligible; anything else carrying the fields fails closed.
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
PAPER_RESEARCH_ATR_TRAIL_VERSION = "paper-research-atr-trail-v1"
RESEARCH_ATR_TRAILING_STOP_EXIT = "research_atr_trailing_stop_exit"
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


def paper_entry_risk_plan(
    *,
    genome: dict[str, Any],
    price: Decimal,
    snapshots: dict[Any, Any],
) -> dict[str, Any] | None:
    """The ATR entry plan for a BUY, or None when the genome has none.

    ``snapshots`` are the symbol's quant snapshots keyed by timeframe (the
    colony's ``quant_context[symbol]``). A plan that cannot be built is
    returned unapproved with its reason; Risk Guard then rejects the entry.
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
    return {**result, "version": PAPER_RESEARCH_ENTRY_RISK_VERSION}


def uses_research_exits(genome: dict[str, Any]) -> bool:
    """A rule-spec genome PAPER runs with its validated exit semantics."""
    return is_rule_spec_genome(genome) and any(
        (genome or {}).get(field) is not None
        for field in PAPER_RESEARCH_EXIT_FIELDS
    )


def paper_atr_trail(genome: dict[str, Any]) -> dict[str, Any] | None:
    """The ATR chandelier trail PAPER runs for a genome, or None.

    PAPER supports exactly one research exit policy shape: a
    ``research-exit-policy-v2`` with only ``atr_trail`` and no
    ``activation_r`` (trend-following v3). Everything else raises
    ValueError, so activation refuses it instead of trading other exits
    than were validated.
    """
    if (genome or {}).get("research_exit_policy") is None:
        return None
    if not is_rule_spec_genome(genome):
        raise ValueError("research_exit_policy_not_paper_supported")
    policy = research_exit_policy_for_genome(genome)
    if policy.get("policy_version") != RESEARCH_EXIT_POLICY_V2:
        raise ValueError("research_exit_policy_version_not_paper_supported")
    unsupported = sorted(
        key
        for key in policy
        if key not in {"policy_version", "atr_trail"}
    )
    if unsupported:
        raise ValueError(
            "research_exit_policy_not_paper_supported:" + ",".join(unsupported)
        )
    trail = policy.get("atr_trail")
    if not isinstance(trail, dict):
        raise ValueError("research_exit_policy_not_paper_supported:no_atr_trail")
    if trail.get("activation_r") is not None:
        raise ValueError(
            "research_exit_policy_not_paper_supported:activation_r"
        )
    timeframes = required_timeframes_for_genome(genome)
    if not timeframes:
        raise ValueError("research_exit_policy_not_paper_supported:no_base")
    return {
        "version": PAPER_RESEARCH_ATR_TRAIL_VERSION,
        "atr_multiple": Decimal(str(trail["atr_multiple"])),
        "atr_timeframe": int(trail["atr_timeframe"]),
        # Replay walks the strategy's base candles: the lowest timeframe.
        "base_interval_minutes": min(timeframes),
    }
