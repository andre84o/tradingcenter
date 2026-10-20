"""Research Hub: POST /v1/research/explain (DeepSeek, research_explain role)."""

from decimal import Decimal
from uuid import uuid4

from fastapi.testclient import TestClient

import app.main as main_module
from app.ai.catalog import get_model_spec
from app.ai.providers import ProviderResult
from app.config import Settings
from app.dependencies.auth import require_authenticated_user
from app.main import app
from app.services import research_explain


class FakeProviders:
    def __init__(self, text="Strategin handlade aldrig: stoppet avvisade alla entries."):
        self.text = text
        self.calls = []

    async def call(self, **kwargs):
        self.calls.append(kwargs)
        return ProviderResult(
            role="research_explain",
            provider="deepseek",
            model="deepseek-flash",
            text=self.text,
            input_tokens=900,
            output_tokens=120,
            cached_tokens=0,
            search_queries=0,
            source_urls=[],
            estimated_cost_usd=Decimal("0.00021"),
        )


EXPERIMENT_ID = uuid4()
EXPERIMENT = {
    "id": EXPERIMENT_ID,
    "name": "breakout-trend-v2 A BTC/USD",
    "lineage": "breakout-trend-v2-1h",
    "symbol": "BTC/USD",
    "status": "completed",
    "strategy_type": "research_rule_spec_v1",
    "evaluation_start": "2021-06-01T00:00:00+00:00",
    "evaluation_end": "2023-10-04T00:00:00+00:00",
    "updated_at": "2026-10-20T19:00:00+00:00",
    "summary": {
        "strategy": {"trade_count": 0, "compound_return_pct": "0"},
        "evidence_level": "REJECTED",
        "windows": [{"huge": "x" * 50000}],
    },
}


class FakeResultsRepository:
    async def get_experiment(self, *, experiment_id):
        return dict(EXPERIMENT) if experiment_id == EXPERIMENT_ID else None

    async def get_experiment_windows(self, *, experiment_id):
        return [{"window_index": 1, "trade_count": 0, "strategy_return_pct": "0"}]


def _client(monkeypatch, settings, providers, recorded):
    async def authenticated_user():
        return {"id": "22222222-2222-4222-8222-222222222222"}

    async def record(database_url, result):
        recorded.append((database_url, result.estimated_cost_usd))

    app.dependency_overrides[require_authenticated_user] = authenticated_user
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)
    monkeypatch.setattr(
        main_module, "_require_research_results_repository", FakeResultsRepository
    )
    monkeypatch.setattr(main_module, "_research_explain_ai_client", lambda s: providers)
    monkeypatch.setattr(research_explain, "_record_usage", record)
    research_explain._cache.clear()
    return TestClient(app)


def _settings(**overrides):
    return Settings(
        _env_file=None,
        database_backend="postgres",
        database_url="postgresql://test/test",
        **overrides,
    )


def test_role_is_deepseek_flash_without_thinking():
    spec = get_model_spec("research_explain")
    assert (spec.provider, spec.model, spec.deepseek_thinking) == (
        "deepseek", "deepseek-flash", "disabled",
    )
    assert Settings(_env_file=None).ai_role_enabled("research_explain") is True


def test_explains_an_experiment_records_cost_and_caches(monkeypatch):
    providers, recorded = FakeProviders(), []
    try:
        client = _client(monkeypatch, _settings(), providers, recorded)
        response = client.post(
            "/v1/research/explain", json={"experiment_id": str(EXPERIMENT_ID)}
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["explanation"].startswith("Strategin handlade aldrig")
        assert body["provider"] == "deepseek"
        assert body["cached"] is False
        call = providers.calls[0]
        assert call["role"] == "research_explain"
        assert call["prompt"].startswith(
            "Du är en trading-expert. Här är resultatet av ett strategitest: "
        )
        assert call["prompt"].endswith("Var kortfattad och konkret.")
        assert '"evidence_level": "REJECTED"' in call["prompt"]
        # The per-window list in the summary is not sent; windows are compact.
        assert "huge" not in call["prompt"]
        assert recorded == [("postgresql://test/test", Decimal("0.00021"))]

        again = client.post(
            "/v1/research/explain", json={"experiment_id": str(EXPERIMENT_ID)}
        )
        assert again.json()["cached"] is True
        assert len(providers.calls) == 1
    finally:
        app.dependency_overrides.clear()


def test_explains_a_supplied_summary(monkeypatch):
    providers, recorded = FakeProviders("Kort svar."), []
    try:
        client = _client(monkeypatch, _settings(), providers, recorded)
        response = client.post(
            "/v1/research/explain", json={"summary": {"trade_count": 3}}
        )
        assert response.status_code == 200, response.text
        assert response.json()["experiment_id"] is None
        assert '"trade_count": 3' in providers.calls[0]["prompt"]
    finally:
        app.dependency_overrides.clear()


def test_explain_is_gated_and_validated(monkeypatch):
    providers, recorded = FakeProviders(), []
    try:
        client = _client(
            monkeypatch,
            _settings(research_explain_ai_enabled=False),
            providers,
            recorded,
        )
        assert client.post(
            "/v1/research/explain", json={"experiment_id": str(EXPERIMENT_ID)}
        ).status_code == 409

        client = _client(monkeypatch, _settings(), providers, recorded)
        assert client.post("/v1/research/explain", json={}).status_code == 422
        assert client.post(
            "/v1/research/explain", json={"experiment_id": str(uuid4())}
        ).status_code == 404
        assert client.post(
            "/v1/research/explain", json={"summary": {"x": "y" * 30000}}
        ).status_code == 413
        assert providers.calls == []
        assert recorded == []
    finally:
        app.dependency_overrides.clear()
