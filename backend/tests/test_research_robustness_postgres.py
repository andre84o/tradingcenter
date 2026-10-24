"""Research robustness reports against PostgreSQL (migration 104): experiments
persisted through the production repositories (walk-forward windows from the
real backtest engine), candles from ``historical_candles``, reports stored
once, read back as the API does, append-only and cascade-deleted with their
experiment. PAPER, Risk Guard, execution and LIVE tables stay untouched.
Skipped without TEST_DATABASE_URL."""

from __future__ import annotations

import asyncio
import os
from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

import psycopg
import pytest

from app.services.postgres_repositories import PostgresBacktestRepository
from app.services.research_results_repository import PostgresResearchResultsRepository
from app.services.research_robustness import (
    PostgresResearchRobustnessRepository,
    analyze_entry_experiments,
    report_view,
)
from app.services.walk_forward import summarize_walk_forward
from tests.robustness_fixtures import START, walk_forward

DATABASE_URL = os.getenv("TEST_DATABASE_URL")
# Shares the session-cached walk_forward() backtests with the other
# robustness modules; keep them on one pytest-xdist worker (--dist loadgroup).
pytestmark = [
    pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not set"),
    pytest.mark.xdist_group("robustness_walk_forward"),
]
EXCHANGE = "robustness-test"
GUARDED_TABLES = ("trades", "risk_evaluations", "execution_orders", "paper_strategy_activations",
                  "agent_strategy_assignments", "challengers")


def run(coro):
    return asyncio.run(coro)


def _counts(conn) -> dict[str, int]:
    out = {}
    for table in GUARDED_TABLES:
        out[table] = conn.execute(f"select count(*) from public.{table}").fetchone()[0]
    return out


def _persist(results, symbol, rows):
    windows = [row["result"] for row in rows]
    lineage = f"robustness-test-{uuid4().hex[:8]}"
    fingerprint = uuid4().hex

    async def go():
        experiment, _ = await results.create_idempotent_experiment(plan={
            "candidate_id": None, "experiment_fingerprint": fingerprint, "name": lineage,
            "experiment_type": "walk_forward", "symbol": symbol, "lineage": lineage,
            "strategy_type": "weighted_signal_v1", "mode": "research",
            "evaluation_start": START, "evaluation_end": datetime.fromisoformat(rows[-1]["test_end"]),
            "train_days": 60, "test_days": 14, "purge_minutes": 0, "embargo_days": 0,
            "benchmark_interval_minutes": 60, "benchmark_sma_lookback": 20, "structure_cache_mode": "off",
            "strategy_version": lineage,
            "config_snapshot": {
                "genome": {"rule_spec": {"entry_rules": [{"timeframe_minutes": 60}]}},
                "experiment_fingerprint": fingerprint,
            },
        })
        experiment_id = UUID(str(experiment["id"]))
        summary = summarize_walk_forward(windows)
        for stored in summary["windows"]:
            await results.upsert_window(experiment_id=experiment_id, result=stored)
        await results.mark_experiment_status(experiment_id=experiment_id, status="completed",
                                             summary={"window_count": len(windows)}, error_metadata=None)
        return experiment_id

    return run(go())


def _insert_candles(conn, symbol, candles):
    with conn.cursor() as cur:
        cur.executemany(
            """
            insert into public.historical_candles
              (exchange, symbol, interval_minutes, open_time, open, high, low, close, volume_base, trade_count)
            values (%s, %s, 60, %s, %s, %s, %s, %s, %s, %s)
            on conflict do nothing
            """,
            [(EXCHANGE, symbol, c["open_time"], Decimal(c["open"]), Decimal(c["high"]), Decimal(c["low"]),
              Decimal(c["close"]), Decimal(c["volume_base"]), c["trade_count"]) for c in candles],
        )


