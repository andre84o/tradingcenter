import asyncio
from uuid import uuid4

from app.domain.models import TradeAction
from app.services.postgres_repositories import PostgresColonyRepository


def test_feature_history_audit_repository_persists_full_contract() -> None:
    async def exercise():
        repository = PostgresColonyRepository(
            database_url="postgresql://unused"
        )
        captured = {}

        async def fake_execute(query, params=()):
            captured["query"] = query
            captured["params"] = params

        repository._execute = fake_execute
        decision_id = uuid4()
        audit = {
            "activation_id": 7,
            "strategy_version_id": str(uuid4()),
            "runtime_contract_version": (
                "paper-feature-history-runtime-contract-v1"
            ),
            "feature_engine_version": "research-feature-engine-v2",
            "feature_history_schema_version": "feature-history-schema-v1",
            "history_requirement_fingerprint": "a" * 64,
            "feature_history_fingerprint": "b" * 64,
            "feature_history_source": (
                "public.finalized_feature_history_candles"
            ),
            "feature_history_build_duration_ms": "1.250000",
            "timeframes": {
                "15": {
                    "candle_count": 6,
                    "quant_snapshot_anchor": (
                        "2026-10-06T00:00:00+00:00"
                    ),
                    "finalized_candle_fingerprints": [
                        "c" * 64
                    ],
                }
            },
        }

        await repository.save_feature_history_audit(
            decision_id=decision_id,
            audit=audit,
        )

        assert "paper_feature_history_audits" in captured["query"]
        assert captured["params"][0] == decision_id
        assert captured["params"][1] == 7
        assert captured["params"][6] == "a" * 64
        assert captured["params"][7] == "b" * 64

    asyncio.run(exercise())


def test_feature_history_source_repository_anchors_cutoff_and_order() -> None:
    async def exercise():
        repository = PostgresColonyRepository(
            database_url="postgresql://unused"
        )
        captured = {}

        async def fake_fetchall(query, params=()):
            captured["query"] = query
            captured["params"] = params
            return [
                {"open_time": "2026-10-06T00:15:00+00:00"},
                {"open_time": "2026-10-06T00:00:00+00:00"},
            ]

        repository._fetchall = fake_fetchall
        rows = await repository.get_feature_history_source_candles(
            exchange="kraken",
            symbol="BTC/USD",
            interval_minutes=15,
            cutoff_open_time="2026-10-06T00:15:00+00:00",
            limit=2,
        )

        assert "open_time <= %s" in captured["query"]
        assert captured["params"][3] == (
            "2026-10-06T00:15:00+00:00"
        )
        assert captured["params"][7] == (
            "2026-10-06T00:15:00+00:00"
        )
        assert captured["params"][-1] == 2
        assert rows[0]["open_time"].endswith("00:00+00:00")
        assert rows[1]["open_time"].endswith("00:15:00+00:00")

    asyncio.run(exercise())
