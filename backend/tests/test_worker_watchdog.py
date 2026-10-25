import asyncio
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from psycopg import AsyncConnection

from app.services.worker_health import configured_worker_units
from app.workers import watchdog


DATABASE_URL = os.getenv("TEST_DATABASE_URL")


def _settings(**overrides):
    values = {
        "database_backend": "postgres",
        "database_url": DATABASE_URL or "postgresql://unused",
        "market_data_provider": "watchdog-ci",
        "market_data_symbol_list": ["BTC/USD"],
        "analysis_timeframe_list": [1],
        "market_data_poll_seconds": 60,
        "quant_poll_seconds": 60,
        "entry_market_reference_max_age_seconds": 10,
        "realtime_price_stale_seconds": 30,
        "realtime_price_persist_seconds": 1.0,
        "realtime_execution_enabled": True,
        "market_intel_snapshot_enabled": False,
        "market_intel_snapshot_max_age_seconds": 1800,
        "learning_enabled": True,
        "research_learning_enabled": True,
        "paper_shadow_enabled": True,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_configured_worker_units_follow_runtime_flags() -> None:
    settings = _settings()
    units = configured_worker_units(settings)

    assert "tradingcenter-market-data.service" in units
    assert "tradingcenter-quant.service" in units
    assert "tradingcenter-intelligence.service" in units
    assert "tradingcenter-colony.service" in units
    assert "tradingcenter-learning.service" in units
    assert "tradingcenter-research.service" in units
    assert "tradingcenter-paper-shadow.service" in units
    assert "tradingcenter-realtime-execution.service" in units
    assert "tradingcenter-market-intel.service" not in units

    minimal = configured_worker_units(
        _settings(
            learning_enabled=False,
            research_learning_enabled=False,
            paper_shadow_enabled=False,
            realtime_execution_enabled=False,
            market_intel_snapshot_enabled=False,
        )
    )
    assert minimal == (
        "tradingcenter-market-data.service",
        "tradingcenter-quant.service",
        "tradingcenter-intelligence.service",
        "tradingcenter-colony.service",
    )


def test_futures_worker_is_watched_only_while_its_flag_is_set() -> None:
    # P10: the unit is installed but not enabled; the watchdog restarts any
    # unit it watches, so it must not watch this one unless the operator
    # turned the worker on.
    unit = "tradingcenter-futures-paper.service"
    assert unit not in configured_worker_units(_settings())
    assert unit not in configured_worker_units(
        _settings(paper_futures_worker_enabled=False)
    )
    assert configured_worker_units(
        _settings(paper_futures_worker_enabled=True)
    )[-1] == unit


def test_freshness_record_classifies_fresh_stale_and_missing() -> None:
    now = datetime(2026, 10, 7, 20, 0, tzinfo=timezone.utc)

    fresh = watchdog._freshness_record(
        kind="realtime_market",
        symbol="BTC/USD",
        observed_at=now - timedelta(seconds=5),
        max_age_seconds=10,
        now=now,
    )
    stale = watchdog._freshness_record(
        kind="quant_snapshot",
        symbol="BTC/USD",
        interval_minutes=15,
        observed_at=now - timedelta(seconds=181),
        max_age_seconds=180,
        now=now,
    )
    missing = watchdog._freshness_record(
        kind="market_snapshot",
        symbol="ETH/USD",
        observed_at=None,
        max_age_seconds=180,
        now=now,
    )

    assert fresh["status"] == "healthy"
    assert fresh["age_seconds"] == 5.0
    assert stale["status"] == "stale"
    assert stale["age_seconds"] == 181.0
    assert missing["status"] == "missing"
    assert missing["age_seconds"] is None


def test_stale_data_flags_watchdog_without_runtime_restart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings()

    monkeypatch.setattr(
        watchdog,
        "get_settings",
        lambda: settings,
    )
    monkeypatch.setattr(
        watchdog,
        "configured_worker_units",
        lambda _settings: (),
    )

    async def fake_freshness(_settings):
        return [
            {
                "kind": "realtime_market",
                "status": "stale",
                "symbol": "BTC/USD",
                "age_seconds": 31.0,
                "max_age_seconds": 30,
            }
        ]

    async def forbidden_recover(_unit: str) -> bool:
        raise AssertionError(
            "freshness failure must not blindly restart a worker"
        )

    monkeypatch.setattr(
        watchdog,
        "_runtime_freshness",
        fake_freshness,
    )
    monkeypatch.setattr(
        watchdog,
        "_recover",
        forbidden_recover,
    )

    assert asyncio.run(watchdog.run_once()) == 1


@pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)
def test_postgres_runtime_freshness_reads_real_market_quant_and_realtime() -> None:
    asyncio.run(_exercise_postgres_runtime_freshness())


