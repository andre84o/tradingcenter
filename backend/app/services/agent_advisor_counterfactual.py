"""Prospective, read-only research into a cold agent's score normalization.

Only archived HOLD decisions are eligible.  Each candidate is defined using
information available *at decision time*, before inspecting its matured forward
outcome.  Non-overlapping samples avoid pretending one-minute decisions are
independent trades.  This is discovery evidence, never promotion authority.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from app.services.agent_advisor_statistics import TIER_OBSERVATION, mean_test
from app.services.agent_economic_case import conservative_trade_value_pct, forward_horizon_for
from app.services.legacy_genome import effective_runtime_genome
from app.services.knowledge_bank import to_json_compatible


MIN_PROSPECTIVE_SAMPLES = 12
MIN_PROSPECTIVE_WEEKS = 3
MIN_PROSPECTIVE_REGIMES = 2
MAX_ROWS_PER_AGENT = 2000
VERSION = "advisor-cold-normalization-prospective-v1"
UNKNOWN_REGIMES = {"", "unknown", "missing", "unavailable"}


def evaluate_cold_normalization(
    *,
    rows: list[dict[str, Any]],
    genome: dict[str, Any],
    break_even_pct: Decimal,
) -> dict[str, Any]:
    """Assess whether v2-only signals merit *historical validation*.

    Failure of any floor is a descriptive WAITING result.  No threshold,
    capital, safety or execution policy is modified.
    """
    effective, _ = effective_runtime_genome(genome or {})
    horizon = forward_horizon_for(effective)
    stop = Decimal(str(effective.get("stop_loss_pct") or "0.02"))
    reward_risk = Decimal(str(effective.get("take_profit_rr") or "2"))
    eligible = sorted(
        (r for r in rows if int(r.get("horizon_minutes") or 0) == horizon),
        key=lambda r: (r["created_at"], str(r.get("symbol") or "")),
    )
    # The same symbol cannot represent multiple independent opportunities
    # during the same holding horizon.
    latest_by_symbol: dict[str, datetime] = {}
    samples: list[dict[str, Any]] = []
    for row in eligible[:MAX_ROWS_PER_AGENT + 1]:
        symbol = str(row.get("symbol") or "")
        at = row.get("created_at")
        if not symbol or not isinstance(at, datetime):
            continue
        last = latest_by_symbol.get(symbol)
        if last is not None and at < last + timedelta(minutes=horizon):
            continue
        value = conservative_trade_value_pct(
            forward_return_pct=row.get("forward_return_pct"),
            mfe_pct=row.get("mfe_pct"),
            mae_pct=row.get("mae_pct"),
            stop_loss_pct=stop,
            take_profit_rr=reward_risk,
            break_even_pct=break_even_pct,
        )
        if value is None:
            continue
        latest_by_symbol[symbol] = at
        regime = str(row.get("regime") or "").strip().lower()
        samples.append({
            "symbol": symbol,
            "week": at.isocalendar()[:2],
            "regime": regime,
            "net_value": value,
        })

    weeks = {s["week"] for s in samples}
    regimes = {s["regime"] for s in samples if s["regime"] not in UNKNOWN_REGIMES}
    values = [s["net_value"] for s in samples]
    test = mean_test(values)
    mean = test.get("mean")
    meaningful = (
        len(eligible) <= MAX_ROWS_PER_AGENT
        and len(samples) >= MIN_PROSPECTIVE_SAMPLES
        and len(weeks) >= MIN_PROSPECTIVE_WEEKS
        and len(regimes) >= MIN_PROSPECTIVE_REGIMES
        and str(test.get("tier") or TIER_OBSERVATION) != TIER_OBSERVATION
    )
    positive = mean is not None and Decimal(str(mean)) > 0
    # No population-mixing shortcut: each represented symbol must be
    # profitable on its own, or the result is not grounds for a proposal.
    per_symbol = defaultdict(list)
    for sample in samples:
        per_symbol[sample["symbol"]].append(sample["net_value"])
    all_symbols_positive = bool(per_symbol) and all(
        sum(v, Decimal("0")) > 0 for v in per_symbol.values()
    )
    status = (
        "insufficient_evidence" if not meaningful
        else "profitable_candidate" if positive and all_symbols_positive
        else "no_profitable_evidence"
    )
    return to_json_compatible({
        "version": VERSION,
        "status": status,
        "candidate_kind": "score_normalization_policy",
        "candidate_direction": "active-contributors-v2",
        "horizon_minutes": horizon,
        "candidate_labeled_rows": len(eligible),
        "non_overlapping_samples": len(samples),
        "weeks": len(weeks),
        "known_regimes": len(regimes),
        "symbols": sorted(per_symbol),
        "per_symbol_samples": {k: len(v) for k, v in per_symbol.items()},
        "per_symbol_mean_net_pct": {
            k: sum(v, Decimal("0")) / len(v) for k, v in per_symbol.items()
        },
        "mean_net_pct": mean,
        "test": test,
        "floors": {
            "min_samples": MIN_PROSPECTIVE_SAMPLES,
            "min_weeks": MIN_PROSPECTIVE_WEEKS,
            "min_regimes": MIN_PROSPECTIVE_REGIMES,
            "requires_positive_net_per_symbol": True,
            "non_overlapping_horizon": True,
            "complete_retrieval": len(eligible) <= MAX_ROWS_PER_AGENT,
        },
        "economic_assumptions": {
            "stop_loss_pct": str(stop),
            "take_profit_rr": str(reward_risk),
            "round_trip_cost_pct": str(break_even_pct),
            "not_a_replay_or_executable_order": True,
        },
        "authority": {
            "execution": False, "genome_mutation": False,
            "risk_guard_mutation": False, "promotion": False, "live": False,
        },
    })
