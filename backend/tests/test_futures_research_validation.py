"""P8c2: futures LONG/SHORT candidate validation on OKX history.

docs/multi-venue-inventory.md, "Futures-validering (P8c2)". Synthetic OKX
history through fake repositories; the OKX client is a fake.
"""
import asyncio
import math
import os
import sys
from argparse import Namespace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from app.config import Settings
from app.domain.trading import PositionSide
from app.services.futures_research_validation import (
    MARKET,
    FuturesValidationRefused,
    futures_checkpoint_fingerprint,
    futures_strategy_plan,
    load_futures_history,
    validate_futures_candidate,
)
from app.services.research_validation_checkpoint import validation_checkpoint_fingerprint
from tests.test_futures_backtest import SPEC, TIERS

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import validate_futures_candidate as script  # noqa: E402

D = Decimal
HOUR = timedelta(hours=1)
STEP = timedelta(hours=4)  # 240m candles keep the replay short
SYMBOL = "BTC/USD:XPERP"
START = datetime(2026, 6, 1, tzinfo=timezone.utc)
END = START + timedelta(days=8)
ENTRY_RISK = {"policy_version": "atr-entry-risk-v1", "atr_timeframe_minutes": 240,
              "atr_multiple": 2, "take_profit_rr": 2}


def candidate(direction="long", **genome_overrides):
    entry, exit_ = ("bullish", "bearish") if direction == "long" else ("bearish", "bullish")
    genome = {
        "strategy_type": "research_rule_spec_v1", "trading_style": "swing",
        "research_entry_risk": ENTRY_RISK,
        "rule_spec": {
            "version": "research_rule_spec_v1", "direction": direction,
            "entry_logic": "all", "exit_logic": "any", "required_features": [],
            "entry_rules": [{"timeframe_minutes": 240, "feature": "candle_color",
                             "operator": "eq", "value": entry}],
            "exit_rules": [{"timeframe_minutes": 240, "feature": "candle_color",
                            "operator": "eq", "value": exit_}],
        },
    }
    genome.update(genome_overrides)
    return {"id": "00000000-0000-0000-0000-00000000f0c2", "lineage": "futures-p8c2",
            "strategy_type": "research_rule_spec_v1", "genome": genome}


def settings(**values):
    base = dict(
        _env_file=None, paper_futures_taker_fee_rate="0.0005",
        research_walk_forward_train_days=2, research_walk_forward_test_days=2,
        research_walk_forward_purge_minutes=0, research_walk_forward_embargo_days=0,
    )
    base.update(values)
    return Settings(**base)


def _rows(start, count, *, kind="trade"):
    rows, price = [], D("50000")
    for index in range(count):
        close = D("50000") + D(str(round(1500 * math.sin(index / 3), 2)))
        rows.append({
            "open_time": start + index * STEP, "open": price,
            "high": max(price, close) + 20, "low": min(price, close) - 20,
            "close": close, "volume_base": D("10"), "price_kind": kind,
        })
        price = close
    return rows


class History:
    def __init__(self, *, drop_mark=None, funding_hours=8):
        first = START - 130 * STEP
        count = int((END - first) / STEP)
        self.trade = _rows(first, count)
        self.mark = [dict(row) for row in self.trade if row["open_time"] != drop_mark]
        self.funding = [
            {"funding_time": first + timedelta(hours=h), "funding_rate": D("0.0001")}
            for h in range(0, count * 4 + 72, funding_hours)
        ]

    async def get_candles_between(self, *, internal_symbol, price_kind, interval_minutes,
                                  start, end):
        assert internal_symbol == SYMBOL and interval_minutes == 240
        rows = self.trade if price_kind == "trade" else self.mark
        return [dict(row) for row in rows if start <= row["open_time"] < end]

    async def get_funding_between(self, *, internal_symbol, start, end):
        return [row for row in self.funding if start <= row["funding_time"] <= end]


