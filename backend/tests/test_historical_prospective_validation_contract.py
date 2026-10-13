from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import asyncio
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.services.historical_independent_validation import (
    build_independent_validation_preflight,
    run_independent_validation_preflight_once,
)
from app.services.historical_prospective_validation_contract import (
    build_source_pinned_validation_contract,
)
from app.services.historical_prospective_data_quality import (
    audit_complete_utc_day,
)
from tests.test_historical_independent_validation import fixture


def settings(**updates):
    baseline = {
        "research_walk_forward_train_days": 365,
        "research_walk_forward_test_days": 90,
        "research_challenger_min_windows": 4,
        "research_walk_forward_embargo_days": 7,
        "research_walk_forward_purge_minutes": 1440,
        "market_data_symbol_list": ["BTC/USD", "ETH/USD"],
        "research_validation_start_date": "2019-01-01",
        "research_validation_end_date": "2026-07-01",
    }
    baseline.update(updates)
    return SimpleNamespace(**baseline)


def prospective():
    f = fixture()
    return (
        build_independent_validation_preflight(**f),
        f["precommit"],
    )


def test_source_pinned_protocol_never_inherits_global_historical_range():
    preflight, precommit = prospective()
    contract = build_source_pinned_validation_contract(
        preflight=preflight, precommit=precommit, settings=settings(),
    )
    assert contract["status"] == "prospective_contract_frozen_not_admitted"
    assert contract["can_queue"] is False
    assert contract["automatic_backtest"] is False
    assert contract["jobs_started"] == 0
    assert contract["execution_authority"] is False
    assert contract["paper_authority"] is False
    assert contract["live_authority"] is False
    assert contract["existing_global_2019_2026_period_reuse"] is False
    assert contract["full_period_data_quality_proven"] is False
    assert contract["needs_isolated_runner_explicit_range_binding"] is True
    periods = contract["identity"]["periods"]
    assert periods["discovery"]["start"] == preflight["independent_start"]
    assert periods["discovery"]["end"] == preflight["discovery_end"]
    assert periods["holdout"]["start"] == preflight["discovery_end"]
    assert periods["holdout"]["end"] == preflight["holdout_end"]
    for stage, block in periods.items():
        assert set(block["protocols"]) == {"BTC/USD", "ETH/USD"}
        for symbol, protocol in block["protocols"].items():
            assert protocol["symbol"] == symbol
            assert protocol["evaluation_start"] == block["start"]
            assert protocol["evaluation_end"] == block["end"]
            assert protocol["purge_minutes"] == 1440
            assert protocol["structure_cache_mode"] == "require"
            assert protocol["train_days"] == 365
            assert protocol["test_days"] == 90
    assert "2019" not in str(periods)
    assert build_source_pinned_validation_contract(
        preflight=deepcopy(preflight),
        precommit=deepcopy(precommit),
        settings=settings(),
    ) == contract


@pytest.mark.parametrize("case", [
    "global_backdate", "overlap", "wrong_precommit",
    "changed_floors", "missing_cross_market", "removed_queue_gate",
    "invalid_commit", "invalid_protocol_reason",
])
def test_candidate_or_range_drift_fails_closed(case):
    result, frozen = prospective()
    plan = deepcopy(result)
    candidate = deepcopy(frozen)
    opts = settings()
    if case == "global_backdate":
        plan["independent_start"] = "2019-01-01T00:00:00+00:00"
    elif case == "overlap":
        plan["holdout_end"] = plan["discovery_end"]
    elif case == "wrong_precommit":
        candidate["child_genome_fingerprint"] = "z" * 64
    elif case == "changed_floors":
        opts.research_walk_forward_train_days = 364
    elif case == "missing_cross_market":
        opts.market_data_symbol_list = ["BTC/USD"]
    elif case == "removed_queue_gate":
        plan["eligible_for_validation_queue"] = True
    elif case == "invalid_commit":
        plan["candidate_committed_at"] = "2010-01-01T00:00:00+00:00"
    elif case == "invalid_protocol_reason":
        plan["reason"] = "eligible_for_execution"
    contract = build_source_pinned_validation_contract(
        preflight=plan, precommit=candidate, settings=opts,
    )
    assert contract["status"] == "blocked"
    assert contract["can_queue"] is False
    assert "identity" not in contract


