import asyncio
import os
from uuid import uuid4

import pytest
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.decision_provenance_repository import (
    PostgresDecisionProvenanceRepository,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def test_decision_provenance_repository_fails_closed_for_legacy_decision() -> None:
    asyncio.run(_exercise_decision_provenance_repository())


async def _exercise_decision_provenance_repository() -> None:
    assert DATABASE_URL is not None
    suffix = uuid4().hex[:10]
    conn = await AsyncConnection.connect(
        DATABASE_URL,
        row_factory=dict_row,
    )
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                insert into public.agents (
                  lineage,
                  model_provider,
                  model_name,
                  birth_capital_usd,
                  gross_equity_usd,
                  net_equity_usd,
                  peak_net_equity_usd,
                  genome
                )
                values (
                  %s,
                  'python',
                  'ci',
                  1000,
                  1000,
                  1000,
                  1000,
                  %s
                )
                returning id
                """,
                (
                    f"ci-provenance-{suffix}",
                    Jsonb({"strategy_type": "weighted_signal_v1"}),
                ),
            )
            agent = await cur.fetchone()
            assert agent is not None

            await cur.execute(
                """
                insert into public.agent_decisions (
                  agent_id,
                  symbol,
                  action,
                  confidence,
                  rationale_summary,
                  market_snapshot,
                  strategy_score,
                  strategy_snapshot
                )
                values (
                  %s,
                  'ETH/USD',
                  'hold',
                  0.5,
                  'ci provenance',
                  %s,
                  0,
                  %s
                )
                returning id
                """,
                (
                    agent["id"],
                    Jsonb({"price_usd": "100"}),
                    Jsonb({"test": True}),
                ),
            )
            decision = await cur.fetchone()
            assert decision is not None
        await conn.commit()
    finally:
        await conn.close()

    repository = PostgresDecisionProvenanceRepository(
        database_url=DATABASE_URL
    )
    result = await repository.get_decision_provenance(
        decision_id=decision["id"]
    )
    assert result is not None
    assert result["decision"]["id"] == decision["id"]
    assert result["decision"]["lineage"] == (
        f"ci-provenance-{suffix}"
    )
    assert result["strategy_provenance"]["strategy_version"] is None
    assert (
        result["strategy_provenance"]["knowledge_usage_semantics"]
        == "not_recorded_for_runtime_decision"
    )
    assert (
        result["integrity"]["knowledge_runtime_consumption_proven"]
        is False
    )
    assert (
        result["integrity"]["knowledge_strategy_provenance_proven"]
        is False
    )
    assert result["integrity"]["runtime_intelligence_linked"] is False
    assert result["integrity"]["risk_evaluation_linked"] is False
    assert result["integrity"]["trade_linked"] is False
    assert result["integrity"]["outcome_linked"] is False
