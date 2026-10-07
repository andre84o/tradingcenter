from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID

from fastapi.testclient import TestClient

import app.main as main_module
from app.dependencies.auth import require_authenticated_user
from app.main import app


EXPERIMENT_ID = UUID("11111111-1111-4111-8111-111111111111")
NOW = datetime(2026, 10, 3, tzinfo=timezone.utc)


class FakeResearchResultsRepository:
    def __init__(self) -> None:
        self.filters = None

    async def get_experiments(self, **kwargs):
        self.filters = kwargs
        return [_detail_row()]

    async def get_experiment(self, *, experiment_id):
        if experiment_id != EXPERIMENT_ID:
            return None
        return _detail_row()

    async def get_experiment_windows(self, *, experiment_id):
        assert experiment_id == EXPERIMENT_ID
        return [_window_row()]


def _detail_row() -> dict:
    return {
        "id": EXPERIMENT_ID,
        "candidate_id": None,
        "name": "trend-pullback-v1 walk-forward",
        "experiment_type": "walk_forward",
        "status": "completed",
        "symbol": "BTC/USD",
        "lineage": "trend-pullback-v1",
        "strategy_type": "trend_pullback_v1",
        "mode": "research",
        "evaluation_start": datetime(
            2019, 1, 1, tzinfo=timezone.utc
        ),
        "evaluation_end": datetime(
            2026, 7, 1, tzinfo=timezone.utc
        ),
        "strategy_version": "trend-pullback-v1",
        "window_count": 1,
        "summary": {
            "window_count": 1,
            "strategy": {
                "compound_return_pct": "2.5",
                "trade_count": 3,
            },
        },
        "created_at": NOW,
        "completed_at": NOW,
        "train_days": 365,
        "test_days": 90,
        "purge_minutes": 1440,
        "embargo_days": 7,
        "benchmark_interval_minutes": 240,
        "benchmark_sma_lookback": 20,
        "structure_cache_mode": "require",
        "config_snapshot": {"ai_provider_calls": 0},
        "error_metadata": {},
        "started_at": NOW,
        "updated_at": NOW,
    }


def _window_row() -> dict:
    return {
        "id": 1,
        "experiment_id": EXPERIMENT_ID,
        "window_index": 1,
        "train_start": datetime(
            2020, 1, 1, tzinfo=timezone.utc
        ),
        "train_end": datetime(
            2020, 12, 31, tzinfo=timezone.utc
        ),
        "test_start": datetime(
            2021, 1, 1, tzinfo=timezone.utc
        ),
        "test_end": datetime(
            2021, 4, 1, tzinfo=timezone.utc
        ),
        "embargo_end": datetime(
            2021, 4, 8, tzinfo=timezone.utc
        ),
        "strategy_return_pct": "2.5",
        "max_drawdown_pct": "3.0",
        "trade_count": 3,
        "wins": 2,
        "losses": 1,
        "win_rate_pct": "66.66666667",
        "profit_factor": "3.0",
        "buy_hold_return_pct": "1.0",
        "buy_hold_max_drawdown_pct": "4.0",
        "sma_return_pct": "0.5",
        "sma_max_drawdown_pct": "3.5",
        "strategy_minus_buy_hold_pct": "1.5",
        "strategy_minus_sma_pct": "2.0",
        "trend_regime": "bull",
        "volatility_regime": "normal",
        "realized_bar_volatility_pct": "1.2",
        "historical_structure_cache": {"cache_hits": 10},
        "regime_metadata": {"retrospective_only": True},
        "result": {"lookahead_controls": {"purge_minutes": 1440}},
        "created_at": NOW,
        "updated_at": NOW,
    }


def _client(monkeypatch):
    repository = FakeResearchResultsRepository()

    async def authenticated_user():
        return {"id": "22222222-2222-4222-8222-222222222222"}

    app.dependency_overrides[
        require_authenticated_user
    ] = authenticated_user
    monkeypatch.setattr(
        main_module,
        "get_settings",
        lambda: SimpleNamespace(
            database_backend="postgres",
            database_url="postgresql://test",
        ),
    )
    monkeypatch.setattr(
        main_module,
        "create_research_results_repository",
        lambda settings: repository,
    )
    return TestClient(app), repository


def test_research_experiment_list_filters_and_schema(monkeypatch) -> None:
    client, repository = _client(monkeypatch)
    try:
        response = client.get(
            "/v1/research/experiments",
            params={
                "lineage": "trend-pullback-v1",
                "symbol": "btc/usd",
                "experiment_type": "walk_forward",
                "status": "completed",
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    payload = response.json()
    assert payload["experiments"][0]["id"] == str(EXPERIMENT_ID)
    assert payload["experiments"][0]["window_count"] == 1
    assert repository.filters == {
        "lineage": "trend-pullback-v1",
        "symbol": "BTC/USD",
        "experiment_type": "walk_forward",
        "exclude_experiment_type": None,
        "status": "completed",
        "limit": 50,
        "offset": 0,
    }


def test_research_experiment_list_supports_offset_and_exclusion(monkeypatch) -> None:
    client, repository = _client(monkeypatch)
    try:
        response = client.get(
            "/v1/research/experiments",
            params={
                "exclude_experiment_type": "walk_forward",
                "limit": 20,
                "offset": 40,
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert repository.filters == {
        "lineage": None,
        "symbol": None,
        "experiment_type": None,
        "exclude_experiment_type": "walk_forward",
        "status": None,
        "limit": 20,
        "offset": 40,
    }


def test_research_experiment_list_rejects_negative_offset(monkeypatch) -> None:
    client, _ = _client(monkeypatch)
    try:
        response = client.get(
            "/v1/research/experiments",
            params={"offset": -1},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 400
    assert response.json()["detail"] == "offset must be zero or greater"


def test_research_experiment_detail_and_windows_schema(monkeypatch) -> None:
    client, _ = _client(monkeypatch)
    try:
        detail = client.get(
            f"/v1/research/experiments/{EXPERIMENT_ID}"
        )
        windows = client.get(
            f"/v1/research/experiments/{EXPERIMENT_ID}/windows"
        )
    finally:
        app.dependency_overrides.clear()

    assert detail.status_code == 200
    assert detail.json()["status"] == "completed"
    assert detail.json()["structure_cache_mode"] == "require"

    assert windows.status_code == 200
    payload = windows.json()
    assert payload["experiment_id"] == str(EXPERIMENT_ID)
    assert len(payload["windows"]) == 1
    assert payload["windows"][0]["window_index"] == 1
    assert payload["windows"][0]["trend_regime"] == "bull"


def test_research_experiment_missing_returns_404(monkeypatch) -> None:
    client, _ = _client(monkeypatch)
    missing = UUID("33333333-3333-4333-8333-333333333333")
    try:
        response = client.get(
            f"/v1/research/experiments/{missing}"
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 404
    assert response.json()["detail"] == "Research experiment not found"
