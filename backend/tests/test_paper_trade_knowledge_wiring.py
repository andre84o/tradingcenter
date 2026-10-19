from __future__ import annotations

import asyncio

import app.services.knowledge_paper_trade_projection as projection
import app.workers.learning as learning_worker


class _ForwardRepository:
    def __init__(
        self,
        *,
        rows: list[dict] | None = None,
        pending: list[dict] | None = None,
    ) -> None:
        self.rows = rows or []
        self.pending = pending or []

    async def get_paper_trade_outcomes(
        self,
        *,
        lineage: str,
        symbol: str,
    ):
        assert lineage
        assert symbol
        return list(self.rows)

    async def get_pending_paper_trade_projection_keys(
        self,
        *,
        projector_version: str,
        limit: int,
    ):
        from app.services.knowledge_paper_trades import PROJECTOR_VERSION
        assert projector_version == PROJECTOR_VERSION
        assert limit == 100
        return list(self.pending)


class _KnowledgeRepository:
    def __init__(self, *, reused: bool = False) -> None:
        self.reused = reused
        self.calls: list[dict] = []

    async def project_snapshot_items(self, **kwargs):
        self.calls.append(kwargs)
        return {
            "projection_run_id": (
                "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
            ),
            "item_count": len(kwargs["items"]),
            "reused": self.reused,
        }


def test_projection_reuses_existing_snapshot_and_closed_loop(
    monkeypatch,
) -> None:
    closed_loop_calls: list[dict] = []

    monkeypatch.setattr(
        projection,
        "build_paper_trade_items",
        lambda **kwargs: (
            "paper-trades:momentum-day:BTC/USD",
            "a" * 64,
            "b" * 64,
            [{"knowledge_type": "PAPER_TRADE_FORWARD_SUMMARY"}],
        ),
    )

    async def fake_closed_loop(**kwargs):
        closed_loop_calls.append(kwargs)
        return {
            "knowledge_item_count": 1,
            "trigger_count": 0,
        }

    monkeypatch.setattr(
        projection,
        "process_projection_for_closed_learning_loop",
        fake_closed_loop,
    )

    forward = _ForwardRepository(
        rows=[
            {
                "lineage": "momentum-day",
                "symbol": "BTC/USD",
            }
        ]
    )
    knowledge = _KnowledgeRepository(reused=False)

    result = asyncio.run(
        projection.project_paper_trade_snapshot_knowledge(
            forward_repository=forward,
            knowledge_repository=knowledge,
            lineage="momentum-day",
            symbol="BTC/USD",
            queue_evolution=True,
        )
    )

    assert result["reused"] is False
    assert result["trade_count"] == 1
    assert result["knowledge_item_count"] == 1
    assert result["closed_learning_loop_error"] is None
    assert closed_loop_calls[0]["queue_evolution"] is True
    assert knowledge.calls[0]["source_kind"] == (
        "paper_trade_snapshot"
    )
    assert not any(result["authority"].values())


def test_projection_never_requeues_evolution_for_reused_snapshot(
    monkeypatch,
) -> None:
    closed_loop_calls: list[dict] = []

    monkeypatch.setattr(
        projection,
        "build_paper_trade_items",
        lambda **kwargs: (
            "paper-trades:balanced-day:ETH/USD",
            "a" * 64,
            "b" * 64,
            [{"knowledge_type": "PAPER_TRADE_FORWARD_SUMMARY"}],
        ),
    )

    async def fake_closed_loop(**kwargs):
        closed_loop_calls.append(kwargs)
        return {"knowledge_item_count": 1}

    monkeypatch.setattr(
        projection,
        "process_projection_for_closed_learning_loop",
        fake_closed_loop,
    )

    result = asyncio.run(
        projection.project_paper_trade_snapshot_knowledge(
            forward_repository=_ForwardRepository(rows=[{}]),
            knowledge_repository=_KnowledgeRepository(reused=True),
            lineage="balanced-day",
            symbol="ETH/USD",
            queue_evolution=True,
        )
    )

    assert result["reused"] is True
    assert closed_loop_calls[0]["queue_evolution"] is False


class _Settings:
    learning_enabled = True
    learning_auto_paper_analysis_enabled = False
    database_url = "postgresql://example/test"
    learning_horizon_list: list[int] = []
    market_data_provider = "paper"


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

    async def save_observation(self, observation):
        return True

    async def save_run(self, summary):
        return True


def test_learning_worker_projects_pending_paper_snapshots(
    monkeypatch,
) -> None:
    pending = [
        {"lineage": "balanced-day", "symbol": "ETH/USD"},
        {"lineage": "momentum-day", "symbol": "BTC/USD"},
    ]
    calls: list[tuple[str, str, bool]] = []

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
        "PostgresKnowledgeForwardRepository",
        lambda **kwargs: _ForwardRepository(pending=pending),
    )
    monkeypatch.setattr(
        learning_worker,
        "PostgresKnowledgeRepository",
        lambda **kwargs: object(),
    )

    async def fake_projection(
        *,
        forward_repository,
        knowledge_repository,
        lineage: str,
        symbol: str,
        queue_evolution: bool,
    ):
        calls.append((lineage, symbol, queue_evolution))
        return {
            "reused": False,
            "closed_learning_loop_error": None,
        }

    monkeypatch.setattr(
        learning_worker,
        "project_paper_trade_snapshot_knowledge",
        fake_projection,
    )

    result = asyncio.run(learning_worker.run_learning_cycle())

    assert result["paper_knowledge_projections"] == 2
    assert result["paper_knowledge_reused"] == 0
    assert result["paper_knowledge_errors"] == 0
    assert result["paper_knowledge_closed_loop_errors"] == 0
    assert calls == [
        ("balanced-day", "ETH/USD", False),
        ("momentum-day", "BTC/USD", False),
    ]


def test_learning_worker_isolates_projection_failure(
    monkeypatch,
) -> None:
    pending = [
        {"lineage": "balanced-day", "symbol": "ETH/USD"},
        {"lineage": "momentum-day", "symbol": "BTC/USD"},
    ]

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
        "PostgresKnowledgeForwardRepository",
        lambda **kwargs: _ForwardRepository(pending=pending),
    )
    monkeypatch.setattr(
        learning_worker,
        "PostgresKnowledgeRepository",
        lambda **kwargs: object(),
    )

    async def fake_projection(**kwargs):
        if kwargs["lineage"] == "balanced-day":
            raise RuntimeError("temporary knowledge failure")
        return {
            "reused": True,
            "closed_learning_loop_error": "RuntimeError: C4 unavailable",
        }

    monkeypatch.setattr(
        learning_worker,
        "project_paper_trade_snapshot_knowledge",
        fake_projection,
    )

    result = asyncio.run(learning_worker.run_learning_cycle())

    assert result["paper_knowledge_projections"] == 1
    assert result["paper_knowledge_reused"] == 1
    assert result["paper_knowledge_errors"] == 1
    assert result["paper_knowledge_closed_loop_errors"] == 1
