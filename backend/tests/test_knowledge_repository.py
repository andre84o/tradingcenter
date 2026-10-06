import asyncio
import os
from decimal import Decimal
from uuid import uuid4

import pytest

from app.services.knowledge_bank import (
    PROJECTOR_NAME,
    PROJECTOR_VERSION,
    SOURCE_KIND,
    canonical_fingerprint,
)
from app.services.knowledge_repository import (
    PostgresKnowledgeRepository,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def test_repository_accepts_decimal_metrics() -> None:
    asyncio.run(_exercise_decimal_projection())


async def _exercise_decimal_projection() -> None:
    assert DATABASE_URL is not None

    source_id = str(uuid4())
    source_fingerprint = canonical_fingerprint(
        {"source_id": source_id}
    )
    claim_fingerprint = canonical_fingerprint(
        {
            "subject": "feature:15m.test_decimal",
            "symbol": "BTC/USD",
        }
    )
    run_key = canonical_fingerprint(
        {
            "projector": PROJECTOR_NAME,
            "version": PROJECTOR_VERSION,
            "source_id": source_id,
            "source_fingerprint": source_fingerprint,
        }
    )

    repository = PostgresKnowledgeRepository(
        database_url=DATABASE_URL
    )
    result = await repository.project_items(
        run_key=run_key,
        projector_name=PROJECTOR_NAME,
        projector_version=PROJECTOR_VERSION,
        source_kind=SOURCE_KIND,
        source_id=source_id,
        source_fingerprint=source_fingerprint,
        items=[
            {
                "knowledge_type": "FEATURE_OUTCOME_ASSOCIATION",
                "subject_key": "feature:15m.test_decimal",
                "subject": {
                    "kind": "feature",
                    "feature_key": "15m.test_decimal",
                    "dimension": "unspecified",
                },
                "claim": {
                    "predicate": "outcome_association",
                    "finding_status": "signal",
                    "direction": "higher_in_wins",
                },
                "scope": {
                    "symbols": ["BTC/USD"],
                    "timeframes": ["15m"],
                    "regimes": [],
                    "lineage": "ci",
                    "strategy_version": "ci-v1",
                },
                "symbol_scope": ["BTC/USD"],
                "timeframe_scope": ["15m"],
                "regime_scope": [],
                "lineage": "ci",
                "strategy_version": "ci-v1",
                "strategy_version_id": None,
                "evidence_state": "ASSOCIATION_ONLY",
                "evidence_type": "association",
                "effect_direction": "positive",
                "evidence_quality": "weak",
                "sample_size": 20,
                "metrics": {
                    "winner_mean": Decimal("0.35"),
                    "loser_mean": Decimal("0.12"),
                    "effect_size": Decimal("-0.80"),
                },
                "evidence_period_start": None,
                "evidence_period_end": None,
                "source_kind": SOURCE_KIND,
                "source_id": source_id,
                "source_fingerprint": source_fingerprint,
                "claim_fingerprint": claim_fingerprint,
                "projector_name": PROJECTOR_NAME,
                "projector_version": PROJECTOR_VERSION,
                "provenance": {
                    "test_decimal": Decimal("1.25"),
                },
            }
        ],
    )

    assert result["item_count"] == 1
    assert result["reused"] is False

    projection_rows = await repository.get_projection_items(
        projection_run_id=str(result["projection_run_id"])
    )
    assert len(projection_rows) == 1
    assert projection_rows[0]["source_id"] == source_id

    rows = await repository.list_items(
        subject_key="feature:15m.test_decimal",
        symbol="BTC/USD",
        timeframe="15m",
        limit=10,
    )
    row = next(
        item
        for item in rows
        if item["source_id"] == source_id
    )
    assert row["metrics"]["winner_mean"] == 0.35
    assert row["metrics"]["effect_size"] == -0.8
    assert row["provenance"]["test_decimal"] == 1.25

    reused = await repository.project_items(
        run_key=run_key,
        projector_name=PROJECTOR_NAME,
        projector_version=PROJECTOR_VERSION,
        source_kind=SOURCE_KIND,
        source_id=source_id,
        source_fingerprint=source_fingerprint,
        items=[],
    )
    assert reused["projection_run_id"] == result["projection_run_id"]
    assert reused["item_count"] == 1
    assert reused["reused"] is True



def test_projector_revision_supersedes_legacy_items() -> None:
    asyncio.run(_exercise_projector_revision())


async def _exercise_projector_revision() -> None:
    assert DATABASE_URL is not None

    source_id = str(uuid4())
    source_fingerprint = canonical_fingerprint(
        {"source_id": source_id, "revision": "stable-source"}
    )
    repository = PostgresKnowledgeRepository(
        database_url=DATABASE_URL
    )

    def item(
        *,
        projector_version: str,
        timeframe_scope: list[str],
        sample_size: int,
    ) -> dict:
        subject = {
            "kind": "feature",
            "feature_key": "support_15m_distance_pct",
            "dimension": "unspecified",
        }
        claim = {
            "predicate": "outcome_association",
            "finding_status": "unscored",
            "direction": "higher_in_wins",
        }
        scope = {
            "symbols": ["ETH/USD"],
            "timeframes": timeframe_scope,
            "regimes": [],
            "lineage": "trend-pullback-v1",
            "strategy_version": "test-v1",
        }
        return {
            "knowledge_type": "FEATURE_OUTCOME_ASSOCIATION",
            "subject_key": "feature:support_15m_distance_pct",
            "subject": subject,
            "claim": claim,
            "scope": scope,
            "symbol_scope": ["ETH/USD"],
            "timeframe_scope": timeframe_scope,
            "regime_scope": [],
            "lineage": "trend-pullback-v1",
            "strategy_version": "test-v1",
            "strategy_version_id": None,
            "evidence_state": "INSUFFICIENT",
            "evidence_type": "association",
            "effect_direction": "positive",
            "evidence_quality": "weak",
            "sample_size": sample_size,
            "metrics": {},
            "evidence_period_start": None,
            "evidence_period_end": None,
            "source_kind": SOURCE_KIND,
            "source_id": source_id,
            "source_fingerprint": source_fingerprint,
            "claim_fingerprint": canonical_fingerprint(
                {
                    "subject": subject,
                    "claim": claim,
                    "scope": scope,
                }
            ),
            "projector_name": PROJECTOR_NAME,
            "projector_version": projector_version,
            "provenance": {},
        }

    legacy_version = "v1"
    legacy_run_key = canonical_fingerprint(
        {
            "projector_name": PROJECTOR_NAME,
            "projector_version": legacy_version,
            "source_kind": SOURCE_KIND,
            "source_id": source_id,
            "source_fingerprint": source_fingerprint,
        }
    )
    await repository.project_items(
        run_key=legacy_run_key,
        projector_name=PROJECTOR_NAME,
        projector_version=legacy_version,
        source_kind=SOURCE_KIND,
        source_id=source_id,
        source_fingerprint=source_fingerprint,
        items=[
            item(
                projector_version=legacy_version,
                timeframe_scope=[],
                sample_size=45,
            )
        ],
    )

    current_run_key = canonical_fingerprint(
        {
            "projector_name": PROJECTOR_NAME,
            "projector_version": PROJECTOR_VERSION,
            "source_kind": SOURCE_KIND,
            "source_id": source_id,
            "source_fingerprint": source_fingerprint,
        }
    )
    current = await repository.project_items(
        run_key=current_run_key,
        projector_name=PROJECTOR_NAME,
        projector_version=PROJECTOR_VERSION,
        source_kind=SOURCE_KIND,
        source_id=source_id,
        source_fingerprint=source_fingerprint,
        items=[
            item(
                projector_version=PROJECTOR_VERSION,
                timeframe_scope=["15m"],
                sample_size=31,
            )
        ],
    )
    assert current["item_count"] == 1

    visible = await repository.list_items(
        subject_key="feature:support_15m_distance_pct",
        symbol="ETH/USD",
        limit=10,
    )
    visible_for_source = [
        row
        for row in visible
        if row["source_id"] == source_id
    ]
    assert len(visible_for_source) == 1
    assert visible_for_source[0]["projector_version"] == PROJECTOR_VERSION
    assert visible_for_source[0]["timeframe_scope"] == ["15m"]

    history = await repository.list_items(
        subject_key="feature:support_15m_distance_pct",
        symbol="ETH/USD",
        limit=10,
        include_superseded=True,
    )
    history_for_source = [
        row
        for row in history
        if row["source_id"] == source_id
    ]
    assert len(history_for_source) == 2