class Checkpoints:
    def __init__(self):
        self.rows = []

    async def get_validation_checkpoints(self, *, candidate_id, validation_fingerprint):
        return [row for row in self.rows if row["fp"] == validation_fingerprint]

    async def save_validation_checkpoint(self, *, candidate_id, validation_fingerprint, symbol,
                                         checkpoint_kind, window_index, payload):
        self.rows.append({"fp": validation_fingerprint, "symbol": symbol,
                          "checkpoint_kind": checkpoint_kind, "window_index": window_index,
                          "payload": payload})


def validate(direction="long", *, history=None, cfg=None, checkpoints=None, leverage=D("1")):
    cfg = cfg or settings()
    row = candidate(direction)
    plan = futures_strategy_plan(row)

    async def go():
        loaded = await load_futures_history(
            repository=history or History(), symbol=SYMBOL, plan=plan,
            start=START, end=END, min_candles=cfg.quant_min_candles,
        )
        return await validate_futures_candidate(
            candidate=row, settings=cfg, symbol=SYMBOL, spec=SPEC, tiers=TIERS,
            history=loaded, plan=plan, start=START, end=END, leverage=leverage,
            initial_capital=D("10000"), checkpoint_repository=checkpoints,
        )

    return asyncio.run(go())


@pytest.mark.parametrize(
    "row, code",
    [
        ({"id": "x", "strategy_type": "weighted_signal_v1", "genome": {}},
         "strategy_type_not_supported"),
        (candidate("both"), "direction_not_explicit"),
        (candidate(research_exit_policy={"policy_version": "profit-protection-trailing-v1",
                                         "activation_pct": 0.01, "trail_pct": 0.01}),
         "futures_exit_policy_not_supported"),
        (candidate(research_entry_risk=None), "entry_risk_required"),
    ],
)
def test_plan_refuses_what_the_engine_cannot_run(row, code):
    if row.get("genome", {}).get("research_entry_risk", 1) is None:
        row["genome"].pop("research_entry_risk")
    with pytest.raises(FuturesValidationRefused) as refused:
        futures_strategy_plan(row)
    assert refused.value.reason_code == code


def test_plan_takes_the_side_from_the_spec_only():
    assert futures_strategy_plan(candidate("long"))["side"] is PositionSide.LONG
    short = futures_strategy_plan(candidate("short"))
    assert short["side"] is PositionSide.SHORT and short["max_hold_minutes"] == 4320


@pytest.mark.parametrize("direction", ["long", "short"])
def test_walk_forward_runs_through_the_unchanged_gate(direction):
    result = validate(direction)
    assert (result["market"], result["direction"]) == (MARKET, direction.upper())
    assert result["signals"]["entries"] > 0
    summary = result["walk_forward"]
    assert summary["window_count"] >= 2
    assert summary["strategy"]["trade_count"] > 0
    assert "strategy_minus_buy_and_hold_mean_pct" in summary["paired_deltas"]
    assert "eligible" in result["challenger_eligibility"]
    assert result["promotion"] == "futures_champion_requires_owner_decision"
    assert result["settlement_fx"] == "not_applied"
    assert result["costs"]["funding_interval_minutes"] == 480


def test_completed_windows_are_checkpointed_and_reused():
    checkpoints = Checkpoints()
    first = validate(checkpoints=checkpoints)
    second = validate(checkpoints=checkpoints)
    assert first["windows_saved"] == first["walk_forward"]["window_count"]
    assert second["windows_reused"] == first["windows_saved"] and second["windows_saved"] == 0
    assert second["walk_forward"]["strategy"] == first["walk_forward"]["strategy"]


def test_fingerprint_never_matches_kraken_and_changes_with_side_leverage_terms():
    cfg = settings()
    row = candidate()
    args = dict(candidate=row, settings=cfg, symbol=SYMBOL, start=START, end=END,
                contract={"terms": 1})
    base = futures_checkpoint_fingerprint(side=PositionSide.LONG, leverage=D("1"), **args)
    assert base != validation_checkpoint_fingerprint(candidate=row, settings=cfg)
    assert base != futures_checkpoint_fingerprint(side=PositionSide.SHORT, leverage=D("1"), **args)
    assert base != futures_checkpoint_fingerprint(side=PositionSide.LONG, leverage=D("2"), **args)
    assert base != futures_checkpoint_fingerprint(
        side=PositionSide.LONG, leverage=D("1"), **{**args, "contract": {"terms": 2}}
    )


