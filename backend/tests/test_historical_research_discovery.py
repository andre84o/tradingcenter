from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from app.services.historical_research_discovery import (
    MIN_SOURCE_WINDOWS,
    discover_walk_forward_hypothesis,
    run_historical_research_discovery_once,
)


def example():
    source_id = uuid4()
    experiment = {
        "id": source_id,
        "lineage": "trend-pullback-v1",
        "symbol": "BTC/USD",
        "strategy_type": "trend_pullback_v1",
        "experiment_type": "walk_forward",
        "status": "completed",
    }
    start = datetime(2024, 1, 1, tzinfo=timezone.utc)
    rows = []
    for index in range(1, MIN_SOURCE_WINDOWS + 5):
        poor = index <= 3
        item_start = start + timedelta(days=index * 90)
        rows.append({
            "window_index": index,
            "test_start": item_start,
            "test_end": item_start + timedelta(days=80),
            "strategy_return_pct": Decimal("-0.75") if poor else Decimal("0.1"),
            "trade_count": 3 if poor else 0,
            "trend_regime": "bull" if poor else "range",
            "volatility_regime": "high" if poor else "normal",
        })
    return experiment, rows


def test_discovers_one_worst_regime_without_trading_authority():
    exp, windows = example()
    result = discover_walk_forward_hypothesis(experiment=exp, windows=windows)
    assert result is not None
    assert result["hypothesis_kind"] == "retrospective_regime_underperformance"
    assert result["evidence"]["source_window_count"] == 24
    assert result["evidence"]["selected_regime"]["trend"] == "bull"
    assert result["evidence"]["selected_regime"]["volatility"] == "high"
    assert result["evidence"]["selected_regime"]["window_indexes"] == [1, 2, 3]
    assert result["evidence"]["selected_regime"]["mean_return_pct"] == "-0.75"
    assert result["evidence"]["selection_trial_count"] == 2
    assert result["evidence"]["source_reuse_as_holdout_prohibited"] is True
    assert result["proposal"]["next_stage"] == "independent_holdout_design_required"
    assert result["proposal"]["no_hindsight_regime_filter"] is True
    assert result["proposal"]["no_automatic_backtest"] is True
    assert result["proposal"]["execution_authority"] is False
    assert result["proposal"]["paper_authority"] is False
    assert result["proposal"]["live_authority"] is False


def test_fingerprint_deterministic_when_windows_passed_in_different_order():
    exp, rows = example()
    first = discover_walk_forward_hypothesis(experiment=exp, windows=rows)
    second = discover_walk_forward_hypothesis(experiment=exp, windows=list(reversed(rows)))
    assert first == second


def test_never_claims_complete_replay_with_missing_or_overlap_windows():
    exp, rows = example()
    assert discover_walk_forward_hypothesis(
        experiment=exp, windows=rows[:8],
    ) is None
    repeated = deepcopy(rows)
    repeated[1]["test_start"] = repeated[0]["test_start"]
    assert discover_walk_forward_hypothesis(
        experiment=exp, windows=repeated,
    ) is None
    dropped = deepcopy(rows)
    dropped[5]["window_index"] = 500
    assert discover_walk_forward_hypothesis(
        experiment=exp, windows=dropped,
    ) is None
    null_result = deepcopy(rows)
    null_result[1]["strategy_return_pct"] = None
    assert discover_walk_forward_hypothesis(
        experiment=exp, windows=null_result,
    ) is None


def test_no_inference_from_unfinished_or_positive_regime():
    exp, rows = example()
    exp["status"] = "running"
    assert discover_walk_forward_hypothesis(
        experiment=exp, windows=rows,
    ) is None
    exp["status"] = "completed"
    profitable = deepcopy(rows)
    profitable[0]["strategy_return_pct"] = Decimal("0.01")
    assert discover_walk_forward_hypothesis(
        experiment=exp, windows=profitable,
    ) is None


def test_requires_multiple_windows_with_actual_trades():
    exp, rows = example()
    undertraded = deepcopy(rows)
    for item in undertraded[:3]:
        item["trade_count"] = 1
    assert discover_walk_forward_hypothesis(
        experiment=exp, windows=undertraded,
    ) is None
    too_few = deepcopy(rows)
    too_few[1]["trend_regime"] = "bear"
    too_few[2]["trend_regime"] = "range"
    assert discover_walk_forward_hypothesis(
        experiment=exp, windows=too_few,
    ) is None


def test_invalid_numeric_evidence_fails_closed():
    exp, rows = example()
    bad = deepcopy(rows)
    bad[0]["strategy_return_pct"] = "NaN"
    assert discover_walk_forward_hypothesis(experiment=exp, windows=bad) is None
    bad = deepcopy(rows)
    bad[1]["trade_count"] = -1
    assert discover_walk_forward_hypothesis(experiment=exp, windows=bad) is None


class FakeResearch:
    def __init__(self, items, windows):
        self.items = items
        self.windows = windows
        self.calls = []

    async def get_experiments(self, **kwargs):
        assert kwargs == {
            "experiment_type": "walk_forward", "status": "completed", "limit": 40,
        }
        return self.items

    async def get_experiment_windows(self, *, experiment_id):
        self.calls.append(experiment_id)
        return self.windows[experiment_id]


class FakeLedger:
    def __init__(self, outcomes):
        self.outcomes = iter(outcomes)
        self.calls = []

    async def insert_with_quota(self, hypothesis, *, max_per_24h):
        self.calls.append((hypothesis, max_per_24h))
        return next(self.outcomes)


def test_autonomous_discovery_is_bounded_and_deduplicates_same_market():
    exp, rows = example()
    duplicate = dict(exp, id=uuid4())
    other = dict(exp, id=uuid4(), symbol="ETH/USD")
    repo = FakeResearch(
        [exp, duplicate, other],
        {exp["id"]: rows, other["id"]: rows},
    )
    ledger = FakeLedger(["created", "quota_blocked"])
    result = asyncio.run(run_historical_research_discovery_once(
        research_repository=repo, ledger=ledger, daily_limit=2,
    ))
    assert result == {
        "created": 1, "existing": 0, "quota_blocked": 1, "ineligible": 0,
    }
    assert len(repo.calls) == 2
    assert len(ledger.calls) == 2
    assert all(row[1] == 2 for row in ledger.calls)


def test_empty_research_is_a_noop():
    repo = FakeResearch([], {})
    ledger = FakeLedger([])
    assert asyncio.run(run_historical_research_discovery_once(
        research_repository=repo, ledger=ledger,
    )) == {
        "created": 0, "existing": 0, "quota_blocked": 0, "ineligible": 0,
    }
    assert ledger.calls == []
