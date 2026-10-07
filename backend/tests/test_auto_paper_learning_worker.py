from __future__ import annotations

import asyncio

import app.workers.learning as learning_worker


class _Settings:
    learning_enabled = True
    learning_auto_paper_analysis_enabled = True
    database_url = "postgresql://example/test"
    learning_horizon_list: list[int] = []
    market_data_provider = "paper"
    learning_decision_batch_size = 100
    paper_venue_shadow_enabled = False


class _LearningRepository:
    async def get_all_paper_trades(self):
        return []

    async def get_existing_closing_trade_ids(self):
        return set()

    async def get_pending_lifecycle_evidence(self):
        return []


class _CalibrationRepository:
    async def get_pending_sources(self, **kwargs):
        return []

    async def list_observations(self, **kwargs):
        return []


class _KnowledgeForwardRepository:
    async def get_pending_paper_trade_projection_keys(
        self,
        **kwargs,
    ):
        return []


def test_learning_worker_runs_gated_paper_analysis(monkeypatch) -> None:
    analysis_repository = object()
    calls: list[object] = []

    monkeypatch.setattr(
        learning_worker,
        "get_settings",
        lambda: _Settings(),
    )
    monkeypatch.setattr(
        learning_worker,
        "PostgresLearningRepository",
        lambda **kwargs: _LearningRepository(),
    )
    monkeypatch.setattr(
        learning_worker,
        "PostgresConfidenceCalibrationRepository",
        lambda **kwargs: _CalibrationRepository(),
    )
    monkeypatch.setattr(
        learning_worker,
        "PostgresLearningAnalysisRepository",
        lambda **kwargs: analysis_repository,
    )
    monkeypatch.setattr(
        learning_worker,
        "PostgresKnowledgeForwardRepository",
        lambda **kwargs: _KnowledgeForwardRepository(),
    )
    monkeypatch.setattr(
        learning_worker,
        "PostgresKnowledgeRepository",
        lambda **kwargs: object(),
    )

    async def fake_auto_analysis(*, repository):
        calls.append(repository)
        return {
            "created": 2,
            "reused": 3,
            "skipped": 1,
            "errors": 0,
        }

    monkeypatch.setattr(
        learning_worker,
        "run_auto_paper_learning_analyses",
        fake_auto_analysis,
    )

    result = asyncio.run(learning_worker.run_learning_cycle())

    assert calls == [analysis_repository]
    assert result["paper_learning_analysis_runs"] == 2
    assert result["paper_learning_analysis_reused"] == 3
    assert result["paper_learning_analysis_skipped"] == 1
    assert result["paper_learning_analysis_errors"] == 0
