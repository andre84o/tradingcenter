import asyncio
import os
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.services.venue_observer_repository import (
    PostgresVenueObserverRepository,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def test_postgres_venue_observer_repository_round_trip() -> None:
    asyncio.run(_exercise_repository())


async def _exercise_repository() -> None:
    assert DATABASE_URL is not None

    repository = PostgresVenueObserverRepository(
        database_url=DATABASE_URL
    )
    suffix = str(uuid4()).replace("-", "")[:8]
    instrument = f"TST{suffix}-USDT"

    row = {
        "venue": "okx",
        "instrument_id": instrument,
        "base_asset": f"TST{suffix}",
        "quote_asset": "USDT",
        "observed_at": datetime(
            2026,
            10,
            7,
            10,
            0,
            tzinfo=timezone.utc,
        ),
        "bbo_observed_at": datetime(
            2026,
            10,
            7,
            10,
            0,
            tzinfo=timezone.utc,
        ),
        "book_observed_at": datetime(
            2026,
            10,
            7,
            10,
            0,
            tzinfo=timezone.utc,
        ),
        "best_bid": Decimal("100"),
        "best_ask": Decimal("100.1"),
        "mid_price": Decimal("100.05"),
        "spread_quote": Decimal("0.1"),
        "spread_bps": Decimal(
            "9.9950024987506247"
        ),
        "bid_size_base": Decimal("1.5"),
        "ask_size_base": Decimal("0.5"),
        "bid_depth_quote": Decimal("349.8"),
        "ask_depth_quote": Decimal("350.65"),
        "depth_levels": 2,
        "bids": [
            ["100", "1.5"],
            ["99.9", "2"],
        ],
        "asks": [
            ["100.1", "0.5"],
            ["100.2", "3"],
        ],
        "source": "okx_ws_v5_bbo_books5",
        "provenance": {
            "descriptive_only": True,
            "execution_authority": False,
        },
    }

    await repository.save_observation(row)

    conn = await AsyncConnection.connect(
        DATABASE_URL,
        row_factory=dict_row,
    )
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                select *
                from public.venue_market_observations
                where venue = 'okx'
                  and instrument_id = %s
                """,
                (instrument,),
            )
            saved = await cur.fetchone()

            assert saved is not None
            assert saved["best_bid"] == Decimal("100")
            assert saved["best_ask"] == Decimal("100.1")
            assert saved["depth_levels"] == 2
            assert saved["bids"] == row["bids"]
            assert saved["asks"] == row["asks"]
            assert (
                saved["provenance"]["execution_authority"]
                is False
            )

            await cur.execute(
                """
                delete from public.venue_market_observations
                where venue = 'okx'
                  and instrument_id = %s
                """,
                (instrument,),
            )
        await conn.commit()
    finally:
        await conn.close()
