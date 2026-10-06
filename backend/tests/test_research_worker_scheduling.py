import asyncio
from uuid import UUID

import pytest

from app.config import Settings
import app.workers.research as worker


@pytest.fixture(autouse=True)
def _stub_capability_registry_sync(monkeypatch):
    async def no_capability_registry(*args, **kwargs):
        return None

    async def no_capability_gap_observation(*args, **kwargs):
        return None

    monkeypatch.setattr(
        worker,
        "_ensure_capability_registry",
        no_capability_registry,
    )
    monkeypatch.setattr(
        worker,
        "_observe_capability_gaps",
        no_capability_gap_observation,
    )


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
            research_isolated_runner_enabled=False,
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
        "_process_capability_remediation",
        zero_stage,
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

def test_rejected_candidate_diagnosis_skips_without_checkpoint(
    capsys,
) -> None:
    class FakeRepository:
        async def get_validation_checkpoints(self, **kwargs):
            raise AssertionError(
                "checkpoint lookup must not run without a fingerprint"
            )

        async def save_candidate_failure_diagnosis(self, **kwargs):
            raise AssertionError(
                "diagnosis must not persist without checkpoints"
            )

    result = asyncio.run(
        worker._persist_rejected_candidate_diagnosis(
            repository=FakeRepository(),
            candidate={
                "id": "8a12d96c-7e15-5b0b-a822-22f838d2d053",
            },
            validation_summary={
                "rejection_reason": "long_only_spot_adapter",
            },
        )
    )

    assert result is False
    output = capsys.readouterr().out
    assert "candidate_failure_diagnosis_skipped" in output
    assert "reason=no_validation_checkpoint_fingerprint" in output
    assert "validation_result_preserved=true" in output




def test_rejected_candidate_diagnosis_projects_knowledge(
    monkeypatch,
    capsys,
) -> None:
    diagnosis_id = "11111111-2222-3333-4444-555555555555"
    projected: dict = {}

    class FakeRepository:
        async def get_validation_checkpoints(self, **kwargs):
            return []

        async def save_candidate_failure_diagnosis(self, **kwargs):
            return UUID(diagnosis_id)

        async def get_candidate_failure_diagnosis(self, **kwargs):
            return {
                "id": diagnosis_id,
                "candidate_id": (
                    "8a12d96c-7e15-5b0b-a822-22f838d2d053"
                ),
                "diagnosis_version": "failure-diagnosis-v1",
                "validation_fingerprint": "a" * 64,
                "status": "completed",
                "summary": {"diagnosis_version": "failure-diagnosis-v1"},
            }

    class FakeKnowledgeRepository:
        async def project_items(self, **kwargs):
            projected.update(kwargs)
            return {
                "projection_run_id": (
                    "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
                ),
                "item_count": 1,
                "reused": False,
            }

    monkeypatch.setattr(
        worker,
        "build_research_candidate_failure_diagnosis",
        lambda **kwargs: {
            "summary": {
                "diagnosis_version": "failure-diagnosis-v1",
            },
            "recommendations": [],
        },
    )
    monkeypatch.setattr(
        worker,
        "build_failure_diagnosis_items",
        lambda **kwargs: (
            "b" * 64,
            "c" * 64,
            [
                {
                    "knowledge_type": (
                        "CANDIDATE_FAILURE_DIAGNOSIS"
                    )
                }
            ],
        ),
    )

    result = asyncio.run(
        worker._persist_rejected_candidate_diagnosis(
            repository=FakeRepository(),
            knowledge_repository=FakeKnowledgeRepository(),
            candidate={
                "id": "8a12d96c-7e15-5b0b-a822-22f838d2d053",
                "status": "queued_backtest",
            },
            validation_summary={
                "checkpointing": {
                    "fingerprint": "a" * 64,
                },
                "rejection_reason": "test_rejection",
            },
        )
    )

    assert result is True
    assert projected["projector_name"] == (
        worker.FAILURE_KNOWLEDGE_PROJECTOR_NAME
    )
    assert projected["projector_version"] == (
        worker.FAILURE_KNOWLEDGE_PROJECTOR_VERSION
    )
    assert projected["source_kind"] == (
        worker.FAILURE_KNOWLEDGE_SOURCE_KIND
    )
    assert projected["source_id"] == diagnosis_id
    assert projected["source_fingerprint"] == "b" * 64
    assert projected["run_key"] == "c" * 64
    output = capsys.readouterr().out
    assert "candidate_failure_knowledge_projected" in output
    assert "automatic_test_start=false" in output
    assert "execution_authority=false" in output


