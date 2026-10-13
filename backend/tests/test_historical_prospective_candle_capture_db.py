"""Database integration: append-only prospective capture from immutable source.

Uses disposable TEST_DATABASE_URL only. No live market, research job or trade.
"""
from __future__ import annotations

import asyncio
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.services.historical_prospective_candle_capture import (
    SOURCE, PostgresProspectiveCandleCaptureRepository,
)

DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DB, reason="TEST_DATABASE_URL not configured")


async def frozen_provenance(*, opened: datetime, interval: int,
                            high: str = "102") -> None:
    assert DB
    async with await AsyncConnection.connect(DB) as conn:
        await conn.execute(
            """
            select public.record_finalized_candle_version(
              'market_candles', '', 'kraken', 'BTC/USD',
              %s, %s, 100, %s, 99, 101, 100.5, 2.5, 4, now()
            )
            """,
            (interval, opened, high),
        )


async def historical_row(*, opened: datetime, interval: int):
    assert DB
    async with await AsyncConnection.connect(
        DB, row_factory=dict_row,
    ) as conn:
        cur = await conn.execute(
            """
            select open, high, low, close, volume_base, trade_count, source
            from public.historical_candles
            where exchange = 'kraken' and symbol = 'BTC/USD'
              and interval_minutes = %s and open_time = %s
            """,
            (interval, opened),
        )
        return await cur.fetchone()


def test_real_postgres_capture_idempotent_and_correction_conflict():
    async def run():
        assert DB
        now = datetime.now(timezone.utc)
        minute = now.replace(second=0, microsecond=0)
        five = minute - timedelta(minutes=minute.minute % 5 + 10)
        one = minute - timedelta(minutes=8)
        await frozen_provenance(opened=one, interval=1)
        await frozen_provenance(opened=five, interval=5)
        capture = PostgresProspectiveCandleCaptureRepository(
            database_url=DB
        )
        # DB-assigned immutable source rows already persisted before now.
        start = minute - timedelta(days=1)
        first = await capture.capture_recent(
            symbol="BTC/USD", independent_start=start,
            now=datetime.now(timezone.utc),
        )
        assert first["seen"] == 2
        assert first["inserted"] == 2
        assert first["existing"] == 0

        again = await capture.capture_recent(
            symbol="BTC/USD", independent_start=start,
            now=datetime.now(timezone.utc),
        )
        assert again == {"seen": 2, "inserted": 0, "existing": 2}
        assert (await historical_row(opened=one, interval=1))["source"] == SOURCE
        assert (await historical_row(opened=five, interval=5))["source"] == SOURCE

        # Later finalized correction must fail closed. It may not silently
        # overwrite a frozen prospective research row.
        await frozen_provenance(opened=one, interval=1, high="103")
        with pytest.raises(ValueError, match="version_conflict"):
            await capture.capture_recent(
                symbol="BTC/USD", independent_start=start,
                now=datetime.now(timezone.utc),
            )
        assert (await historical_row(opened=one, interval=1))["high"] == (
            Decimal("102")
        )
        assert (await historical_row(opened=five, interval=5))["high"] == (
            Decimal("102")
        )

    asyncio.run(run())
