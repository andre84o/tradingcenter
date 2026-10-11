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
    mixed = evaluate(rows(btc_return="1", eth_return="0"))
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
            "near_miss": {"kind": "near_miss", "verdict": "unknown"},
            "normalization_v2_candidate": {
                "kind": "normalization_v2_candidate",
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
        missed_kind_override="normalization_v2_candidate",
    )
    threshold = economic_rationale(
        case=case, parameter="entry_threshold", direction="decrease",
    )
    assert normal["eligible"] is True
    assert normal["expected_effect"]["basis"] == "normalization_v2_candidate"
    # The pre-existing v2 recommendation remains evaluated against its
    # original near-miss population, not the new cold-signal-only population.
    legacy = economic_rationale(
        case={**case, "missed_opportunities": {
            **case["missed_opportunities"],
            "near_miss": {"kind": "near_miss", "verdict": "profitable"},
        }},
        parameter="score_normalization_policy",
        direction="active-contributors-v2",
    )
    assert legacy["eligible"] is True
    assert legacy["expected_effect"]["basis"] == "near_miss"
    assert threshold["eligible"] is False
    assert "no_economic_case:missed_trades_not_shown_profitable" in threshold["blockers"]


def test_autonomy_queues_only_supported_cold_research(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    import app.services.agent_advisor_autonomy as autonomous

    class Repository:
        def __init__(self):
            self.saved = []

        async def collect_evidence(self, **kwargs):
            return {"sections": {
                k: {"available": True} for k in (
                    "agents", "inactivity_periods", "validation_runs",
                    "hypothesis_outcomes",
                )
            }}

        async def count_advisor_hypotheses_queued_since(self, **kwargs):
            return 0

        async def count_advisor_runs_awaiting_runner(self):
            return 0

        async def save_inactivity_analysis(self, **kwargs):
            self.saved.append(kwargs["hand_off"])
            return {}, True

    proposal = {
        "code": "test_active_contributors_v2_cold_signal",
        "validation": {
            "status": "not_queued", "queueable": True, "blockers": [],
            "hypothesis_identity_fingerprint": "e" * 64,
        },
    }
    agent_row = {
        "agent_id": "00000000-0000-4000-8000-000000000005",
        "lineage": "balanced-day",
        "lifecycle_state": "ACTIVE",
        "root_cause": {"classification": "weak_signal"},
        "inactivity": {
            "classification": "insufficient_evidence",
            "confidence": "low",
            "evidence_gaps": [{"code": "qualified_periods"}],
            "hypothesis": {"kind": "research", "blockers": ["qualified_periods"]},
            "dataset_fingerprint": "data",
        },
        "cold_normalization": {
            "status": "profitable_candidate",
            "non_overlapping_samples": 30, "weeks": 4, "known_regimes": 2,
        },
        "recommendations": [proposal],
    }
    report = {"agents": [agent_row], "recommendations": [proposal]}
    monkeypatch.setattr(
        autonomous, "build_agent_advisor_report", lambda _: report,
    )
    queued = []

    async def queue_stub(**kwargs):
        queued.append(kwargs["recommendation"])
        return {"status": "queued", "evolution_run_id": "research-id"}

    monkeypatch.setattr(
        autonomous, "queue_recommendation_validation", queue_stub,
    )

    async def run(repo):
        counts = {
            "hypotheses_queued": 0, "hypotheses_existing": 0,
            "hypotheses_blocked": 0, "agents_waiting_for_evidence": 0,
            "analyses_persisted": 0, "analyses_reused": 0, "errors": 0,
        }
        return await autonomous._run_cycle(
            settings=SimpleNamespace(),
            advisor_repository=repo,
            candidate_repository=object(),
            evolution_repository=object(),
            now=START,
            result=counts,
            queue_enabled=True,
            daily_limit=1,
            window_days=90,
        ), counts

    repo = Repository()
    result, counters = asyncio.run(run(repo))
    assert len(queued) == 1
    assert counters["hypotheses_queued"] == 1
    assert repo.saved[0]["status"] == "queued"
    assert result["agents"][0]["cold_research_non_overlapping_samples"] == 30

    # Nothing may be enqueued when the independent prospective proof is absent.
    agent_row["cold_normalization"] = {
        "status": "insufficient_evidence",
        "non_overlapping_samples": 2, "weeks": 1, "known_regimes": 1,
    }
    repo = Repository()
    result, counters = asyncio.run(run(repo))
    assert len(queued) == 1
    assert counters["hypotheses_queued"] == 0
    assert repo.saved[0]["status"] == "waiting_for_evidence"