def test_failure_knowledge_error_preserves_diagnosis(
    monkeypatch,
    capsys,
) -> None:
    diagnosis_id = "11111111-2222-3333-4444-555555555555"
    saved = {"value": False}

    class FakeRepository:
        async def get_validation_checkpoints(self, **kwargs):
            return []

        async def save_candidate_failure_diagnosis(self, **kwargs):
            saved["value"] = True
            return UUID(diagnosis_id)

        async def get_candidate_failure_diagnosis(self, **kwargs):
            return {
                "id": diagnosis_id,
                "candidate_id": (
                    "8a12d96c-7e15-5b0b-a822-22f838d2d053"
                ),
                "diagnosis_version": "failure-diagnosis-v1",
                "validation_fingerprint": "a" * 64,
                "status": "completed",
                "summary": {"diagnosis_version": "failure-diagnosis-v1"},
            }

    class FailingKnowledgeRepository:
        async def project_items(self, **kwargs):
            raise RuntimeError("simulated knowledge write failure")

    monkeypatch.setattr(
        worker,
        "build_research_candidate_failure_diagnosis",
        lambda **kwargs: {
            "summary": {
                "diagnosis_version": "failure-diagnosis-v1",
            },
            "recommendations": [],
        },
    )
    monkeypatch.setattr(
        worker,
        "build_failure_diagnosis_items",
        lambda **kwargs: (
            "b" * 64,
            "c" * 64,
            [
                {
                    "knowledge_type": (
                        "CANDIDATE_FAILURE_DIAGNOSIS"
                    )
                }
            ],
        ),
    )

    result = asyncio.run(
        worker._persist_rejected_candidate_diagnosis(
            repository=FakeRepository(),
            knowledge_repository=FailingKnowledgeRepository(),
            candidate={
                "id": "8a12d96c-7e15-5b0b-a822-22f838d2d053",
                "status": "queued_backtest",
            },
            validation_summary={
                "checkpointing": {
                    "fingerprint": "a" * 64,
                },
                "rejection_reason": "test_rejection",
            },
        )
    )

    assert result is True
    assert saved["value"] is True
    output = capsys.readouterr().out
    assert "candidate_failure_knowledge_error" in output
    assert "diagnosis_preserved=true" in output
    assert "validation_result_preserved=true" in output
    assert "repair_path=backfill_knowledge_failure_diagnosis" in output


