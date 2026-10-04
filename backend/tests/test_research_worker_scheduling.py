import asyncio

from app.config import Settings
import app.workers.research as worker


def test_validation_has_priority_over_feature_builder_backlog(
    monkeypatch,
) -> None:
    events: list[str] = []

    class FakeRepository:
        def __init__(self, *, database_url: str):
            self.database_url = database_url

        async def release_expired_leases(self):
            return 0

        async def get_sources_due_cleanup(self, **kwargs):
            return []

    async def zero_stage(**kwargs):
        return 0

    async def validate_stage(**kwargs):
        events.append("validation")
        return 1

    async def feature_stage(**kwargs):
        events.append("feature_builder")
        return 1

    async def no_registry(repository):
        return None

    monkeypatch.setattr(
        worker,
        "get_settings",
        lambda: Settings(
            research_learning_enabled=True,
            database_url=(
                "postgresql://unused:unused@localhost/unused"
            ),
        ),
    )
    monkeypatch.setattr(
        worker,
        "PostgresResearchRepository",
        FakeRepository,
    )
    monkeypatch.setattr(
        worker,
        "_ensure_feature_registry",
        no_registry,
    )
    monkeypatch.setattr(
        worker,
        "_process_ingest",
        zero_stage,
    )
    monkeypatch.setattr(
        worker,
        "_process_transcription",
        zero_stage,
    )
    monkeypatch.setattr(
        worker,
        "_process_frames",
        zero_stage,
    )
    monkeypatch.setattr(
        worker,
        "_process_vision",
        zero_stage,
    )
    monkeypatch.setattr(
        worker,
        "_process_rule_extraction",
        zero_stage,
    )
    monkeypatch.setattr(
        worker,
        "_process_candidate_validation",
        validate_stage,
    )
    monkeypatch.setattr(
        worker,
        "_process_feature_builder_backlog",
        feature_stage,
    )

    result = asyncio.run(
        worker.run_research_ingest_cycle()
    )

    assert result["candidates_validated"] == 1
    assert result["features_built"] == 0
    assert events == ["validation"]