def test_reports_from_persisted_experiments_end_to_end():
    results = PostgresResearchResultsRepository(database_url=DATABASE_URL)
    robustness = PostgresResearchRobustnessRepository(database_url=DATABASE_URL)
    candles = PostgresBacktestRepository(database_url=DATABASE_URL)
    with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
        before = _counts(conn)
        ids = {}
        for symbol, seed in (("BTC/USD", 1), ("ETH/USD", 2)):
            rows, raw = walk_forward(symbol, seed)
            _insert_candles(conn, symbol, raw)
            ids[symbol] = _persist(results, symbol, rows)
        entry = {
            "id": f"robustness-{uuid4().hex[:8]}", "status": "completed", "symbols": ["BTC/USD", "ETH/USD"],
            "test_period": {"start": "2024-01-01", "end": "2024-06-30"},
            "result": {"experiments": [{"symbol": s, "experiment_id": str(i)} for s, i in ids.items()]},
        }
        rows = run(analyze_entry_experiments(
            results_repository=results, candle_repository=candles, robustness_repository=robustness,
            exchange=EXCHANGE, entry=entry, simulations=200, apply=True,
        ))
        assert [r["stored"] for r in rows] == [True] * 5
        assert {r["report_kind"]: r["status"] for r in rows} == {
            "volatility_profile": "READY", "monte_carlo_stress": "READY", "joint_stress": "READY",
        }
        again = run(analyze_entry_experiments(
            results_repository=results, candle_repository=candles, robustness_repository=robustness,
            exchange=EXCHANGE, entry=entry, simulations=200, apply=True,
        ))
        assert [r["stored"] for r in again] == [False] * 5  # unchanged input: stored once

        assert {str(ids["BTC/USD"]), str(ids["ETH/USD"])} <= run(robustness.analysed_experiment_ids())
        latest = run(robustness.latest_reports(experiment_ids=[str(ids["BTC/USD"])]))
        views = [report_view(r) for r in latest]
        assert sorted(v["report_kind"] for v in views) == ["joint_stress", "monte_carlo_stress", "volatility_profile"]
        stress = next(v for v in views if v["report_kind"] == "monte_carlo_stress")
        assert stress["seed"] == 20261022 and stress["simulations"] == 200
        assert stress["report"]["scenarios"]["baseline"]["observed"]["net_pnl_usd"] == pytest.approx(
            sum(float(r["result"]["strategy"]["return_pct"]) for r in walk_forward("BTC/USD", 1)[0]), abs=1e-4
        )
        profile = next(v for v in views if v["report_kind"] == "volatility_profile")
        assert profile["report"]["candle_source"]["exchange"] == EXCHANGE
        assert profile["report"]["series"]["gaps"] == 0

        # Strategy Lab discovery reads the stored profiles (never Monte
        # Carlo) with the experiment they describe; both pass the
        # provenance and holdout checks.
        from app.services.strategy_lab_knowledge import (
            PostgresStrategyLabKnowledgeReader,
            select_volatility_profiles,
        )
        from app.services.volatility_intelligence import VOLATILITY_INTELLIGENCE_VERSION

        read = run(PostgresStrategyLabKnowledgeReader(database_url=DATABASE_URL).volatility_profiles(owner_ids=[]))
        read = [r for r in read if r["experiment_id"] in ids.values()]
        assert {r["report_kind"] for r in read} == {"volatility_profile"} and len(read) == 2
        chosen, excluded = select_volatility_profiles(read, version=VOLATILITY_INTELLIGENCE_VERSION)
        assert set(chosen) == {str(i) for i in ids.values()} and excluded == {}

        with pytest.raises(psycopg.errors.RaiseException):
            conn.execute("update public.research_robustness_reports set status = 'READY' where experiment_id = %s",
                         (ids["BTC/USD"],))
        assert _counts(conn) == before

        conn.execute("delete from public.research_experiments where id = any(%s)", (list(ids.values()),))
        left = conn.execute(
            "select count(*) from public.research_robustness_reports where experiment_id = any(%s)",
            (list(ids.values()),),
        ).fetchone()[0]
        assert left == 0
        conn.execute("delete from public.research_robustness_reports where experiment_ids && %s::uuid[]",
                     (list(ids.values()),))
        conn.execute("delete from public.historical_candles where exchange = %s", (EXCHANGE,))