def test_feature_builder_reextract_uses_bounded_same_schema_queue(
    monkeypatch,
    capsys,
) -> None:
    candidate_id = "8b5025f1-4e80-577a-8d9a-d1d9e684d05d"
    source_id = "b7b030e8-755d-400f-bbb3-9b112aa5cd65"

    class FakeRepository:
        def __init__(self):
            self.queue_args = None

        async def get_next_legacy_spec_ready_candidate(self, **kwargs):
            return None

        async def list_verified_feature_registry(self):
            return []

        async def get_next_needs_feature_candidate(self, **kwargs):
            return {
                "id": candidate_id,
                "research_source_id": source_id,
                "status": "needs_feature",
                "extraction_schema_version": "price-action-v2",
            }

        async def count_completed_schema_reextractions(
            self,
            **kwargs,
        ):
            return 0

        async def queue_schema_reextraction(self, **kwargs):
            self.queue_args = kwargs
            return {
                "queued": False,
                "reason": "attempts_exhausted",
                "attempt_number": 3,
            }

    async def fake_apply_feature_builder(**kwargs):
        return (
            {
                "id": candidate_id,
                "research_source_id": source_id,
                "status": "needs_feature",
                "extraction_schema_version": "price-action-v2",
            },
            {
                "ready_for_revalidation": False,
                "summary": {"status": "needs_feature_support"},
                "resolutions": [
                    {
                        "status": "reextract_required",
                        "reason": (
                            "feature_engine_v2_requires_"
                            "source_grounded_history_spec"
                        ),
                    }
                ],
            },
        )

    repository = FakeRepository()
    monkeypatch.setattr(
        worker,
        "_apply_feature_builder",
        fake_apply_feature_builder,
    )

    result = asyncio.run(
        worker._process_feature_builder_backlog(
            repository=repository,
            settings=Settings(
                database_url=(
                    "postgresql://unused:unused@localhost/unused"
                ),
                research_max_reextraction_attempts=3,
            ),
        )
    )

    assert result == 1
    assert repository.queue_args is not None
    assert repository.queue_args["reason"] == "feature_spec_reextract"
    assert repository.queue_args["allow_same_schema"] is True
    assert repository.queue_args["max_attempts"] == 3
    output = capsys.readouterr().out
    assert "feature_builder_terminal" in output
    assert "reason=insufficient_source_evidence" in output



def test_feature_builder_terminalizes_after_groundless_forced_retry(
    monkeypatch,
    capsys,
) -> None:
    candidate_id = "78669901-6154-5f6d-bd01-82d0854ceba8"
    source_id = "d5b20ef2-6e28-4583-9b63-1b14227297bb"

    class FakeRepository:
        def __init__(self):
            self.terminal_args = None

        async def get_next_legacy_spec_ready_candidate(self, **kwargs):
            return None

        async def list_verified_feature_registry(self):
            return []

        async def get_next_needs_feature_candidate(self, **kwargs):
            return {
                "id": candidate_id,
                "research_source_id": source_id,
                "status": "needs_feature",
                "extraction_schema_version": "price-action-v2",
            }

        async def count_completed_schema_reextractions(self, **kwargs):
            assert kwargs["reason"] == "feature_spec_reextract"
            return 1

        async def queue_schema_reextraction(self, **kwargs):
            raise AssertionError(
                "groundless completed retry must not queue attempt 2"
            )

        async def mark_candidate_insufficient_source_evidence(
            self,
            **kwargs,
        ):
            self.terminal_args = kwargs
            return True

    async def fake_apply_feature_builder(**kwargs):
        return (
            {
                "id": candidate_id,
                "research_source_id": source_id,
                "status": "needs_feature",
                "extraction_schema_version": "price-action-v2",
            },
            {
                "ready_for_revalidation": False,
                "summary": {"status": "needs_feature_support"},
                "resolutions": [
                    {
                        "status": "reextract_required",
                        "reason": (
                            "feature_engine_v2_requires_"
                            "source_grounded_history_spec"
                        ),
                        "spec": {
                            "mode": "pattern_geometry",
                            "history_spec": None,
                        },
                        "source_evidence": [{"segment_index": 2}],
                    }
                ],
            },
        )

    repository = FakeRepository()
    monkeypatch.setattr(
        worker,
        "_apply_feature_builder",
        fake_apply_feature_builder,
    )

    result = asyncio.run(
        worker._process_feature_builder_backlog(
            repository=repository,
            settings=Settings(
                database_url=(
                    "postgresql://unused:unused@localhost/unused"
                ),
                research_max_reextraction_attempts=3,
            ),
        )
    )

    assert result == 1
    assert repository.terminal_args is not None
    assert repository.terminal_args[
        "builder_summary"
    ]["post_reextract_terminal"][
        "completed_feature_reextract_attempts"
    ] == 1
    output = capsys.readouterr().out
    assert "terminal_policy=post_reextract_no_source_grounding" in output
    assert "post_reextract_attempts=1" in output



