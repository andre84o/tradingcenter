"""Regression: prospectively recovered paper cohorts contain Decimal evidence."""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from psycopg.types.json import Jsonb

from app.services.strategy_candidate_repository import (
    PostgresStrategyCandidateRepository,
    _candidate_json_safe,
)


def test_decimal_candidate_evidence_is_json_serializable_without_precision_loss():
    identifier = uuid4()
    observed = datetime(2026, 10, 19, tzinfo=timezone.utc)
    original = {
        "risk": Decimal("0.000000000012345678901"),
        "cohort": [{"score": Decimal("-1.230000")}, identifier, observed],
    }
    normalized = _candidate_json_safe(original)
    round_trip = json.loads(json.dumps(normalized))
    # Decimal.__str__ may use scientific notation; that is still exact.
    assert isinstance(round_trip["risk"], str)
    assert Decimal(round_trip["risk"]) == original["risk"]
    assert round_trip["cohort"] == [
        {"score": "-1.230000"},
        str(identifier),
        observed.isoformat(),
    ]
    assert isinstance(original["risk"], Decimal)
    assert isinstance(original["cohort"][0]["score"], Decimal)


def test_post_trade_candidate_persists_nested_decimal_evidence_without_db(monkeypatch):
    analysis_run = uuid4()
    candidate_id = uuid4()
    evidence = {
        "source_analysis_run_id": str(analysis_run),
        "prospective": {"confidence": Decimal("0.1234567890123456789")},
    }
    hypothesis = {"threshold": Decimal("0.000001")}
    genome = {"weights": [Decimal("0.70"), {"epsilon": Decimal("0.001")}]}
    captured = {}

    class FakeCursor:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def execute(self, query, params=None):
            if "insert into public.strategy_candidates" in query:
                assert params is not None
                json_payloads = [item.obj for item in params if isinstance(item, Jsonb)]
                assert len(json_payloads) == 3
                # Exactly the serialization psycopg expects to succeed.
                for payload in json_payloads:
                    json.dumps(payload)
                captured["payloads"] = json_payloads

        async def fetchone(self):
            if "payloads" not in captured:
                return None
            return {"id": candidate_id, "origin_type": "post_trade", "status": "draft"}

    class FakeConnection:
        def cursor(self):
            return FakeCursor()

    @asynccontextmanager
    async def fake_connection():
        yield FakeConnection()

    repository = PostgresStrategyCandidateRepository(
        database_url="postgresql://unused.invalid/test"
    )
    monkeypatch.setattr(repository, "_connection", fake_connection)

    result, created = asyncio.run(repository.create_post_trade_candidate(
        candidate_id=candidate_id,
        source_analysis_run_id=analysis_run,
        title="Recovered faithful cohort",
        strategy_type="weighted_signal_v1",
        lineage="momentum-day",
        hypothesis=hypothesis,
        evidence=evidence,
        genome=genome,
    ))

    assert created is True
    assert result["id"] == candidate_id
    persisted_hypothesis, persisted_genome, persisted_evidence = captured["payloads"]
    assert persisted_hypothesis["threshold"] == "0.000001"
    assert persisted_genome["weights"] == ["0.70", {"epsilon": "0.001"}]
    assert persisted_evidence["prospective"]["confidence"] == "0.1234567890123456789"
    assert isinstance(evidence["prospective"]["confidence"], Decimal)
    assert isinstance(genome["weights"][0], Decimal)
