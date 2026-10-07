import asyncio
import os
from uuid import uuid4

import pytest
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.paper_experiment_repository import (
    PostgresPaperExperimentRepository,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def test_paper_experiment_repository_enforces_variant_identity() -> None:
    asyncio.run(_exercise_paper_experiment_repository())


async def _insert_agent(
    conn: AsyncConnection,
    *,
    suffix: str,
):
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
            values (%s, 'python', 'ci', 1000, 1000, 1000, 1000, %s)
            returning id
            """,
            (
                f"ci-paper-experiment-{suffix}",
                Jsonb({"strategy_type": "weighted_signal_v1"}),
            ),
        )
        row = await cur.fetchone()
        assert row is not None
        return row["id"]


async def _insert_decision(
    conn: AsyncConnection,
    *,
    agent_id,
):
    async with conn.cursor() as cur:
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
              'BTC/USD',
              'hold',
              0.5,
              'ci experiment exposure',
              '{}'::jsonb,
              0,
              '{}'::jsonb
            )
            returning id
            """,
            (agent_id,),
        )
        row = await cur.fetchone()
        assert row is not None
        return row["id"]


async def _exercise_paper_experiment_repository() -> None:
    assert DATABASE_URL is not None
    suffix = uuid4().hex[:10]
    repository = PostgresPaperExperimentRepository(
        database_url=DATABASE_URL
    )

    experiment, created = await repository.create_experiment(
        experiment_key=f"ci-entry-cash-{suffix}",
        name=f"CI entry cash {suffix}",
        hypothesis="Frozen sizing variants stay isolated.",
        assignment_salt=f"ci-salt-{suffix}",
        variants=[
            {
                "key": "control",
                "weight": 1,
                "parameters": {"entry_cash_pct": "0.08"},
            },
            {
                "key": "treatment",
                "weight": 1,
                "parameters": {"entry_cash_pct": "0.10"},
            },
        ],
        metrics_contract={
            "primary": "economic_pnl_after_entry_ai_cost_usd"
        },
    )
    assert created is True
    assert experiment["status"] == "DRAFT"
    assert not any(experiment["authority"].values())

    conn = await AsyncConnection.connect(
        DATABASE_URL,
        row_factory=dict_row,
    )
    try:
        agent_id = await _insert_agent(conn, suffix=suffix)
        other_agent_id = await _insert_agent(
            conn,
            suffix=f"{suffix}-other",
        )
        await conn.commit()

        assignment = await repository.assign_agent(
            experiment_id=experiment["id"],
            agent_id=agent_id,
        )
        repeated = await repository.assign_agent(
            experiment_id=experiment["id"],
            agent_id=agent_id,
        )
        assert repeated["id"] == assignment["id"]
        assert repeated["variant_key"] == assignment["variant_key"]
        assert assignment["variant_key"] in {
            "control",
            "treatment",
        }

        await repository.append_event(
            experiment_id=experiment["id"],
            event_type="started",
            details={"test": True},
        )
        running = await repository.get_experiment(
            experiment_id=experiment["id"]
        )
        assert running is not None
        assert running["status"] == "RUNNING"

        decision_id = await _insert_decision(
            conn,
            agent_id=agent_id,
        )
        await conn.commit()

        inserted = await repository.record_decision_exposures(
            agent_id=agent_id,
            decision_id=decision_id,
            context_snapshot={"test": True},
        )
        assert inserted == 1
        assert (
            await repository.record_decision_exposures(
                agent_id=agent_id,
                decision_id=decision_id,
                context_snapshot={"test": True},
            )
            == 0
        )

        detail = await repository.get_experiment(
            experiment_id=experiment["id"]
        )
        assert detail is not None
        row = next(
            item
            for item in detail["variant_metrics"]
            if item["variant_key"] == assignment["variant_key"]
        )
        assert row["assignments"] == 1
        assert row["exposures"] == 1
        assert row["outcomes"] == 0

        async with conn.cursor() as cur:
            with pytest.raises(Exception):
                await cur.execute(
                    """
                    insert into public.paper_experiment_assignments (
                      experiment_id,
                      agent_id,
                      variant_key,
                      assignment_fingerprint
                    )
                    values (%s, %s, 'not-defined', %s)
                    """,
                    (
                        experiment["id"],
                        other_agent_id,
                        "f" * 64,
                    ),
                )
            await conn.rollback()

            wrong_variant = (
                "treatment"
                if assignment["variant_key"] == "control"
                else "control"
            )
            second_decision_id = await _insert_decision(
                conn,
                agent_id=agent_id,
            )
            await conn.commit()

            with pytest.raises(Exception):
                await cur.execute(
                    """
                    insert into public.paper_experiment_exposures (
                      experiment_id,
                      assignment_id,
                      agent_id,
                      decision_id,
                      variant_key,
                      context_snapshot
                    )
                    values (%s, %s, %s, %s, %s, '{}'::jsonb)
                    """,
                    (
                        experiment["id"],
                        assignment["id"],
                        agent_id,
                        second_decision_id,
                        wrong_variant,
                    ),
                )
            await conn.rollback()

            with pytest.raises(Exception):
                await cur.execute(
                    """
                    update public.paper_experiments
                    set name = 'mutated'
                    where id = %s
                    """,
                    (experiment["id"],),
                )
            await conn.rollback()
    finally:
        await conn.close()