async def _exercise_postgres_runtime_freshness() -> None:
    assert DATABASE_URL is not None
    exchange = f"watchdog-{uuid4().hex[:10]}"
    symbol = f"WDG{uuid4().hex[:8]}/USD"
    observed_at = datetime.now(timezone.utc)

    conn = await AsyncConnection.connect(DATABASE_URL)
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                insert into public.market_snapshots (
                  exchange,
                  symbol,
                  observed_at,
                  last_price,
                  bid_price,
                  ask_price,
                  volume_24h_base,
                  vwap_24h,
                  low_24h,
                  high_24h,
                  open_24h
                )
                values (
                  %s, %s, %s,
                  100, 99, 101, 1, 100, 90, 110, 95
                )
                """,
                (exchange, symbol, observed_at),
            )
            await cur.execute(
                """
                insert into public.quant_snapshots (
                  exchange,
                  symbol,
                  interval_minutes,
                  calculated_at,
                  source_candle_open_time,
                  input_candle_count,
                  close_price,
                  rsi_14,
                  macd,
                  macd_signal,
                  macd_histogram,
                  atr_14,
                  vwap_20,
                  momentum_10_pct,
                  volatility_20_pct,
                  support_20,
                  resistance_20,
                  order_book_imbalance,
                  score,
                  bias
                )
                values (
                  %s, %s, 1, %s, %s,
                  120, 100, 50, 0, 0, 0, 1, 100,
                  0, 1, 95, 105, 0, 0, 'neutral'
                )
                """,
                (
                    exchange,
                    symbol,
                    observed_at,
                    observed_at - timedelta(minutes=1),
                ),
            )
            await cur.execute(
                """
                insert into public.realtime_market_observations (
                  exchange,
                  symbol,
                  observed_at,
                  last_price,
                  bid_price,
                  ask_price,
                  source
                )
                values (
                  %s, %s, %s, 100, 99, 101, 'ci-realtime'
                )
                """,
                (exchange, symbol, observed_at),
            )
        await conn.commit()
    finally:
        await conn.close()

    settings = _settings(
        database_url=DATABASE_URL,
        market_data_provider=exchange,
        market_data_symbol_list=[symbol],
        analysis_timeframe_list=[1],
    )

    fresh = await watchdog._runtime_freshness(
        settings,
        now=observed_at + timedelta(seconds=5),
    )
    by_kind = {
        row["kind"]: row
        for row in fresh
    }

    assert by_kind["market_snapshot"]["status"] == "healthy"
    assert by_kind["quant_snapshot"]["status"] == "healthy"
    assert by_kind["realtime_market"]["status"] == "healthy"
    assert by_kind["realtime_market"]["source"] == "ci-realtime"

    stale = await watchdog._runtime_freshness(
        settings,
        now=observed_at + timedelta(seconds=300),
    )
    assert {
        row["status"]
        for row in stale
    } == {"stale"}


@pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)
def test_postgres_futures_snapshot_freshness_only_with_the_worker_flag() -> None:
    asyncio.run(_exercise_futures_snapshot_freshness())


async def _exercise_futures_snapshot_freshness() -> None:
    assert DATABASE_URL is not None
    tag = uuid4().hex[:8].upper()
    present = f"WDG{tag}/USD:XPERP"
    absent = f"WDN{tag}/USD:XPERP"
    observed_at = datetime.now(timezone.utc)
    conn = await AsyncConnection.connect(DATABASE_URL)
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                insert into public.futures_market_snapshots (
                  venue, internal_symbol, instrument_id, price_currency,
                  mark_price, mark_observed_at, funding_status, source,
                  observed_at
                )
                values (
                  'okx', %s, %s, 'USD', 100, %s, 'no_rate_published',
                  'ci-watchdog', %s
                )
                """,
                (present, f"WDG{tag}-USD_UM_XPERP", observed_at, observed_at),
            )
        await conn.commit()
    finally:
        await conn.close()

    settings = _settings(
        database_url=DATABASE_URL,
        market_data_provider=f"watchdog-{tag.lower()}",
        realtime_execution_enabled=False,
        paper_futures_worker_enabled=True,
        okx_futures_symbol_list=[present, absent],
    )
    fresh = {
        row["symbol"]: row
        for row in await watchdog._runtime_freshness(
            settings, now=observed_at + timedelta(seconds=5)
        )
        if row["kind"] == "futures_market_snapshot"
    }
    assert fresh[present]["status"] == "healthy"
    assert fresh[present]["source"] == "okx"
    assert fresh[absent]["status"] == "missing"

    stale = {
        row["symbol"]: row
        for row in await watchdog._runtime_freshness(
            settings,
            now=observed_at
            + timedelta(seconds=watchdog.FUTURES_SNAPSHOT_MAX_AGE_SECONDS + 1),
        )
        if row["kind"] == "futures_market_snapshot"
    }
    assert stale[present]["status"] == "stale"

    off = await watchdog._runtime_freshness(
        _settings(
            database_url=DATABASE_URL,
            market_data_provider=f"watchdog-{tag.lower()}",
            realtime_execution_enabled=False,
            okx_futures_symbol_list=[present],
        ),
        now=observed_at,
    )
    assert not [
        row for row in off if row["kind"] == "futures_market_snapshot"
    ]
