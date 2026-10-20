"""Research Hub API: POST /v1/research/explain and the card endpoints."""

from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

import app.main as main_module
from app.ai.catalog import get_model_spec
from app.ai.providers import ProviderResult
from app.config import Settings
from app.dependencies.auth import require_authenticated_user
from app.main import app
from app.services import research_explain
from app.services.research_hub_repository import ResearchHubExperimentNotFound

USER_ID = "22222222-2222-4222-8222-222222222222"


class FakeProviders:
    # DeepSeek answers in JSON mode (app/ai/providers.py).
    def __init__(self, text='{"forklaring": "Strategin handlade aldrig: stoppet avvisade alla entries."}'):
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


class FakeHub:
    def __init__(self):
        self.explanations = {}
        self.cards = {}

    async def get_explanation(self, *, experiment_id, experiment_version, prompt_version):
        return self.explanations.get((experiment_id, experiment_version, prompt_version))

    async def save_explanation(self, *, experiment_id, experiment_version, prompt_version, **fields):
        row = {**fields, "created_at": datetime(2026, 10, 20, tzinfo=timezone.utc)}
        self.explanations.setdefault((experiment_id, experiment_version, prompt_version), row)
        return self.explanations[(experiment_id, experiment_version, prompt_version)]

    async def add_card(self, *, experiment_id, added_by):
        if experiment_id != EXPERIMENT_ID:
            raise ResearchHubExperimentNotFound("Research experiment not found")
        if experiment_id in self.cards:
            return False
        self.cards[experiment_id] = added_by
        return True

    async def remove_card(self, *, experiment_id):
        return self.cards.pop(experiment_id, None) is not None

    async def list_cards(self):
        rows = []
        for experiment_id in self.cards:
            stored = next(
                (
                    (key, row)
                    for key, row in self.explanations.items()
                    if key[0] == experiment_id
                ),
                None,
            )
            row = {**EXPERIMENT, "added_at": "2026-10-20T20:00:00+00:00"}
            if stored:
                (_, version, prompt), explanation = stored
                row.update(
                    explanation_text=explanation["explanation"],
                    explanation_provider=explanation["provider"],
                    explanation_model=explanation["model"],
                    explanation_cost_usd=explanation["estimated_cost_usd"],
                    explanation_created_at=explanation["created_at"],
                    explanation_experiment_version=version,
                    explanation_prompt_version=prompt,
                )
            rows.append(row)
        return rows


def _client(monkeypatch, settings, providers, recorded, hub):
    async def authenticated_user():
        return {"id": USER_ID}

    async def record(database_url, result):
        recorded.append((database_url, result.estimated_cost_usd))

    app.dependency_overrides[require_authenticated_user] = authenticated_user
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)
    monkeypatch.setattr(
        main_module, "_require_research_results_repository", FakeResultsRepository
    )
    monkeypatch.setattr(main_module, "_research_explain_ai_client", lambda s: providers)
    monkeypatch.setattr(main_module, "_research_hub_repository", lambda s: hub)
    monkeypatch.setattr(research_explain, "_record_usage", record)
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


def test_explanation_is_stored_and_served_without_a_second_call(monkeypatch):
    providers, recorded, hub = FakeProviders(), [], FakeHub()
    try:
        client = _client(monkeypatch, _settings(), providers, recorded, hub)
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
        # JSON mode needs the word JSON in the prompt.
        assert "JSON" in call["system"]
        assert '"evidence_level": "REJECTED"' in call["prompt"]
        # The per-window list in the summary is not sent; windows are compact.
        assert "huge" not in call["prompt"]
        assert recorded == [("postgresql://test/test", Decimal("0.00021"))]
        assert list(hub.explanations) == [
            (EXPERIMENT_ID, EXPERIMENT["updated_at"], research_explain.PROMPT_VERSION)
        ]

        again = client.post(
            "/v1/research/explain", json={"experiment_id": str(EXPERIMENT_ID)}
        )
        assert again.json()["cached"] is True
        assert again.json()["explanation"] == body["explanation"]
        assert len(providers.calls) == 1
        assert len(recorded) == 1
    finally:
        app.dependency_overrides.clear()


def test_explains_a_supplied_summary_without_storing(monkeypatch):
    providers, recorded, hub = FakeProviders('{"forklaring": "Kort svar."}'), [], FakeHub()
    try:
        client = _client(monkeypatch, _settings(), providers, recorded, hub)
        response = client.post(
            "/v1/research/explain", json={"summary": {"trade_count": 3}}
        )
        assert response.status_code == 200, response.text
        assert response.json()["experiment_id"] is None
        assert '"trade_count": 3' in providers.calls[0]["prompt"]
        assert hub.explanations == {}
    finally:
        app.dependency_overrides.clear()


def test_explain_is_gated_and_validated(monkeypatch):
    providers, recorded, hub = FakeProviders(), [], FakeHub()
    try:
        client = _client(
            monkeypatch,
            _settings(research_explain_ai_enabled=False),
            providers,
            recorded,
            hub,
        )
        assert client.post(
            "/v1/research/explain", json={"experiment_id": str(EXPERIMENT_ID)}
        ).status_code == 409

        client = _client(monkeypatch, _settings(), providers, recorded, hub)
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


