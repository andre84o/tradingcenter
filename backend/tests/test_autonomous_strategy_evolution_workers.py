from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.config import Settings
import app.services.closed_learning_evolution as evolution_module
import app.services.paper_learning_analysis as paper_analysis
import app.workers.learning as learning_worker
import app.workers.research_runner as runner


class _LearningSettings:
    learning_enabled = True
    learning_auto_paper_analysis_enabled = True
    learning_auto_strategy_evolution_enabled = False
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
    async def get_pending_paper_trade_projection_keys(self, **kwargs):
        return [{"lineage": "momentum-day", "symbol": "BTC/USD"}]


def _patch_learning(monkeypatch, settings):
    projections: list[dict] = []
    analyses: list[dict] = []

    monkeypatch.setattr(learning_worker, "get_settings", lambda: settings)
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
        lambda **kwargs: object(),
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
    monkeypatch.setattr(
        learning_worker,
        "PostgresStrategyCandidateRepository",
        lambda **kwargs: object(),
    )
    monkeypatch.setattr(
        learning_worker,
        "PostgresClosedLearningEvolutionRepository",
        lambda **kwargs: object(),
    )

    async def fake_analysis(**kwargs):
        analyses.append(kwargs)
        return {
            "created": 1,
            "reused": 0,
            "skipped": 0,
            "errors": 0,
            "evolution_queued": 1 if "strategy_evolution" in kwargs else 0,
            "evolution_skipped": 0,
            "evolution_errors": 0,
        }

    async def fake_projection(**kwargs):
        projections.append(kwargs)
        return {"reused": False}

    monkeypatch.setattr(
        learning_worker,
        "run_auto_paper_learning_analyses",
        fake_analysis,
    )
    monkeypatch.setattr(
        learning_worker,
        "project_paper_trade_snapshot_knowledge",
        fake_projection,
    )
    return analyses, projections


def test_disabled_flag_keeps_learning_descriptive(monkeypatch) -> None:
    analyses, projections = _patch_learning(
        monkeypatch,
        _LearningSettings(),
    )
    result = asyncio.run(learning_worker.run_learning_cycle())

    assert "strategy_evolution" not in analyses[0]
    assert projections[0]["queue_evolution"] is False
    assert result["auto_strategy_evolution_queued"] == 0


def test_enabled_flag_queues_rule_and_parameter_evolution(monkeypatch) -> None:
    settings = _LearningSettings()
    settings.learning_auto_strategy_evolution_enabled = True
    analyses, projections = _patch_learning(monkeypatch, settings)
    result = asyncio.run(learning_worker.run_learning_cycle())

    assert callable(analyses[0]["strategy_evolution"])
    assert projections[0]["queue_evolution"] is True
    assert result["auto_strategy_evolution_queued"] == 1


def test_auto_analysis_backfills_reused_runs_once_for_evolution(monkeypatch) -> None:
    paper_analysis._REUSED_EVOLUTION_ATTEMPTS.clear()
    hook_calls: list[dict] = []

    class _Repository:
        def __init__(self, created: bool) -> None:
            self.created = created
            self.existing_id = uuid4()

        async def get_paper_analysis_targets(self):
            return [{"lineage": "momentum-day", "symbol": "BTC/USD"}]

        async def get_paper_observations(self, **kwargs):
            return [{"id": "1", "closed_at": "2026-01-01"}]

        async def get_paper_analysis_run_by_dataset(self, **kwargs):
            return None if self.created else str(self.existing_id)

        async def save_analysis_run_with_status(self, **kwargs):
            return str(uuid4()), True

    async def hook(**kwargs):
        hook_calls.append(kwargs)
        return {"status": "queued"}

    monkeypatch.setattr(
        paper_analysis,
        "analyze_learning_observations",
        lambda observations, **kwargs: {"data_source": "paper"},
    )
    created = asyncio.run(
        paper_analysis.run_auto_paper_learning_analyses(
            repository=_Repository(created=True),
            strategy_evolution=hook,
        )
    )
    assert created["evolution_queued"] == 1
    assert len(hook_calls) == 1
    assert hook_calls[0]["observations"]

    repository = _Repository(created=False)
    before = asyncio.run(
        paper_analysis.run_auto_paper_learning_analyses(
            repository=repository,
            strategy_evolution=hook,
        )
    )
    assert before["reused"] == 1
    assert before["evolution_queued"] == 0
    assert len(hook_calls) == 1

    reused = asyncio.run(
        paper_analysis.run_auto_paper_learning_analyses(
            repository=repository,
            strategy_evolution=hook,
            backfill_reused_enabled=True,
        )
    )
    assert reused["reused"] == 1
    assert reused["evolution_queued"] == 1
    assert len(hook_calls) == 2
    assert hook_calls[1]["analysis_run_id"] == repository.existing_id

    again = asyncio.run(
        paper_analysis.run_auto_paper_learning_analyses(
            repository=repository,
            strategy_evolution=hook,
            backfill_reused_enabled=True,
        )
    )
    assert again["reused"] == 1
    assert again["evolution_queued"] == 0
    assert len(hook_calls) == 2


