from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.config import Settings
from app.dependencies.auth import require_authenticated_user
from app.main import app


class _CountingRepository:
    """Minimal advisor repository double that counts evidence collections."""

    def __init__(self) -> None:
        self.collect_calls = 0
        self.release: asyncio.Event | None = None

    async def collect_evidence(self, **kwargs: Any) -> dict[str, Any]:
        self.collect_calls += 1
        if self.release is not None:
            await self.release.wait()
        return {"generated_at": datetime.now(timezone.utc), "agents": []}

    async def get_ai_synthesis(self, *, semantic_fingerprint: str):
        return None


def _report_stub(evidence: dict[str, Any]) -> dict[str, Any]:
    return {"status": "READY", "generated_at": evidence["generated_at"].isoformat()}


def _client(monkeypatch, repository, settings) -> TestClient:
    async def authenticated_user() -> dict[str, str]:
        return {"id": "test-user"}

    app.dependency_overrides[require_authenticated_user] = authenticated_user
    monkeypatch.setattr(main_module, "_require_agent_advisor_repository", lambda: repository)
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)
    monkeypatch.setattr(main_module, "build_agent_advisor_report", _report_stub)
    return TestClient(app)


def test_report_is_served_from_cache_until_refresh(monkeypatch) -> None:
    repository = _CountingRepository()
    client = _client(monkeypatch, repository, Settings(_env_file=None, advisor_report_cache_seconds=120))
    try:
        first = client.get("/v1/advisor/report").json()
        second = client.get("/v1/advisor/report").json()
        assert repository.collect_calls == 1
        assert first["generated_at"] == second["generated_at"]
        # ai_synthesis is attached per request without touching the cache
        assert "ai_synthesis" in second
        assert "ai_synthesis" not in main_module._ADVISOR_REPORT_CACHE[(24, 30)][1]
        # the report carries its own semantic fingerprint for staleness checks
        assert isinstance(second["semantic_fingerprint"], str) and len(second["semantic_fingerprint"]) == 64
        assert "semantic_fingerprint" not in main_module._ADVISOR_REPORT_CACHE[(24, 30)][1]

        client.get("/v1/advisor/report?refresh=true")
        assert repository.collect_calls == 2

        # a different window is a different cache entry
        client.get("/v1/advisor/report?decision_hours=48")
        assert repository.collect_calls == 3
    finally:
        app.dependency_overrides.clear()


def test_cache_can_be_disabled(monkeypatch) -> None:
    repository = _CountingRepository()
    client = _client(monkeypatch, repository, Settings(_env_file=None, advisor_report_cache_seconds=0))
    try:
        client.get("/v1/advisor/report")
        client.get("/v1/advisor/report")
        assert repository.collect_calls == 2
    finally:
        app.dependency_overrides.clear()


def test_concurrent_requests_share_one_build(monkeypatch) -> None:
    repository = _CountingRepository()
    settings = Settings(_env_file=None, advisor_report_cache_seconds=120)
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)
    monkeypatch.setattr(main_module, "build_agent_advisor_report", _report_stub)

    async def scenario() -> None:
        repository.release = asyncio.Event()
        tasks = [
            asyncio.create_task(
                main_module._cached_advisor_report(repository, decision_hours=24, outcome_days=30)
            )
            for _ in range(5)
        ]
        await asyncio.sleep(0.01)
        repository.release.set()
        reports = await asyncio.gather(*tasks)
        assert repository.collect_calls == 1
        assert len({r["generated_at"] for r in reports}) == 1

    asyncio.run(scenario())


def test_cache_setting_is_bounded() -> None:
    with pytest.raises(ValueError):
        Settings(_env_file=None, advisor_report_cache_seconds=-1)
    with pytest.raises(ValueError):
        Settings(_env_file=None, advisor_report_cache_seconds=3601)


def test_unhandled_exception_returns_500_with_cors_for_allowed_origin(monkeypatch) -> None:
    async def authenticated_user() -> dict[str, str]:
        return {"id": "test-user"}

    def _boom():
        raise RuntimeError("evidence query exploded")

    app.dependency_overrides[require_authenticated_user] = authenticated_user
    monkeypatch.setattr(main_module, "_require_agent_advisor_repository", _boom)
    client = TestClient(app, raise_server_exceptions=False)
    try:
        allowed = main_module._app_settings.cors_allowed_origin_list[0]
        response = client.get("/v1/advisor/report", headers={"Origin": allowed})
        assert response.status_code == 500
        assert response.json() == {"detail": "Internal server error"}
        assert response.headers["access-control-allow-origin"] == allowed
        assert response.headers["access-control-allow-credentials"] == "true"

        response = client.get("/v1/advisor/report", headers={"Origin": "https://evil.example"})
        assert response.status_code == 500
        assert "access-control-allow-origin" not in response.headers
    finally:
        app.dependency_overrides.clear()


def test_report_never_presents_an_earlier_synthesis_as_current(monkeypatch) -> None:
    class _Repo(_CountingRepository):
        def __init__(self) -> None:
            super().__init__()
            self.latest = {"id": "old", "semantic_fingerprint": "deadbeef", "created_at": "2026-10-20T05:06:00+00:00"}

        async def get_ai_synthesis(self, *, semantic_fingerprint):
            return None

        async def get_latest_ai_synthesis(self):
            return self.latest

    repository = _Repo()
    client = _client(monkeypatch, repository, Settings(_env_file=None, advisor_report_cache_seconds=0))
    try:
        body = client.get("/v1/advisor/report").json()
        # The synthesis of an earlier diagnosis is kept apart from current.
        assert body["ai_synthesis"] is None
        assert body["ai_synthesis_previous"]["id"] == "old"
        assert body["ai_synthesis_stale"] is True
        assert body["semantic_fingerprint"] != "deadbeef"

        repository.latest = None
        body = client.get("/v1/advisor/report").json()
        assert body["ai_synthesis"] is None
        assert body["ai_synthesis_previous"] is None
        assert body["ai_synthesis_stale"] is False
    finally:
        app.dependency_overrides.clear()
