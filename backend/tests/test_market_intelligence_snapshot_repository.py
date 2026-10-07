import asyncio
import os
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from psycopg import AsyncConnection

from app.services.market_intelligence_snapshot import (
    build_market_intelligence_snapshot,
)
from app.services.market_intelligence_snapshot_repository import (
    PostgresMarketIntelligenceSnapshotRepository,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def test_market_intelligence_snapshot_repository_is_immutable() -> None:
    asyncio.run(_exercise_market_intelligence_snapshot_repository())


async def _exercise_market_intelligence_snapshot_repository() -> None:
    assert DATABASE_URL is not None
    repository = PostgresMarketIntelligenceSnapshotRepository(
        database_url=DATABASE_URL
    )
    now = datetime.now(timezone.utc)
    suffix = uuid4().hex[:8]
    snapshot = build_market_intelligence_snapshot(
        symbols=["BTC/USD", "ETH/USD"],
        news_context={
            "market_regime": "neutral",
            "event_risk": 0.0,
            "event_risk_level": "none",
            "summary": f"CI snapshot {suffix}",
            "events": [],
        },
        macro_context={
            "schema_version": "fred-macro-pit-v1",
            "provider": "fred",
            "point_in_time": True,
            "requested_as_of_date": now.date().isoformat(),
            "vintage_date": now.date().isoformat(),
            "available": True,
            "partial": False,
            "series_count": 1,
            "series": {
                f"CI{suffix}": {
                    "date": now.date().isoformat(),
                    "value": 1.0,
                }
            },
            "errors": {},
        },
        observed_at=now,
        available_at=now,
    )

    persisted, created = await repository.save_snapshot(
        snapshot=snapshot
    )
    assert created is True
    assert persisted["snapshot_fingerprint"] == (
        snapshot["snapshot_fingerprint"]
    )
    assert not any(persisted["authority"].values())

    reused, created_again = await repository.save_snapshot(
        snapshot=snapshot
    )
    assert created_again is False
    assert reused["id"] == persisted["id"]

    latest = await repository.get_latest_fresh(
        max_age_seconds=60
    )
    assert latest is not None
    assert latest["id"] == persisted["id"]
    assert latest["is_fresh"] is True

    conn = await AsyncConnection.connect(DATABASE_URL)
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                insert into public.intelligence_runs (
                  exchange,
                  symbols,
                  status
                )
                values (
                  'kraken',
                  array['BTC/USD','ETH/USD'],
                  'running'
                )
                returning id
                """
            )
            run_row = await cur.fetchone()
            assert run_row is not None
            intelligence_run_id = run_row[0]
        await conn.commit()

        link = await repository.link_intelligence_run(
            intelligence_run_id=intelligence_run_id,
            snapshot_id=persisted["id"],
        )
        assert link["snapshot_id"] == persisted["id"]
        repeated_link = await repository.link_intelligence_run(
            intelligence_run_id=intelligence_run_id,
            snapshot_id=persisted["id"],
        )
        assert repeated_link["snapshot_id"] == persisted["id"]

        async with conn.cursor() as cur:
            with pytest.raises(Exception):
                await cur.execute(
                    """
                    update public.intelligence_market_intelligence_snapshots
                    set snapshot_id = %s
                    where intelligence_run_id = %s
                    """,
                    (
                        persisted["id"],
                        intelligence_run_id,
                    ),
                )
            await conn.rollback()

            with pytest.raises(Exception):
                await cur.execute(
                    """
                    update public.market_intelligence_snapshots
                    set schema_version = 'mutated'
                    where id = %s
                    """,
                    (persisted["id"],),
                )
            await conn.rollback()

            with pytest.raises(Exception):
                await cur.execute(
                    """
                    insert into public.market_intelligence_snapshots (
                      schema_version,
                      observed_at,
                      available_at,
                      symbols,
                      snapshot_fingerprint,
                      execution_authority
                    )
                    values (
                      'ci-invalid',
                      now(),
                      now(),
                      array['BTC/USD'],
                      %s,
                      true
                    )
                    """,
                    ("e" * 64,),
                )
            await conn.rollback()
    finally:
        await conn.close()
