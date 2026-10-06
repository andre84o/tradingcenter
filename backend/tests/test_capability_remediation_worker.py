import asyncio

from app.config import Settings
from app.workers import research as worker


def _approved_row(**overrides):
    row = {
        "request_fingerprint": "a" * 64,
        "decision_fingerprint": "b" * 64,
        "candidate_id": "11111111-1111-4111-8111-111111111111",
        "research_source_id": "22222222-2222-4222-8222-222222222222",
        "candidate_source_id": "22222222-2222-4222-8222-222222222222",
        "candidate_status": "rejected",
        "candidate_validation_summary": {
            "rejection_reason": "insufficient_source_evidence",
        },
        "normalized_feature_key": "higher_low",
        "requested_action": "REVIEW_FEATURE_SPEC",
        "status": "OPERATOR_APPROVED",
        "approval_mode": "OPERATOR",
        "next_stage_authorized": True,
        "generator_eligible": False,
        "reviewed_by": "andre",
        "authority": {
            "capability_building": False,
            "strategy_mutation": False,
            "risk_guard_mutation": False,
            "paper": False,
            "live": False,
        },
    }
    row.update(overrides)
    return row


def test_operator_approved_remediation_reopens_and_queues(capsys) -> None:
    class FakeRepository:
        def __init__(self):
            self.queue_args = None
            self.event = None

        async def get_next_operator_approved_capability_remediation(self):
            return _approved_row()

        async def queue_schema_reextraction(self, **kwargs):
            self.queue_args = kwargs
            return {
                "queued": True,
                "reason": "feature_spec_reextract",
                "lifecycle_reopened": True,
                "attempt_number": 1,
            }

        async def append_capability_remediation_event(self, *, event):
            self.event = event
            return True

    repository = FakeRepository()
    result = asyncio.run(
        worker._process_capability_remediation(
            repository=repository,
            settings=Settings(
                database_url="postgresql://unused:unused@localhost/unused",
                research_max_reextraction_attempts=3,
            ),
        )
    )

    assert result == 1
    assert repository.queue_args is not None
    assert repository.queue_args["allow_same_schema"] is True
    assert repository.queue_args[
        "capability_approval_request_fingerprint"
    ] == "a" * 64
    assert repository.event is not None
    assert repository.event["event_type"] == "remediation_queued"
    assert repository.event["payload"]["authority"]["paper"] is False
    assert repository.event["payload"]["authority"]["live"] is False
    output = capsys.readouterr().out
    assert "lifecycle_reopened=True" in output
    assert "execution_authority=false" in output


def test_recovered_consumed_approval_is_idempotent(capsys) -> None:
    class FakeRepository:
        def __init__(self):
            self.event = None

        async def get_next_operator_approved_capability_remediation(self):
            return _approved_row(candidate_status="needs_feature")

        async def queue_schema_reextraction(self, **kwargs):
            return {
                "queued": False,
                "reason": "approval_already_consumed",
                "reextraction_id": 12,
                "reextraction_status": "queued",
            }

        async def append_capability_remediation_event(self, *, event):
            self.event = event
            return True

    repository = FakeRepository()
    result = asyncio.run(
        worker._process_capability_remediation(
            repository=repository,
            settings=Settings(
                database_url="postgresql://unused:unused@localhost/unused",
                research_max_reextraction_attempts=3,
            ),
        )
    )

    assert result == 1
    assert repository.event is not None
    assert repository.event["event_type"] == "remediation_noop"
    output = capsys.readouterr().out
    assert "reason=approval_already_consumed" in output


def test_unsafe_remediation_is_audited_and_not_queued() -> None:
    class FakeRepository:
        def __init__(self):
            self.event = None
            self.queue_called = False

        async def get_next_operator_approved_capability_remediation(self):
            return _approved_row(requested_action="CONNECT_EXTERNAL_DATA")

        async def queue_schema_reextraction(self, **kwargs):
            self.queue_called = True
            raise AssertionError("blocked remediation must not queue")

        async def append_capability_remediation_event(self, *, event):
            self.event = event
            return True

    repository = FakeRepository()
    result = asyncio.run(
        worker._process_capability_remediation(
            repository=repository,
            settings=Settings(
                database_url="postgresql://unused:unused@localhost/unused",
                research_max_reextraction_attempts=3,
            ),
        )
    )

    assert result == 1
    assert repository.queue_called is False
    assert repository.event is not None
    assert repository.event["event_type"] == "remediation_blocked"