def test_missing_mark_candle_or_uneven_funding_refuses():
    with pytest.raises(FuturesValidationRefused) as refused:
        validate(history=History(drop_mark=START + timedelta(days=6, hours=4)))
    assert refused.value.reason_code == "mark_history_missing"
    uneven = History()
    uneven.funding = [row for row in uneven.funding
                      if row["funding_time"] != START + timedelta(days=3)]
    with pytest.raises(FuturesValidationRefused) as refused:
        validate(history=uneven)
    assert refused.value.reason_code == "funding_interval_inconsistent"


def test_too_little_capital_for_one_contract_is_visible_not_hidden():
    row = candidate()
    plan = futures_strategy_plan(row)
    cfg = settings()

    async def go():
        loaded = await load_futures_history(repository=History(), symbol=SYMBOL, plan=plan,
                                            start=START, end=END, min_candles=cfg.quant_min_candles)
        return await validate_futures_candidate(
            candidate=row, settings=cfg, symbol=SYMBOL, spec=SPEC, tiers=TIERS, history=loaded,
            plan=plan, start=START, end=END, initial_capital=D("100"))

    result = asyncio.run(go())
    assert result["walk_forward"]["strategy"]["trade_count"] == 0
    reasons = {item["reason"] for window in result["walk_forward"]["windows"]
               for item in window.get("rejections", [])}
    assert reasons == {"size_below_minimum"}
    assert result["challenger_eligibility"]["eligible"] is False


def test_unverified_fee_refuses():
    from app.services.backtest_fees import BacktestFeeUnavailable

    with pytest.raises(BacktestFeeUnavailable):
        validate(cfg=settings(paper_futures_taker_fee_rate=None))


# Script -------------------------------------------------------------------------

class Research:
    async def get_strategy_candidate(self, *, candidate_id):
        return candidate()


class Client:
    async def resolve(self, symbol, *, pinned_instrument_id=None):
        return SPEC

    async def fetch_position_tiers(self, spec):
        return list(TIERS)


def args(**values):
    base = dict(candidate_id=candidate()["id"], symbol=SYMBOL, start=START.isoformat(),
                end=END.isoformat(), leverage="1", capital="10000", apply=False,
                long_range_approved=False)
    base.update(values)
    return Namespace(**base)


def run_script(ns, cfg=None, checkpoints=None):
    return asyncio.run(script.run(
        ns, settings=cfg or settings(), research_repository=Research(),
        history_repository=History(), client=Client(), checkpoint_repository=checkpoints,
    ))


def test_dry_run_checks_everything_and_runs_nothing():
    report = run_script(args())
    assert report["apply"] is False and "result" not in report
    assert report["history"]["mark_candles"] > 0 and report["fee_bps"] == "5.0000"
    applied = run_script(args(apply=True), checkpoints=Checkpoints())
    assert applied["result"]["walk_forward"]["window_count"] >= 2


@pytest.mark.parametrize(
    "values",
    [
        {"end": (START + timedelta(days=120)).isoformat()},
        {"leverage": "4"},
        {"leverage": "0.5"},
        {"symbol": "BTC/USD"},
    ],
)
def test_script_refuses_long_ranges_and_bad_requests(values):
    with pytest.raises(SystemExit):
        run_script(args(**values))


def test_script_reports_an_unverified_fee_as_a_refusal():
    report = run_script(args(), cfg=settings(paper_futures_taker_fee_rate=None))
    assert report["refused"] == "backtest_fee_unverified"


# PostgreSQL --------------------------------------------------------------------

DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_postgres_readers_return_stored_history_in_bounds():
    from app.services.postgres_repositories import PostgresVenueHistoryRepository

    repo = PostgresVenueHistoryRepository(database_url=DATABASE_URL)
    symbol = "ETH/USD:XPERP"
    at = datetime(2025, 1, 1, tzinfo=timezone.utc)

    def candle(index, kind):
        return {"venue": "okx", "market_type": "FUTURES", "instrument_id": "ETH-USD_UM-SWAP",
                "internal_symbol": symbol, "price_kind": kind, "price_currency": "USD",
                "interval_minutes": 60, "open_time": at + index * HOUR, "open": D("1"),
                "high": D("2"), "low": D("1"), "close": D("2"),
                "volume_base": D("1") if kind == "trade" else None,
                "volume_quote": None, "volume_contracts": None, "source": "pytest"}

    async def go():
        await repo.save_candles([candle(i, "trade") for i in range(5)] + [candle(0, "mark")])
        await repo.save_funding([{
            "venue": "okx", "instrument_id": "ETH-USD_UM-SWAP", "internal_symbol": symbol,
            "funding_time": at + 8 * HOUR * i, "funding_rate": D("0.0001"),
            "realized_rate": None, "method": None, "source": "pytest"} for i in range(3)])
        trade = await repo.get_candles_between(
            internal_symbol=symbol, price_kind="trade", interval_minutes=60,
            start=at + HOUR, end=at + 4 * HOUR)
        funding = await repo.get_funding_between(
            internal_symbol=symbol, start=at, end=at + 8 * HOUR)
        return trade, funding

    trade, funding = asyncio.run(go())
    assert [row["open_time"] for row in trade] == [at + i * HOUR for i in (1, 2, 3)]
    assert [row["funding_time"] for row in funding] == [at, at + 8 * HOUR]


# Futures walk-forward windows (owner's decision 2026-10-25) -----------------------

def test_futures_windows_only_shorten_the_test_and_keep_the_leakage_controls():
    from app.services.futures_research_validation import (
        futures_walk_forward_settings,
        futures_windows,
    )

    production = Settings(_env_file=None)  # 365 / 90 / 1440 / 7, anchor train
    start = datetime(2026, 7, 21, tzinfo=timezone.utc)
    end = datetime(2026, 10, 24, tzinfo=timezone.utc)
    assert futures_windows(production, start=start, end=end) == []
    short = futures_walk_forward_settings(production, test_days=16, anchor="test_start")
    assert len(futures_windows(short, start=start, end=end)) == 4
    for name in ("research_walk_forward_train_days", "research_walk_forward_purge_minutes",
                 "research_walk_forward_embargo_days", "research_challenger_min_windows",
                 "research_challenger_min_trades"):
        assert getattr(short, name) == getattr(production, name)
    assert futures_walk_forward_settings(production) is production
    for kwargs, code in (({"test_days": 6}, "test_days_out_of_range"),
                         ({"test_days": 91}, "test_days_out_of_range"),
                         ({"anchor": "middle"}, "anchor_invalid")):
        with pytest.raises(FuturesValidationRefused) as refused:
            futures_walk_forward_settings(production, **kwargs)
        assert refused.value.reason_code == code


def test_shorter_windows_change_the_checkpoint_fingerprint():
    from app.services.futures_research_validation import futures_walk_forward_settings

    cfg = settings(research_walk_forward_test_days=90)
    args = dict(candidate=candidate(), symbol=SYMBOL, side=PositionSide.LONG,
                leverage=D("1"), start=START, end=END, contract={"terms": 1})
    assert futures_checkpoint_fingerprint(settings=cfg, **args) != futures_checkpoint_fingerprint(
        settings=futures_walk_forward_settings(cfg, test_days=16), **args
    )


def test_dry_run_reports_the_windows_and_the_settings_used():
    report = run_script(args(test_days=7, anchor="test_start"),
                        cfg=settings(research_walk_forward_test_days=7))
    assert report["walk_forward_settings"]["test_days"] == 7
    assert report["walk_forward_settings"]["anchor"] == "test_start"
    assert report["windows_planned"] == 1 and "result" not in report


def test_out_of_range_test_days_are_reported_as_a_refusal():
    report = run_script(args(test_days=30))
    assert report["refused"] == "test_days_out_of_range"


def test_summary_fills_profit_factor_pnl_and_costs():
    summary = validate()["walk_forward"]["strategy"]
    assert summary["trade_count"] > 0
    assert summary["profit_factor"] is not None
    assert D(summary["gross_profit_usd"]) + D(summary["gross_loss_usd"]) > 0
    assert D(summary["total_execution_cost_usd"]) > 0
