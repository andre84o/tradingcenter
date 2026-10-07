import asyncio
import os
from decimal import Decimal
from uuid import uuid4

import pytest

from app.domain.models import TradeAction
from app.services.colony_repository import ColonyRepositoryError
from app.services.postgres_repositories import (
    PostgresColonyRepository,
    PostgresIntelligenceRepository,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def test_agent_decisions_allow_fresh_contexts_in_same_intelligence_run() -> None:
    asyncio.run(_exercise_runtime_context_uniqueness())


async def _exercise_runtime_context_uniqueness() -> None:
    assert DATABASE_URL is not None
    colony = PostgresColonyRepository(database_url=DATABASE_URL)
    intelligence = PostgresIntelligenceRepository(
        database_url=DATABASE_URL
    )

    lineage = f"runtime-context-{uuid4().hex[:10]}"
    symbol = f"CTX{uuid4().hex[:6].upper()}/USD"
    agents = await colony.ensure_seed_agents(
        seed_genomes=[
            {
                "lineage": lineage,
                "trading_style": "day",
                "component_weights": {},
                "timeframe_weights": {},
            }
        ],
        birth_capital_usd=Decimal("1000"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )
    agent = next(row for row in agents if row["lineage"] == lineage)

    run_id = await intelligence.create_run(
        exchange="kraken",
        symbols=[symbol],
        quant_snapshot_ids=[],
        quant_context={symbol: {}},
    )

    def snapshot(fingerprint: str) -> dict:
        return {
            "runtime_decision_context": {
                "version": "runtime-decision-context-v1",
                "source_intelligence_run_id": str(run_id),
                "decision_context_fingerprint": fingerprint,
                "quant_context_fingerprint": fingerprint,
                "quant_snapshot_ids": [],
                "snapshots": [],
            }
        }

    first_id = await colony.save_decision(
        agent_id=agent["id"],
        symbol=symbol,
        action=TradeAction.HOLD,
        confidence=Decimal("0.50"),
        rationale="first fresh context",
        strategy_score=Decimal("0.10"),
        strategy_snapshot=snapshot("context-a"),
        intelligence_run_id=run_id,
        market_snapshot={},
    )
    second_id = await colony.save_decision(
        agent_id=agent["id"],
        symbol=symbol,
        action=TradeAction.HOLD,
        confidence=Decimal("0.50"),
        rationale="second fresh context",
        strategy_score=Decimal("0.20"),
        strategy_snapshot=snapshot("context-b"),
        intelligence_run_id=run_id,
        market_snapshot={},
    )

    assert first_id != second_id

    with pytest.raises(
        ColonyRepositoryError,
        match="duplicate key value",
    ):
        await colony.save_decision(
            agent_id=agent["id"],
            symbol=symbol,
            action=TradeAction.HOLD,
            confidence=Decimal("0.50"),
            rationale="duplicate same context",
            strategy_score=Decimal("0.10"),
            strategy_snapshot=snapshot("context-a"),
            intelligence_run_id=run_id,
            market_snapshot={},
        )
