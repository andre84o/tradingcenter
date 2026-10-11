"""Regression tests for automatically researched no-near-miss PAPER agents.

These tests never place an order, mutate a genome or require historical jobs.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.services.agent_advisor_counterfactual import (
    evaluate_cold_normalization,
)
from app.services.agent_economic_case import economic_rationale


START = datetime(2026, 9, 1, 12, tzinfo=timezone.utc)
GENOME = {"trading_style": "day", "stop_loss_pct": "0.02", "take_profit_rr": "2"}


def rows(days=24, *, btc_return="1", eth_return="1", with_overlaps=False):
    records = []
    for day in range(days):
        for symbol, result in (("BTC/USD", btc_return), ("ETH/USD", eth_return)):
            for duplicate in range(2 if with_overlaps else 1):
                records.append({
                    "created_at": START + timedelta(days=day, minutes=duplicate),
                    "symbol": symbol,
                    "regime": "trend" if day % 2 else "range",
                    "horizon_minutes": 240,
                    "forward_return_pct": result,
                    "mfe_pct": "1",
                    "mae_pct": "0",
                })
    return records


def evaluate(items):
    return evaluate_cold_normalization(
        rows=items, genome=GENOME, break_even_pct=Decimal("0.2"),
    )


def test_cold_normalization_evidence_sufficient_for_research_only():
    result = evaluate(rows())
    assert result["status"] == "profitable_candidate"
    assert result["candidate_direction"] == "active-contributors-v2"
    assert result["weeks"] >= 3
    assert result["known_regimes"] == 2
    assert result["non_overlapping_samples"] == 48
    assert result["economic_assumptions"]["round_trip_cost_pct"] == "0.2"
    assert result["authority"]["execution"] is False
    assert result["authority"]["genome_mutation"] is False


def test_cold_normalization_rejects_short_history_even_when_profitable():
    result = evaluate(rows(days=8))
    assert result["status"] == "insufficient_evidence"
    assert result["weeks"] < 3


def test_cold_normalization_rejects_negative_trades_and_symbol_mixing():
    assert evaluate(rows(btc_return="-1", eth_return="-1"))["status"] == "no_profitable_evidence"
    mixed = evaluate(rows(btc_return="1", eth_return="-1"))
    assert mixed["status"] == "no_profitable_evidence"


def test_cold_normalization_deduplicates_repeated_minute_signals():
    result = evaluate(rows(with_overlaps=True))
    assert result["candidate_labeled_rows"] == 96
    assert result["non_overlapping_samples"] == 48


def test_cold_normalization_does_not_use_unmatured_horizons():
    result = evaluate([
        {**r, "horizon_minutes": 1440} for r in rows(days=24)
    ])
    assert result["status"] == "insufficient_evidence"
    assert result["candidate_labeled_rows"] == 0


def test_cold_normalization_economics_use_exact_added_trade_population():
    case = {
        "status": "inactive",
        "problem": "missed_opportunity_value_unknown",
        "missed_opportunities": {
            "near_miss": {"verdict": "unknown"},
            "normalization_v2_candidate": {
                "verdict": "profitable",
                "mean_net_value_pct": "0.8",
                "test": {"tier": "statistically_supported"},
            },
        },
    }
    normal = economic_rationale(
        case=case,
        parameter="score_normalization_policy",
        direction="active-contributors-v2",
    )
    threshold = economic_rationale(
        case=case, parameter="entry_threshold", direction="decrease",
    )
    assert normal["eligible"] is True
    assert threshold["eligible"] is False
    assert "no_economic_case:missed_trades_not_shown_profitable" in threshold["blockers"]
