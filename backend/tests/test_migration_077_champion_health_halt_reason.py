import asyncio
import os
import re
from pathlib import Path
from uuid import uuid4

import pytest
from psycopg import AsyncConnection, errors
from psycopg.rows import dict_row

from app.services.champion_health_halt import (
    CHAMPION_HEALTH_HALT_REASON_CODE,
)
from app.services.knowledge_bank import canonical_fingerprint


MIGRATION = Path("postgres/migrations/077_champion_health_halt_reason.sql")
DATABASE_URL = os.getenv("TEST_DATABASE_URL")


def test_migration_widens_constraint_to_exact_halt_shape() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")
    lowered = sql.lower()

    assert "drop constraint if exists agents_execution_halt_reason_check" in lowered
    assert "add constraint agents_execution_halt_reason_check" in lowered
    for legacy in ("TECHNICAL_FAILURE", "DATA_INTEGRITY_FAILURE", "MANUAL_SAFETY_STOP"):
        assert f"'{legacy}'" in sql
    pattern = re.search(r"~ '(\^CHAMPION_HEALTH_DEGRADED_V1:[^']+)'", sql)
    assert pattern is not None
    regex = re.compile(pattern.group(1))
    produced = f"{CHAMPION_HEALTH_HALT_REASON_CODE}:{canonical_fingerprint({'x': 1})}"
    assert regex.match(produced)
    assert not regex.match(f"{CHAMPION_HEALTH_HALT_REASON_CODE}:")
    assert not regex.match(f"{CHAMPION_HEALTH_HALT_REASON_CODE}:not-a-hash")
    # Nothing is dropped, updated or deleted besides the constraint swap.
    assert "delete from" not in lowered
    assert "update public.agents" not in lowered
    assert "drop table" not in lowered


def test_manifest_lists_migration_in_order() -> None:
    manifest = [
        line.strip()
        for line in Path("postgres/migrations/manifest.txt").read_text(
            encoding="utf-8"
        ).splitlines()
        if line.strip() and not line.startswith("#")
    ]
    index = manifest.index(MIGRATION.name)
    assert manifest[index - 1] == "076_autonomous_strategy_evolution.sql"


@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_database_accepts_champion_halt_reason_and_rejects_garbage() -> None:
    with pytest.raises(_Rollback):
        asyncio.run(_exercise())


async def _exercise() -> None:
    assert DATABASE_URL is not None
    valid = f"{CHAMPION_HEALTH_HALT_REASON_CODE}:{canonical_fingerprint({'t': 1})}"
    async with await AsyncConnection.connect(
        DATABASE_URL, row_factory=dict_row
    ) as conn:
        async with conn.transaction():
            agent_id = uuid4()
            await conn.execute(
                """
                insert into public.agents (
                  id, lineage, model_provider, model_name, birth_capital_usd,
                  gross_equity_usd, net_equity_usd, peak_net_equity_usd,
                  execution_halted, execution_halt_reason
                )
                values (%s, 'momentum-day', 'python', 'weighted', 1000,
                        1000, 1000, 1000, true, %s)
                """,
                (agent_id, valid),
            )
            cur = await conn.execute(
                "select execution_halt_reason from public.agents where id = %s",
                (agent_id,),
            )
            row = await cur.fetchone()
            assert row is not None and row["execution_halt_reason"] == valid
            for legacy in ("TECHNICAL_FAILURE", "MANUAL_SAFETY_STOP"):
                await conn.execute(
                    "update public.agents set execution_halt_reason = %s where id = %s",
                    (legacy, agent_id),
                )
            with pytest.raises(errors.CheckViolation):
                async with conn.transaction():
                    await conn.execute(
                        "update public.agents set execution_halt_reason = %s where id = %s",
                        (f"{CHAMPION_HEALTH_HALT_REASON_CODE}:nope", agent_id),
                    )
            # Roll back every write: the test leaves no agent behind.
            raise _Rollback


class _Rollback(Exception):
    pass