def test_feature_builder_b7_spec_ready_allows_first_provider_retry(
    monkeypatch,
    capsys,
) -> None:
    candidate_id = "3a860021-fe9c-5edd-a339-8b8ae8842f71"
    source_id = "b7b030e8-755d-400f-bbb3-9b112aa5cd65"

    class FakeRepository:
        def __init__(self):
            self.queue_args = None

        async def get_next_legacy_spec_ready_candidate(self, **kwargs):
            return None

        async def list_verified_feature_registry(self):
            return []

        async def get_next_needs_feature_candidate(self, **kwargs):
            return {
                "id": candidate_id,
                "research_source_id": source_id,
                "status": "needs_feature",
                "extraction_schema_version": "price-action-v2",
            }

        async def count_completed_schema_reextractions(self, **kwargs):
            assert kwargs["reason"] == "feature_spec_reextract"
            return 0

        async def queue_schema_reextraction(self, **kwargs):
            self.queue_args = kwargs
            return {
                "queued": True,
                "reason": "feature_spec_reextract",
                "attempt_number": 1,
            }

        async def mark_candidate_insufficient_source_evidence(
            self,
            **kwargs,
        ):
            raise AssertionError(
                "completed attempts=0 must allow provider attempt 1"
            )

    async def fake_apply_feature_builder(**kwargs):
        return (
            {
                "id": candidate_id,
                "research_source_id": source_id,
                "status": "needs_feature",
                "extraction_schema_version": "price-action-v2",
            },
            {
                "ready_for_revalidation": False,
                "summary": {
                    "status": "needs_feature_support",
                    "builder_version": "research-feature-builder-v1.4",
                },
                "resolutions": [
                    {
                        "feature_key": "cup_and_handle_pattern",
                        "status": "spec_ready",
                        "reason": (
                            "deterministic_semantics_not_yet_verified"
                        ),
                        "spec": {
                            "mode": "unimplemented_concept",
                            "history_spec": None,
                            "verification": {
                                "auto_implementable": False,
                            },
                        },
                        "source_evidence": [{"segment_index": 1}],
                    }
                ],
            },
        )

    repository = FakeRepository()
    monkeypatch.setattr(
        worker,
        "_apply_feature_builder",
        fake_apply_feature_builder,
    )

    result = asyncio.run(
        worker._process_feature_builder_backlog(
            repository=repository,
            settings=Settings(
                database_url=(
                    "postgresql://unused:unused@localhost/unused"
                ),
                research_max_reextraction_attempts=3,
            ),
        )
    )

    assert result == 1
    assert repository.queue_args is not None
    assert repository.queue_args["reason"] == "feature_spec_reextract"
    assert repository.queue_args["allow_same_schema"] is True
    output = capsys.readouterr().out
    assert "feature_builder_reextract" in output
    assert "attempt=1" in output