def make_day(day):
    one = []
    five = []
    for i in range(1440):
        price = Decimal(100) + Decimal(i) / Decimal(1000)
        one.append({
            "open_time": day + timedelta(minutes=i),
            "open": price,
            "high": price + Decimal("0.02"),
            "low": price - Decimal("0.02"),
            "close": price,
            "volume_base": Decimal("1.25"),
        })
    for j in range(288):
        data = one[5*j:5*j+5]
        five.append({
            "open_time": day + timedelta(minutes=5*j),
            "open": data[0]["open"],
            "high": max(x["high"] for x in data),
            "low": min(x["low"] for x in data),
            "close": data[-1]["close"],
            "volume_base": sum(
                (x["volume_base"] for x in data), Decimal(0)
            ),
        })
    return {1: one, 5: five}


def test_read_only_worker_never_queues_and_probes_only_one_prospective_day():
    case = fixture()
    old_end = "2019-07-01T00:00:00+00:00"
    case["hypothesis"]["created_at"] = datetime(
        2020, 10, 12, 13, 36, tzinfo=timezone.utc
    )
    case["hypothesis"]["evidence"]["source_evaluation_end"] = old_end
    case["hypothesis"]["proposal"]["independent_validation_after"] = old_end
    case["source_experiment"]["evaluation_end"] = old_end
    case["precommit"]["committed_at"] = datetime(
        2020, 10, 12, 13, 46, tzinfo=timezone.utc
    )
    day = datetime(2020, 10, 13, tzinfo=timezone.utc)

    class Ledger:
        def __init__(self):
            self.candle_calls = []

        async def recent_hypotheses(self):
            return [case["hypothesis"]]

        async def latest_historical_candles(self, *, symbol):
            assert symbol == "BTC/USD"
            return {1: datetime(2030, 1, 1, tzinfo=timezone.utc),
                    5: datetime(2030, 1, 1, tzinfo=timezone.utc)}

        async def candidate_precommit(self, *, hypothesis_id):
            return case["precommit"]

        async def bounded_historical_candle_day(self, *, symbol, interval, day_start):
            self.candle_calls.append((symbol, interval, day_start))
            return make_day(day_start)[interval]

    class Research:
        async def get_experiment(self, *, experiment_id):
            return case["source_experiment"]

    ledger = Ledger()
    report = asyncio.run(run_independent_validation_preflight_once(
        settings=settings(),
        hypotheses_repository=ledger,
        research_repository=Research(),
    ))
    assert report["queued"] == 0 and report["jobs_started"] == 0
    assert report["blocked"] == 1
    assert ledger.candle_calls == [
        ("BTC/USD", 1, day), ("BTC/USD", 5, day)
    ]
    item = report["protocols"][0]
    assert item["first_day_integrity_probe"]["status"] == "day_sample_passed"
    assert item["first_day_integrity_probe"]["full_period_integrity_proven"] is False
    assert item["source_pinned_contract"]["can_queue"] is False


def test_bounded_integrity_requires_both_complete_matching_timeframes():
    day = datetime(2026, 10, 14, tzinfo=timezone.utc)
    rows = make_day(day)
    probe = audit_complete_utc_day(day_start=day, rows_by_interval=rows)
    assert probe["status"] == "day_sample_passed"
    assert probe["complete_days_certified"] == 1
    assert probe["full_period_integrity_proven"] is False
    assert probe["queue_authority"] is False
    assert probe["interval_counts"] == {"1": 1440, "5": 288}


@pytest.mark.parametrize("case,reason", [
    ("missing_1m", "missing_or_excess_1m_candles"),
    ("missing_5m", "missing_or_excess_5m_candles"),
    ("duplicate", "missing_duplicate_or_unaligned_1m"),
    ("unaligned", "missing_duplicate_or_unaligned_5m"),
    ("bad_ohlc", "invalid_ohlcv_1m"),
    ("mismatch", "one_minute_five_minute_aggregation_mismatch"),
    ("gap", "missing_duplicate_or_unaligned_1m"),
])
def test_bounded_integrity_fails_closed_for_gaps_corruption_and_mismatch(case, reason):
    day = datetime(2026, 10, 14, tzinfo=timezone.utc)
    rows = make_day(day)
    if case == "missing_1m":
        rows[1].pop()
    elif case == "missing_5m":
        rows[5].pop()
    elif case == "duplicate":
        rows[1][1]["open_time"] = rows[1][0]["open_time"]
    elif case == "unaligned":
        rows[5][2]["open_time"] += timedelta(minutes=1)
    elif case == "bad_ohlc":
        rows[1][0]["low"] = rows[1][0]["high"] + Decimal("1")
    elif case == "mismatch":
        rows[5][0]["volume_base"] += Decimal("0.01")
    elif case == "gap":
        rows[1][2]["open_time"] += timedelta(minutes=1)
    check = audit_complete_utc_day(day_start=day, rows_by_interval=rows)
    assert check["status"] == "blocked"
    assert check["reason"] == reason
    assert check["complete_days_certified"] == 0
    assert check["queue_authority"] is False
