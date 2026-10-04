import asyncio
import os
from uuid import uuid4

import pytest
from psycopg import AsyncConnection
from psycopg.errors import CheckViolation, RaiseException


DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def test_lifecycle_v2_schema_preserves_legacy_defaults() -> None:
    asyncio.run(_exercise_legacy_defaults())


async def _exercise_legacy_defaults() -> None:
    assert DATABASE_URL is not None
    suffix = uuid4().hex[:10]
    conn = await AsyncConnection.connect(DATABASE_URL)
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
                    peak_net_equity_usd
                )
                values (%s, 'test', 'test', 100, 100, 100, 100)
                returning
                    id,
                    lifecycle_state,
                    lifecycle_policy_version,
                    risk_policy_version,
                    execution_halted,
                    execution_halt_reason
                """,
                (f"lifecycle-schema-{suffix}",),
            )
            row = await cur.fetchone()
        await conn.commit()

        assert row is not None
        assert row[1] is None
        assert row[2] == "legacy-lifecycle-v0"
        assert row[3] == "legacy-risk-v0"
        assert row[4] is False
        assert row[5] is None
    finally:
        await conn.close()


def test_lifecycle_policy_requires_explicit_state_assignment() -> None:
    asyncio.run(_exercise_explicit_assignment())


async def _exercise_explicit_assignment() -> None:
    assert DATABASE_URL is not None
    suffix = uuid4().hex[:10]
    conn = await AsyncConnection.connect(DATABASE_URL)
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
                    peak_net_equity_usd
                )
                values (%s, 'test', 'test', 100, 100, 100, 100)
                returning id
                """,
                (f"lifecycle-assignment-{suffix}",),
            )
            agent_id = (await cur.fetchone())[0]
        await conn.commit()

        with pytest.raises(CheckViolation):
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.agents
                       set lifecycle_policy_version = 'lifecycle-policy-v1'
                     where id = %s
                    """,
                    (agent_id,),
                )
            await conn.commit()
        await conn.rollback()

        async with conn.cursor() as cur:
            await cur.execute(
                """
                update public.agents
                   set lifecycle_policy_version = 'lifecycle-policy-v1',
                       lifecycle_state = 'ACTIVE',
                       risk_policy_version = 'risk-guard-recovery-v1',
                       lifecycle_updated_at = now()
                 where id = %s
                returning
                    lifecycle_state,
                    lifecycle_policy_version,
                    risk_policy_version
                """,
                (agent_id,),
            )
            row = await cur.fetchone()
        await conn.commit()

        assert row == (
            "ACTIVE",
            "lifecycle-policy-v1",
            "risk-guard-recovery-v1",
        )
    finally:
        await conn.close()


def test_terminal_states_require_terminal_metadata() -> None:
    asyncio.run(_exercise_terminal_constraints())


async def _exercise_terminal_constraints() -> None:
    assert DATABASE_URL is not None
    suffix = uuid4().hex[:10]
    conn = await AsyncConnection.connect(DATABASE_URL)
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
                    lifecycle_policy_version,
                    lifecycle_state
                )
                values (
                    %s, 'test', 'test', 100, 100, 100, 100,
                    'lifecycle-policy-v1', 'ACTIVE'
                )
                returning id
                """,
                (f"lifecycle-terminal-{suffix}",),
            )
            agent_id = (await cur.fetchone())[0]
        await conn.commit()

        with pytest.raises(CheckViolation):
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.agents
                       set lifecycle_state = 'DEAD'
                     where id = %s
                    """,
                    (agent_id,),
                )
            await conn.commit()
        await conn.rollback()

        async with conn.cursor() as cur:
            await cur.execute(
                """
                update public.agents
                   set lifecycle_state = 'DEAD',
                       died_at = now(),
                       death_reason = 'MANUAL_PERMANENT_KILL'
                 where id = %s
                """,
                (agent_id,),
            )
        await conn.commit()
    finally:
        await conn.close()


def test_lifecycle_decisions_and_policy_migrations_are_append_only() -> None:
    asyncio.run(_exercise_append_only_audit())


async def _exercise_append_only_audit() -> None:
    assert DATABASE_URL is not None
    suffix = uuid4().hex[:10]
    conn = await AsyncConnection.connect(DATABASE_URL)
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
                    lifecycle_policy_version,
                    lifecycle_state,
                    risk_policy_version
                )
                values (
                    %s, 'test', 'test', 100, 100, 100, 100,
                    'lifecycle-policy-v1', 'ACTIVE',
                    'risk-guard-recovery-v1'
                )
                returning id
                """,
                (f"lifecycle-audit-{suffix}",),
            )
            agent_id = (await cur.fetchone())[0]

            await cur.execute(
                """
                insert into public.lifecycle_decisions (
                    agent_id,
                    from_state,
                    to_state,
                    transition_applied,
                    decision,
                    reason,
                    policy_version,
                    metrics_snapshot,
                    evidence_quality
                )
                values (
                    %s,
                    'ACTIVE',
                    'PROBATION',
                    true,
                    'ENTER_PROBATION',
                    'NEGATIVE_EDGE_EVIDENCE',
                    'lifecycle-policy-v1',
                    '{"expectancy_r": "-0.20"}'::jsonb,
                    'RELIABLE'
                )
                returning id
                """,
                (agent_id,),
            )
            decision_id = (await cur.fetchone())[0]

            await cur.execute(
                """
                insert into public.agent_policy_migrations (
                    agent_id,
                    policy_domain,
                    from_policy_version,
                    to_policy_version,
                    migrated_by,
                    reason,
                    lifecycle_state_at_migration
                )
                values (
                    %s,
                    'risk_guard',
                    'legacy-risk-v0',
                    'risk-guard-recovery-v1',
                    'test',
                    'ci verification',
                    'ACTIVE'
                )
                returning id
                """,
                (agent_id,),
            )
            migration_id = (await cur.fetchone())[0]
        await conn.commit()

        with pytest.raises(RaiseException):
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.lifecycle_decisions
                       set reason = 'rewritten'
                     where id = %s
                    """,
                    (decision_id,),
                )
            await conn.commit()
        await conn.rollback()

        with pytest.raises(RaiseException):
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    delete from public.agent_policy_migrations
                     where id = %s
                    """,
                    (migration_id,),
                )
            await conn.commit()
        await conn.rollback()
    finally:
        await conn.close()


def test_trade_learning_outcomes_have_lifecycle_r_evidence_columns() -> None:
    asyncio.run(_exercise_lifecycle_evidence_columns())


async def _exercise_lifecycle_evidence_columns() -> None:
    assert DATABASE_URL is not None
    expected = {
        "lifecycle_planned_risk_usd",
        "lifecycle_pnl_usd",
        "lifecycle_r",
        "lifecycle_metric_version",
        "lifecycle_evidence_reliable",
        "lifecycle_evidence_block_reason",
        "lifecycle_evidence_snapshot",
    }
    conn = await AsyncConnection.connect(DATABASE_URL)
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                select column_name
                  from information_schema.columns
                 where table_schema = 'public'
                   and table_name = 'trade_learning_outcomes'
                   and column_name = any(%s)
                """,
                (list(expected),),
            )
            actual = {row[0] for row in await cur.fetchall()}

        assert actual == expected
    finally:
        await conn.close()
