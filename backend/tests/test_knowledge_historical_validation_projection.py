from __future__ import annotations

import asyncio
from uuid import UUID

import pytest

from app.services.knowledge_historical_validation_projection import (
    project_completed_historical_validation_knowledge,
)


EXPERIMENT_ID = UUID(
    "11111111-2222-3333-4444-555555555555"
)


class _ResearchRepository:
    def __init__(
        self,
        *,
        status: str = "completed",
    ) -> None:
        self.status = status

    async def get_experiment(self, *, experiment_id: UUID):
        assert experiment_id == EXPERIMENT_ID
        return {
            "id": str(experiment_id),
            "candidate_id": None,
            "name": "success-knowledge-test",
            "experiment_type": "walk_forward",
            "status": self.status,
            "symbol": "BTC/USD",
            "lineage": "momentum-day",
            "strategy_type": "weighted_signal_v1",
            "mode": "research",
            "evaluation_start": "2026-01-01T00:00:00+00:00",
            "evaluation_end": "2026-02-01T00:00:00+00:00",
            "strategy_version": "v1",
            "config_snapshot": {},
            "summary": {},
        }

    async def get_experiment_windows(
        self,
        *,
        experiment_id: UUID,
    ):
        assert experiment_id == EXPERIMENT_ID
        return [
            {
                "window_index": 1,
                "test_start": "2026-01-01T00:00:00+00:00",
                "test_end": "2026-01-15T00:00:00+00:00",
                "strategy_return_pct": "2.5",
                "max_drawdown_pct": "1.2",
                "trade_count": 4,
                "wins": 3,
                "losses": 1,
                "strategy_minus_buy_hold_pct": "1.1",
                "strategy_minus_sma_pct": "0.8",
                "trend_regime": "trend_up",
                "volatility_regime": "normal",
            }
        ]


class _KnowledgeRepository:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def project_items(self, **kwargs):
        self.calls.append(kwargs)
        return {
            "projection_run_id": (
                "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
            ),
            "item_count": len(kwargs["items"]),
            "reused": len(self.calls) > 1,
        }

    async def get_projection_items(
        self,
        *,
        projection_run_id: str,
    ):
        assert projection_run_id == (
            "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        )
        return []


def test_completed_experiment_projects_idempotently() -> None:
    research = _ResearchRepository()
    knowledge = _KnowledgeRepository()

    first = asyncio.run(
        project_completed_historical_validation_knowledge(
            research_repository=research,
            knowledge_repository=knowledge,
            experiment_id=EXPERIMENT_ID,
        )
    )
    second = asyncio.run(
        project_completed_historical_validation_knowledge(
            research_repository=research,
            knowledge_repository=knowledge,
            experiment_id=EXPERIMENT_ID,
        )
    )

    assert first["experiment_status"] == "completed"
    assert first["window_count"] == 1
    assert first["knowledge_item_count"] == 2
    assert first["reused"] is False
    assert second["reused"] is True
    assert first["closed_learning_loop_error"] is None
    assert first["closed_learning_loop"]["knowledge_item_count"] == 0
    assert knowledge.calls[0]["source_id"] == str(EXPERIMENT_ID)
    assert (
        knowledge.calls[0]["run_key"]
        == knowledge.calls[1]["run_key"]
    )
    assert not any(first["authority"].values())


def test_non_completed_experiment_fails_closed() -> None:
    with pytest.raises(
        ValueError,
        match="requires a completed experiment",
    ):
        asyncio.run(
            project_completed_historical_validation_knowledge(
                research_repository=_ResearchRepository(
                    status="running"
                ),
                knowledge_repository=_KnowledgeRepository(),
                experiment_id=EXPERIMENT_ID,
            )
        )