def test_cards_are_only_the_ones_added(monkeypatch):
    providers, recorded, hub = FakeProviders(), [], FakeHub()
    try:
        client = _client(monkeypatch, _settings(), providers, recorded, hub)
        assert client.get("/v1/research/hub/cards").json() == {"cards": []}

        added = client.post(
            "/v1/research/hub/cards", json={"experiment_id": str(EXPERIMENT_ID)}
        )
        assert added.status_code == 200, added.text
        assert added.json()["added"] is True
        assert hub.cards == {EXPERIMENT_ID: USER_ID}
        assert client.post(
            "/v1/research/hub/cards", json={"experiment_id": str(EXPERIMENT_ID)}
        ).json()["added"] is False
        assert client.post(
            "/v1/research/hub/cards", json={"experiment_id": str(uuid4())}
        ).status_code == 404

        cards = client.get("/v1/research/hub/cards").json()["cards"]
        assert [UUID(c["id"]) for c in cards] == [EXPERIMENT_ID]
        assert cards[0]["explanation"] is None

        client.post("/v1/research/explain", json={"experiment_id": str(EXPERIMENT_ID)})
        stored = client.get("/v1/research/hub/cards").json()["cards"][0]["explanation"]
        assert stored["explanation"].startswith("Strategin handlade aldrig")
        assert stored["current"] is True

        removed = client.delete(f"/v1/research/hub/cards/{EXPERIMENT_ID}")
        assert removed.json()["removed"] is True
        assert client.get("/v1/research/hub/cards").json() == {"cards": []}
    finally:
        app.dependency_overrides.clear()


def test_stored_explanation_of_an_older_version_is_not_current():
    card = research_explain.research_hub_card({
        **EXPERIMENT,
        "explanation_text": "Gammal.",
        "explanation_provider": "deepseek",
        "explanation_model": "deepseek-flash",
        "explanation_cost_usd": Decimal("0.0002"),
        "explanation_created_at": datetime(2026, 10, 19, tzinfo=timezone.utc),
        "explanation_experiment_version": "2026-10-19T00:00:00+00:00",
        "explanation_prompt_version": research_explain.PROMPT_VERSION,
    })
    assert card["explanation"]["current"] is False
    assert not any(key.startswith("explanation_") for key in card)


def test_answer_text_reads_json_mode_and_tolerates_plain_text():
    assert research_explain.answer_text('{"forklaring": " Hej. "}', "forklaring") == "Hej."
    assert research_explain.answer_text('```json\n{"forklaring": "Hej."}\n```', "forklaring") == "Hej."
    assert research_explain.answer_text("Bara text.", "forklaring") == "Bara text."
    assert research_explain.answer_text('{"annat": "x"}', "forklaring") == ""


class FakeProposalRepository:
    def __init__(self):
        self.rows = {}

    async def approve(self, *, proposal_id, approved_by):
        row = self.rows.get(proposal_id)
        if row is None or row["status"] != "proposed":
            return None
        row.update(status="approved", approved_at=datetime(2026, 10, 21, tzinfo=timezone.utc), approved_by=approved_by)
        return dict(row)

    async def get(self, *, proposal_id):
        return self.rows.get(proposal_id)


def test_approve_marks_the_proposal_and_runs_nothing(monkeypatch):
    providers, recorded, hub = FakeProviders(), [], FakeHub()
    repository = FakeProposalRepository()
    proposal_id = uuid4()
    repository.rows[proposal_id] = {"id": proposal_id, "status": "proposed"}
    try:
        client = _client(monkeypatch, _settings(), providers, recorded, hub)
        monkeypatch.setattr(main_module, "_research_proposal_repository", lambda s: repository)
        response = client.post(f"/v1/research/proposals/{proposal_id}/approve")
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "approved"
        assert repository.rows[proposal_id]["approved_by"] == USER_ID
        # Approving twice or an unknown proposal fails; no AI call, no run.
        assert client.post(f"/v1/research/proposals/{proposal_id}/approve").status_code == 409
        assert client.post(f"/v1/research/proposals/{uuid4()}/approve").status_code == 404
        assert providers.calls == []
    finally:
        app.dependency_overrides.clear()


def test_card_carries_the_latest_ai_proposal():
    proposal_id = uuid4()
    card = research_explain.research_hub_card({
        **EXPERIMENT,
        "proposal_id": proposal_id,
        "proposal_status": "proposed",
        "proposal_explanation": "Stoppet ligger för nära.",
        "proposal_parameter": "stop_min_distance_atr",
        "proposal_current_value": Decimal("1.00000000"),
        "proposal_proposed_value": Decimal("0.60000000"),
        "proposal_created_at": datetime(2026, 10, 21, tzinfo=timezone.utc),
        "proposal_rerun_entry_id": None,
    })
    assert card["ai_proposal"] == {
        "id": str(proposal_id),
        "status": "proposed",
        "explanation": "Stoppet ligger för nära.",
        "parameter": "stop_min_distance_atr",
        "current_value": "1",
        "proposed_value": "0.6",
        "created_at": "2026-10-21T00:00:00+00:00",
        "rerun_entry_id": None,
    }
    assert not any(key.startswith("proposal_") for key in card)
    assert research_explain.research_hub_card(dict(EXPERIMENT))["ai_proposal"] is None