def test_quota_blocked_reused_analysis_is_retried_when_slot_opens(monkeypatch) -> None:
    paper_analysis._REUSED_EVOLUTION_ATTEMPTS.clear()
    calls = []

    class Repository:
        def __init__(self):
            self.id = uuid4()

        async def get_paper_analysis_targets(self):
            return [{"lineage": "momentum-day", "symbol": "ETH/USD"}]

        async def get_paper_observations(self, **kwargs):
            return [{"id": "loss-1", "closed_at": "2026-01-01"}]

        async def get_paper_analysis_run_by_dataset(self, **kwargs):
            return str(self.id)

    async def hook(**kwargs):
        calls.append(kwargs)
        return (
            {"status": "quota_blocked", "reason": "loss_research_24h_budget_exhausted"}
            if len(calls) == 1 else {"status": "queued"}
        )

    monkeypatch.setattr(
        paper_analysis,
        "analyze_learning_observations",
        lambda observations, **kwargs: {"data_source": "paper"},
    )
    repo = Repository()
    first = asyncio.run(paper_analysis.run_auto_paper_learning_analyses(
        repository=repo, strategy_evolution=hook,
        backfill_reused_enabled=True,
    ))
    second = asyncio.run(paper_analysis.run_auto_paper_learning_analyses(
        repository=repo, strategy_evolution=hook,
        backfill_reused_enabled=True,
    ))
    third = asyncio.run(paper_analysis.run_auto_paper_learning_analyses(
        repository=repo, strategy_evolution=hook,
        backfill_reused_enabled=True,
    ))
    assert first["evolution_skipped"] == 1
    assert second["evolution_queued"] == 1
    assert third["evolution_queued"] == 0
    assert len(calls) == 2
    paper_analysis._REUSED_EVOLUTION_ATTEMPTS.clear()


def test_new_flags_default_off_and_require_parent_flags() -> None:
    settings = Settings()
    assert settings.learning_auto_strategy_evolution_enabled is False
    assert settings.research_auto_parameter_evolution_enabled is False
    assert settings.research_auto_challenger_enabled is False
    assert settings.paper_champion_execution_enabled is False

    with pytest.raises(ValidationError, match="LEARNING_AUTO_STRATEGY"):
        Settings(
            database_backend="postgres",
            database_url="postgresql://example/test",
            learning_enabled=True,
            learning_auto_strategy_evolution_enabled=True,
        )
    with pytest.raises(ValidationError, match="RESEARCH_AUTO_PARAMETER"):
        Settings(research_auto_parameter_evolution_enabled=True)
    with pytest.raises(ValidationError, match="RESEARCH_AUTO_CHALLENGER"):
        Settings(research_auto_challenger_enabled=True)


def _runner_settings(**overrides) -> Settings:
    values = {
        "research_learning_enabled": True,
        "research_isolated_runner_enabled": True,
        "database_url": "postgresql://unused:unused@localhost/unused",
    }
    values.update(overrides)
    return Settings(**values)


class _ClaimRepository:
    def __init__(self) -> None:
        self.claims: list[dict] = []

    async def claim_next(self, **kwargs):
        self.claims.append(kwargs)
        return None


def test_parameter_track_is_not_claimed_when_disabled() -> None:
    repository = _ClaimRepository()
    processed = asyncio.run(
        evolution_module.process_closed_learning_evolution_once(
            settings=_runner_settings(),
            worker_id="ci-research-runner",
            evolution_repository=repository,
            knowledge_repository=object(),
            challenger_repository=object(),
            research_results_repository=object(),
        )
    )
    assert processed == 0
    assert "tracks" not in repository.claims[0]


