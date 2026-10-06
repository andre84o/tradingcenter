from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import app.services.knowledge_maintenance as maintenance


BASE_TIME = datetime(2026, 10, 6, 8, 0, tzinfo=timezone.utc)


class _Repository:
    def __init__(self, *, last: dict | None, items: list[dict]) -> None:
        self.last = last
        self.items = items
        self.list_calls: list[dict] = []
        self.records: list[dict] = []

    async def get_last_completed_maintenance_run(
        self,
        *,
        run_kind: str,
    ):
        return self.last

    async def list_items(self, **kwargs):
        self.list_calls.append(kwargs)
        return list(self.items)

    async def record_maintenance_run(self, **kwargs):
        self.records.append(kwargs)
        return {"reused": False, **kwargs}


def _update_result() -> dict:
    return {
        "relations": {
            "scan_complete": True,
            "relation_count": 1,
            "persisted_count": 1,
            "reused_count": 0,
            "relation_type_counts": {"SUPPORTS": 1},
        },
        "reevaluation": {
            "scan_complete": True,
            "trigger_count": 1,
            "persisted_count": 1,
            "reused_count": 0,
            "evaluations": [],
        },
    }


def test_daily_uses_last_completed_window(monkeypatch) -> None:
    calls: list[dict] = []

    async def fake_update(**kwargs):
        calls.append(kwargs)
        return _update_result()

    monkeypatch.setattr(
        maintenance,
        "process_knowledge_item_update",
        fake_update,
    )
    last_end = BASE_TIME - timedelta(days=1)
    repository = _Repository(
        last={"window_end": last_end},
        items=[{"id": "knowledge-1"}],
    )

    result = asyncio.run(
        maintenance.run_daily_consolidation(
            repository=repository,
            as_of=BASE_TIME,
        )
    )

    assert result["run_kind"] == maintenance.DAILY_RUN_KIND
    assert result["item_count"] == 1
    assert result["relation_count"] == 1
    assert result["trigger_count"] == 1
    assert repository.list_calls[0]["created_after"] == last_end
    assert repository.list_calls[0]["created_before"] == BASE_TIME
    assert calls[0]["candidate_limit"] == (
        maintenance.DAILY_CANDIDATE_LIMIT
    )
    assert repository.records[-1]["status"] == "completed"
    assert not any(result["authority"].values())


def test_weekly_scans_all_current_memory(monkeypatch) -> None:
    calls: list[dict] = []

    async def fake_update(**kwargs):
        calls.append(kwargs)
        return _update_result()

    monkeypatch.setattr(
        maintenance,
        "process_knowledge_item_update",
        fake_update,
    )
    repository = _Repository(
        last=None,
        items=[
            {"id": "knowledge-1"},
            {"id": "knowledge-2"},
        ],
    )

    result = asyncio.run(
        maintenance.run_weekly_reevaluation(
            repository=repository,
            as_of=BASE_TIME,
        )
    )

    assert result["run_kind"] == maintenance.WEEKLY_RUN_KIND
    assert result["item_count"] == 2
    assert "created_after" not in repository.list_calls[0]
    assert repository.list_calls[0]["created_before"] == BASE_TIME
    assert all(
        call["candidate_limit"]
        == maintenance.WEEKLY_CANDIDATE_LIMIT
        for call in calls
    )
    assert repository.records[-1]["status"] == "completed"