def test_feature_builder_terminalizes_b7_spec_ready_after_completed_retry(
    monkeypatch,
    capsys,
) -> None:
    candidate_id = "26253c58-7752-574a-aa17-702d8f4883a8"
    source_id = "b7b030e8-755d-400f-bbb3-9b112aa5cd65"

    class FakeRepository:
        def __init__(self):
            self.terminal_args = None

        async def get_next_legacy_spec_ready_candidate(self, **kwargs):
            return None

        async def list_verified_feature_registry(self):
            return []

        async def get_next_needs_feature_candidate(self, **kwargs):
            return {
                "id": candidate_id,
                "research_source_id": source_id,
                "status": "needs_feature",
                "extraction_schema_version": "price-action-v2",
            }

        async def count_completed_schema_reextractions(self, **kwargs):
            assert kwargs["reason"] == "feature_spec_reextract"
            return 1

        async def queue_schema_reextraction(self, **kwargs):
            raise AssertionError(
                "B7 completed retry must not queue attempt 2"
            )

        async def mark_candidate_insufficient_source_evidence(
            self,
            **kwargs,
        ):
            self.terminal_args = kwargs
            return True

    async def fake_apply_feature_builder(**kwargs):
        return (
            {
                "id": candidate_id,
                "research_source_id": source_id,
                "status": "needs_feature",
                "extraction_schema_version": "price-action-v2",
            },
            {
                "ready_for_revalidation": False,
                "summary": {
                    "status": "needs_feature_support",
                    "builder_version": "research-feature-builder-v1.4",
                },
                "resolutions": [
                    {
                        "feature_key": "resistance_retest_as_support",
                        "status": "spec_ready",
                        "reason": (
                            "deterministic_semantics_not_yet_verified"
                        ),
                        "spec": {
                            "mode": "unimplemented_concept",
                            "history_spec": None,
                            "verification": {
                                "auto_implementable": False,
                            },
                        },
                        "source_evidence": [{"segment_index": 1}],
                    },
                    {
                        "feature_key": "cup_and_handle_pattern",
                        "status": "spec_ready",
                        "reason": (
                            "deterministic_semantics_not_yet_verified"
                        ),
                        "spec": {
                            "mode": "unimplemented_concept",
                            "history_spec": None,
                            "verification": {
                                "auto_implementable": False,
                            },
                        },
                        "source_evidence": [{"segment_index": 1}],
                    },
                ],
            },
        )

    repository = FakeRepository()
    monkeypatch.setattr(
        worker,
        "_apply_feature_builder",
        fake_apply_feature_builder,
    )

    result = asyncio.run(
        worker._process_feature_builder_backlog(
            repository=repository,
            settings=Settings(
                database_url=(
                    "postgresql://unused:unused@localhost/unused"
                ),
                research_max_reextraction_attempts=3,
            ),
        )
    )

    assert result == 1
    assert repository.terminal_args is not None
    terminal = repository.terminal_args["builder_summary"][
        "post_reextract_terminal"
    ]
    assert terminal["completed_feature_reextract_attempts"] == 1
    assert terminal["reason"] == (
        "no_deterministic_feature_spec_after_forced_reextract"
    )
    output = capsys.readouterr().out
    assert "reason=insufficient_source_evidence" in output
    assert "terminal_policy=post_reextract_no_deterministic_spec" in output
    assert "post_reextract_attempts=1" in output


def test_main_worker_skips_validation_when_isolated_runner_enabled(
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

    class FakeProposalService:
        def __init__(self, *, database_url: str):
            self.database_url = database_url

        async def create_next_validated_candidate(self):
            return None

    monkeypatch.setattr(
        worker,
        "get_settings",
        lambda: Settings(
            research_learning_enabled=True,
            research_isolated_runner_enabled=True,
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
        "PostgresStrategyProposalService",
        FakeProposalService,
    )
    monkeypatch.setattr(worker, "_ensure_feature_registry", no_registry)
    monkeypatch.setattr(worker, "_process_ingest", zero_stage)
    monkeypatch.setattr(worker, "_process_transcription", zero_stage)
    monkeypatch.setattr(worker, "_process_frames", zero_stage)
    monkeypatch.setattr(worker, "_process_vision", zero_stage)
    monkeypatch.setattr(worker, "_process_rule_extraction", zero_stage)
    monkeypatch.setattr(
        worker,
        "_process_candidate_validation",
        validate_stage,
    )
    monkeypatch.setattr(
        worker,
        "_process_capability_remediation",
        zero_stage,
    )
    monkeypatch.setattr(
        worker,
        "_process_feature_builder_backlog",
        feature_stage,
    )

    result = asyncio.run(worker.run_research_ingest_cycle())

    assert result["candidates_validated"] == 0
    assert result["features_built"] == 1
    assert events == ["feature_builder"]
