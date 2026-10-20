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
    RESEARCH_RULE_SPEC_V1,
    research_entry_risk_for_genome,
)

PAPER_RESEARCH_ENTRY_RISK_VERSION = "paper-research-entry-risk-v1"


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
        plan = build_research_entry_risk_plan(
            research_entry_risk_for_genome(genome)
        )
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