def test_parameter_track_is_claimed_when_enabled() -> None:
    repository = _ClaimRepository()
    asyncio.run(
        evolution_module.process_closed_learning_evolution_once(
            settings=_runner_settings(
                research_auto_parameter_evolution_enabled=True
            ),
            worker_id="ci-research-runner",
            evolution_repository=repository,
            knowledge_repository=object(),
            challenger_repository=object(),
            research_results_repository=object(),
        )
    )
    assert repository.claims[0]["tracks"] == (
        "rule_knowledge",
        "parameter_genome",
    )


def test_blocked_parameter_run_fails_closed_on_candidate(monkeypatch) -> None:
    candidate_id = uuid4()
    run = {
        "id": uuid4(),
        "evolution_track": "parameter_genome",
        "source_candidate_id": candidate_id,
    }
    terminal: list[dict] = []
    updates: list[dict] = []

    class _Repository:
        async def claim_next(self, **kwargs):
            return run

        async def mark_terminal(self, **kwargs):
            terminal.append(kwargs)
            return {}

    class _Candidates:
        async def update_candidate_status(self, **kwargs):
            updates.append(kwargs)

    import app.services.autonomous_parameter_evolution as parameter_module

    async def blocked(**kwargs):
        raise parameter_module.AutonomousParameterEvolutionBlocked(
            "parent drifted"
        )

    monkeypatch.setattr(parameter_module, "run_parameter_evolution", blocked)
    processed = asyncio.run(
        evolution_module.process_closed_learning_evolution_once(
            settings=_runner_settings(
                research_auto_parameter_evolution_enabled=True
            ),
            worker_id="ci-research-runner",
            evolution_repository=_Repository(),
            knowledge_repository=object(),
            challenger_repository=object(),
            research_results_repository=object(),
            candidate_repository=_Candidates(),
            learning_repository=object(),
            evidence_repository=object(),
        )
    )
    assert processed == 1
    assert terminal[0]["status"] == "blocked"
    assert updates[0]["status"] == "rejected"
    assert updates[0]["candidate_id"] == candidate_id


def test_runner_bridges_only_when_validation_and_evolution_idle(
    monkeypatch,
) -> None:
    calls: list[str] = []

    class FakeRepository:
        def __init__(self, *, database_url: str):
            self.database_url = database_url

    async def idle(**kwargs):
        calls.append("work")
        return 0

    async def bridge(**kwargs):
        calls.append("bridge")
        return {"created": 1}

    monkeypatch.setattr(
        runner,
        "get_settings",
        lambda: _runner_settings(research_auto_challenger_enabled=True),
    )
    monkeypatch.setattr(runner, "PostgresResearchRepository", FakeRepository)
    monkeypatch.setattr(runner, "_process_candidate_validation", idle)
    monkeypatch.setattr(
        runner,
        "process_closed_learning_evolution_once",
        idle,
    )
    monkeypatch.setattr(
        runner,
        "process_autonomous_challenger_bridge_once",
        bridge,
    )
    result = asyncio.run(
        runner.run_task_once(runner.TASK_CANDIDATE_VALIDATION)
    )
    assert result == 1
    assert calls == ["work", "work", "bridge"]


def test_recovery_block_does_not_reject_candidate(monkeypatch) -> None:
    run = {
        "id": uuid4(),
        "evolution_track": "parameter_genome",
        "source_candidate_id": uuid4(),
    }
    terminal: list[dict] = []
    updates: list[dict] = []

    class _Repository:
        async def claim_next(self, **kwargs):
            return run

        async def mark_terminal(self, **kwargs):
            terminal.append(kwargs)
            return {}

    class _Candidates:
        async def update_candidate_status(self, **kwargs):
            updates.append(kwargs)

    import app.services.autonomous_parameter_evolution as parameter_module

    async def orphaned(**kwargs):
        raise evolution_module.ClosedLearningEvolutionBlocked(
            "Existing evolution experiment requires explicit recovery: "
            "status=running"
        )

    monkeypatch.setattr(parameter_module, "run_parameter_evolution", orphaned)
    asyncio.run(
        evolution_module.process_closed_learning_evolution_once(
            settings=_runner_settings(
                research_auto_parameter_evolution_enabled=True
            ),
            worker_id="ci-research-runner",
            evolution_repository=_Repository(),
            knowledge_repository=object(),
            challenger_repository=object(),
            research_results_repository=object(),
            candidate_repository=_Candidates(),
            learning_repository=object(),
            evidence_repository=object(),
        )
    )
    assert terminal[0]["status"] == "blocked"
    assert updates == []
