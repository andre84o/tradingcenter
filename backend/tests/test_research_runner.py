import asyncio

import pytest

from app.config import Settings
import app.workers.research_runner as runner


def test_isolated_runner_prioritizes_candidate_validation(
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


def test_isolated_runner_processes_evolution_when_validation_is_idle(
    monkeypatch,
) -> None:
    calls: list[str] = []

    class FakeRepository:
        def __init__(self, *, database_url: str):
            self.database_url = database_url

    async def fake_validation(**kwargs):
        return 0

    async def fake_evolution(**kwargs):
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
    monkeypatch.setattr(
        runner,
        "process_closed_learning_evolution_once",
        fake_evolution,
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



def test_isolated_runner_recovers_its_leases_on_start(
    monkeypatch,
) -> None:
    recovered_worker_ids: list[str] = []

    class FakeRepository:
        def __init__(self, *, database_url: str):
            self.database_url = database_url

        async def release_worker_leases(self, *, worker_id: str):
            recovered_worker_ids.append(worker_id)
            return 1

    async def no_work(task: str):
        return 0

    class StopLoop(RuntimeError):
        pass

    async def stop_after_first_cycle(seconds: int):
        raise StopLoop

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
        "PostgresClosedLearningEvolutionRepository",
        FakeRepository,
    )
    monkeypatch.setattr(runner, "run_task_once", no_work)
    monkeypatch.setattr(runner.asyncio, "sleep", stop_after_first_cycle)

    with pytest.raises(StopLoop):
        asyncio.run(
            runner.run_forever(
                runner.TASK_CANDIDATE_VALIDATION
            )
        )

    assert len(recovered_worker_ids) == 2
    assert all(
        worker_id.endswith("-research-runner")
        for worker_id in recovered_worker_ids
    )
