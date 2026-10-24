"""P8a: venue and market type of strategy versions; no cross-venue and no
futures Champion (migration 112).

docs/multi-venue-inventory.md, "Börs och marknadstyp på strategier (P8a)".
"""
import asyncio
import os
from pathlib import Path
from uuid import uuid4

import pytest

from app.services.promotion_gate import (
    evaluate_promotion_policy,
    market_identity_rejection,
    strategy_market,
)

MIGRATION = Path("postgres/migrations/112_strategy_venue_identity.sql")
DATABASE_URL = os.getenv("TEST_DATABASE_URL")


def test_migration_112_never_backfills():
    sql = MIGRATION.read_text()
    manifest = Path("postgres/migrations/manifest.txt").read_text().split()
    assert manifest.index("112_strategy_venue_identity.sql") == (
        manifest.index("111_okx_history.sql") + 1
    )
    lowered = sql.lower()
    assert "update public." not in lowered
    # The columns are added without a default (existing rows stay NULL)
    # before the default for new rows is set.
    assert lowered.index("add column if not exists venue text,") < lowered.index(
        "alter column venue set default 'kraken'"
    )
    assert "before insert on public.champion_history" in lowered


def test_null_is_kraken_spot():
    assert strategy_market() == "kraken:SPOT"
    assert strategy_market(None, None) == strategy_market("kraken", "SPOT")
    assert strategy_market("OKX", "futures") == "okx:FUTURES"


@pytest.mark.parametrize(
    "challenger, champion, reason",
    [
        ("kraken:SPOT", "kraken:SPOT", None),
        ("okx:SPOT", "kraken:SPOT", "champion_market_mismatch"),
        ("kraken:SPOT", "okx:SPOT", "champion_market_mismatch"),
        ("okx:FUTURES", "okx:FUTURES", "futures_champion_requires_owner_decision"),
        ("okx:FUTURES", "kraken:SPOT", "futures_champion_requires_owner_decision"),
    ],
)
def test_identity_rejection(challenger, champion, reason):
    assert market_identity_rejection(
        challenger_market=challenger, champion_market=champion
    ) == reason


def _policy(**markets):
    return evaluate_promotion_policy(
        champion_metrics={},
        challenger_metrics={},
        comparison_metrics={},
        **markets,
    )


def test_gate_rejects_before_weighing_any_evidence():
    futures = _policy(challenger_market="okx:FUTURES", champion_market="kraken:SPOT")
    assert futures["decision"] == "REJECTED"
    assert futures["reason_codes"] == ["futures_champion_requires_owner_decision"]
    assert futures["checks"]["challenger_market"] == "okx:FUTURES"
    mismatch = _policy(challenger_market="okx:SPOT")
    assert mismatch["primary_reason_code"] == "champion_market_mismatch"


def test_kraken_spot_policy_is_unchanged():
    before = _policy()
    explicit = _policy(challenger_market="kraken:SPOT", champion_market="kraken:SPOT")
    assert before["decision"] == explicit["decision"]
    assert before["reason_codes"] == explicit["reason_codes"]
    assert "futures_champion_requires_owner_decision" not in before["reason_codes"]
    assert "champion_market_mismatch" not in before["reason_codes"]


@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_postgres_trigger_guards_every_champion_writer():
    """One rolled-back transaction."""
    from psycopg import AsyncConnection
    from psycopg.errors import CheckViolation, RaiseException
    from psycopg.rows import dict_row

    async def run():
        conn = await AsyncConnection.connect(DATABASE_URL, row_factory=dict_row)
        try:
            tag = uuid4().hex[:8]

            async def version(name, venue="__default__", market=None):
                if venue == "__default__":
                    row = await (await conn.execute(
                        """
                        insert into public.strategy_versions (lineage, version, strategy_type)
                        values (%s, 'v1', 'weighted_signal_v1') returning id, venue, market_type
                        """,
                        (f"{name}-{tag}",),
                    )).fetchone()
                else:
                    row = await (await conn.execute(
                        """
                        insert into public.strategy_versions (
                          lineage, version, strategy_type, venue, market_type
                        ) values (%s, 'v1', 'weighted_signal_v1', %s, %s)
                        returning id, venue, market_type
                        """,
                        (f"{name}-{tag}", venue, market),
                    )).fetchone()
                return row

            default = await version("default")
            assert (default["venue"], default["market_type"]) == ("kraken", "SPOT")
            legacy = await version("legacy", None, None)
            okx_spot = await version("okx-spot", "okx", "SPOT")
            futures = await version("futures", "okx", "FUTURES")

            async def champion(version_id, previous=None, action="rollback"):
                await conn.execute(
                    """
                    insert into public.champion_history (
                      strategy_version_id, previous_champion_version_id, action
                    ) values (%s, %s, %s)
                    """,
                    (version_id, previous, action),
                )

            async def refused(coro, code):
                await conn.execute("savepoint s")
                with pytest.raises(RaiseException, match=code):
                    await coro
                await conn.execute("rollback to savepoint s")

            # NULL (legacy) and explicit Kraken SPOT are the same market.
            await champion(legacy["id"], action="seeded")
            await champion(default["id"], previous=legacy["id"])
            await refused(
                champion(okx_spot["id"], previous=default["id"]),
                "CHAMPION_MARKET_MISMATCH",
            )
            await refused(
                champion(futures["id"], action="seeded"),
                "FUTURES_CHAMPION_REQUIRES_OWNER_DECISION",
            )

            await conn.execute("savepoint s")
            with pytest.raises(CheckViolation):
                await version("kraken-futures", "kraken", "FUTURES")
            await conn.execute("rollback to savepoint s")
        finally:
            await conn.rollback()
            await conn.close()

    asyncio.run(run())
