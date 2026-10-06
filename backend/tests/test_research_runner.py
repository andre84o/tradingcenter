import asyncio

from app.config import Settings
import app.workers.research_runner as runner


def test_isolated_runner_processes_candidate_validation_only(
    monkeypatch,
) -> None:
    calls: list[str] = []

    class FakeRepository:
        def __init__(self, *, database_url: str):
            self.database_url = database_url

    async def fake_validation(**kwargs):
        calls.append(kwargs["worker_id"])
        return 1

    monkeypatch.setattr(
        runner,
        "get_settings",
        lambda: Settings(
            research_learning_enabled=True,
            research_isolated_runner_enabled=True,
            research_walk_forward_workers=3,
            database_url=(
                "postgresql://unused:unused@localhost/unused"
            ),
        ),
    )
    monkeypatch.setattr(
        runner,
        "PostgresResearchRepository",
        FakeRepository,
    )
    monkeypatch.setattr(
        runner,
        "_process_candidate_validation",
        fake_validation,
    )

    result = asyncio.run(
        runner.run_task_once(
            runner.TASK_CANDIDATE_VALIDATION
        )
    )

    assert result == 1
    assert len(calls) == 1
    assert calls[0].endswith("-research-runner")


def test_isolated_runner_is_noop_when_disabled(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        runner,
        "get_settings",
        lambda: Settings(
            research_learning_enabled=True,
            research_isolated_runner_enabled=False,
            database_url=(
                "postgresql://unused:unused@localhost/unused"
            ),
        ),
    )

    result = asyncio.run(
        runner.run_task_once(
            runner.TASK_CANDIDATE_VALIDATION
        )
    )

    assert result == 0
