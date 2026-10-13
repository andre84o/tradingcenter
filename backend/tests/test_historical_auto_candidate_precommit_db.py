"""PostgreSQL proof: same automatic candidate cannot be double-booked.

Requires the disposable CI TEST_DATABASE_URL with migrations through 085.
No backtest, trader, strategy mutation or paid AI work is performed.
"""
from __future__ import annotations

import asyncio
import os
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.historical_auto_candidate_precommit import (
    AUTO_SELECTION_POLICY_VERSION,
    propose_bounded_auto_candidate,
)
from app.services.historical_candidate_precommit import (
    HistoricalCandidatePrecommitBlocked,
    PostgresHistoricalCandidatePrecommitRepository,
    verify_persisted_precommit,
)
from app.services.historical_research_discovery import DISCOVERY_VERSION


DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not DATABASE_URL, reason="TEST_DATABASE_URL not configured"
)


async def insert_source(*, symbol: str) -> dict:
    experiment_id = uuid4()
    source_fp = uuid4().hex + uuid4().hex
    assert DATABASE_URL
    async with await AsyncConnection.connect(
        DATABASE_URL, row_factory=dict_row
    ) as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                insert into public.research_experiments (
                  id, name, experiment_type, status,
                  symbol, lineage, strategy_type, mode,
                  evaluation_start, evaluation_end,
                  config_snapshot, completed_at
                ) values (
                  %s, %s, 'walk_forward', 'completed',
                  %s, 'momentum-day', 'weighted_signal_v1', 'faithful',
                  '2019-01-01T00:00:00Z', '2026-07-01T00:00:00Z',
                  '{}'::jsonb, now()
                )
                """,
                (experiment_id, "CI prospective auto " + symbol, symbol),
            )
            await cur.execute(
                """
                insert into public.historical_research_hypotheses (
                    identity_fingerprint, source_experiment_id,
                    lineage, symbol, strategy_type, hypothesis_kind,
                    evidence, proposal
                ) values (
                    %s, %s, 'momentum-day', %s, 'weighted_signal_v1',
                    'retrospective_regime_underperformance', %s, %s
                ) returning *
                """,
                (
                    source_fp, experiment_id, symbol,
                    Jsonb({
                        "version": DISCOVERY_VERSION,
                        "source_reuse_as_holdout_prohibited": True,
                        "retrospective_regime_labels_only": True,
                        "source_window_count": 24,
                        "source_evaluation_end": "2026-07-01T00:00:00Z",
                        "selected_regime": {
                            "trend": "bear", "volatility": "high",
                            "windows": 3, "trade_count": 12,
                            "profitable_windows": 0,
                            "mean_return_pct": "-8.3",
                        },
                    }),
                    Jsonb({
                        "status": "unvalidated_research_hypothesis",
                        "next_stage": "independent_holdout_design_required",
                        "independent_validation_after": "2026-07-01T00:00:00Z",
                        "no_hindsight_regime_filter": True,
                        "precommitted_signal_required": True,
                        "no_automatic_backtest": True,
                        "execution_authority": False,
                        "paper_authority": False,
                        "live_authority": False,
                    }),
                ),
            )
            return dict(await cur.fetchone())


def test_real_postgres_auto_quota_identity_and_immutability():
    async def run():
        assert DATABASE_URL
        repo = PostgresHistoricalCandidatePrecommitRepository(
            database_url=DATABASE_URL
        )
        sources = [
            await insert_source(symbol="BTC/USD"),
            await insert_source(symbol="ETH/USD"),
            await insert_source(symbol="BTC/USD"),
        ]
        proposals = [
            propose_bounded_auto_candidate(hypothesis=h)
            for h in sources
        ]

        async def create(index):
            return await repo.create_auto_bounded(
                hypothesis_id=int(sources[index]["id"]),
                expected_hypothesis_fingerprint=sources[index][
                    "identity_fingerprint"
                ],
                expected_candidate_fingerprint=proposals[index][
                    "identity_fingerprint"
                ],
                max_per_24h=2,
            )

        # Three competing connections use the same global pg_advisory lock.
        outcomes = await asyncio.gather(*(create(i) for i in range(3)))
        assert sorted(outcomes) == ["created", "created", "quota_blocked"]
        created = [i for i, outcome in enumerate(outcomes) if outcome == "created"]
        assert len(created) == 2
        for idx in created:
            assert await create(idx) == "existing"
            row = await repo.get_for_hypothesis(
                hypothesis_id=int(sources[idx]["id"])
            )
            assert row is not None
            assert row["selection_origin"] == "deterministic_auto"
            assert row["selection_policy_version"] == AUTO_SELECTION_POLICY_VERSION
            assert row["candidate_authority"] is False
            assert row["committed_at"] <= datetime.now(timezone.utc)
            assert verify_persisted_precommit(
                hypothesis=sources[idx], record=row,
            )
        limited = next(
            i for i, result in enumerate(outcomes)
            if result == "quota_blocked"
        )
        assert await repo.get_for_hypothesis(
            hypothesis_id=int(sources[limited]["id"])
        ) is None

        with pytest.raises(HistoricalCandidatePrecommitBlocked):
            await repo.create_auto_bounded(
                hypothesis_id=int(sources[limited]["id"]),
                expected_hypothesis_fingerprint=sources[limited][
                    "identity_fingerprint"
                ],
                expected_candidate_fingerprint="0" * 64,
                max_per_24h=2,
            )
    asyncio.run(run())
