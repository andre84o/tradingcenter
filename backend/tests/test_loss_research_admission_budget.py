"""Persistent, transactional research admission limits without historical replay.

No network, broker, or database is required; fake cursors prove the SQL
admission gate and candidate queue response. Tests do not run backtests.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest

from app.services.closed_learning_evolution_repository import (
    ClosedLearningEvolutionRepositoryError,
    PostgresClosedLearningEvolutionRepository,
)


class Cursor:
    def __init__(self, *, pending=0, recent=0, trigger=None, existing=None):
        self.pending = pending
        self.recent = recent
        self.trigger = trigger or "loss_only_cost_aware_entry_quality_v1"
        self.existing = existing
        self.sql = []
        self.current = ""

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def execute(self, query, params=()):
        self.current = query
        self.sql.append((query, params))

    async def fetchone(self):
        if "where evolution_track = 'parameter_genome'" in self.current:
            return self.existing
        if "as trigger" in self.current:
            return {"trigger": self.trigger}
        if "as pending_parameter_runs" in self.current:
            return {
                "pending_parameter_runs": self.pending,
                "recent_loss_only_runs": self.recent,
            }
        if "returning *" in self.current:
            return {
                "id": uuid4(),
                "evolution_track": "parameter_genome",
            }
        return None


class Connection:
    def __init__(self, cursor):
        self.c = cursor

    def cursor(self):
        return self.c


def fake_repository(cursor):
    repo = PostgresClosedLearningEvolutionRepository(
        database_url="postgresql://unused/test",
    )

    @asynccontextmanager
    async def connection():
        yield Connection(cursor)

    repo._connection = connection
    return repo


async def enqueue(repo, **extras):
    return await repo.enqueue_parameter_run(
        source_candidate_id=uuid4(),
        trigger_fingerprint=uuid4().hex,
        synthesis_fingerprint=uuid4().hex,
        hypothesis_identity_fingerprint=uuid4().hex,
        **extras,
    )


@pytest.mark.parametrize(
    "pending,recent,expected_reason",
    [
        (1, 0, "parameter_research_already_pending"),
        (0, 1, "loss_research_24h_budget_exhausted"),
        (2, 2, "parameter_research_already_pending"),
    ],
)
def test_loss_only_quota_prevents_enqueuing_research(pending, recent, expected_reason):
    cursor = Cursor(pending=pending, recent=recent)
    result = asyncio.run(enqueue(
        fake_repository(cursor), loss_only_admission=True,
    ))
    assert result["quota_blocked"] is True
    assert result["reason"] == expected_reason
    assert not any("insert into public.closed_learning_evolution_runs" in q
                   for q, _ in cursor.sql)
    assert any("closed-learning-loss-research-admission-v1" in str(params)
               for _, params in cursor.sql)
    quota_sql = [q for q, _ in cursor.sql if "as pending_parameter_runs" in q]
    assert len(quota_sql) == 1
    assert "now() - interval '24 hours'" in quota_sql[0]


def test_one_available_loss_slot_is_admitted_once_by_sql_protocol():
    cursor = Cursor(pending=0, recent=0)
    result = asyncio.run(enqueue(
        fake_repository(cursor), loss_only_admission=True,
    ))
    assert result["reused"] is False
    assert result["evolution_track"] == "parameter_genome"
    assert sum("insert into public.closed_learning_evolution_runs" in q
               for q, _ in cursor.sql) == 1


def test_disabled_admission_does_not_limit_other_evolution_paths():
    cursor = Cursor(pending=3, recent=9)
    result = asyncio.run(enqueue(fake_repository(cursor)))
    assert result["reused"] is False
    assert not any("as pending_parameter_runs" in q for q, _ in cursor.sql)


def test_loss_slot_requires_persisted_approved_research_trigger():
    cursor = Cursor(trigger="anything_else")
    with pytest.raises(
        ClosedLearningEvolutionRepositoryError,
        match="verified loss research trigger",
    ):
        asyncio.run(enqueue(fake_repository(cursor), loss_only_admission=True))
    assert not any("insert into public.closed_learning_evolution_runs" in q
                   for q, _ in cursor.sql)


def test_existing_hypothesis_is_reused_even_when_budget_exhausted():
    row = {"id": uuid4(), "status": "completed"}
    cursor = Cursor(pending=1, recent=1, existing=row)
    result = asyncio.run(enqueue(
        fake_repository(cursor), loss_only_admission=True,
    ))
    assert result["reused"] is True
    assert result["id"] == row["id"]
    assert not any("as pending_parameter_runs" in q for q, _ in cursor.sql)
