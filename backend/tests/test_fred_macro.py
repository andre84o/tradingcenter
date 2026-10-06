import asyncio
from decimal import Decimal
from uuid import uuid4

from app.ai.providers import ProviderResult
from app.config import Settings
from app.services.fred_macro import (
    FredMacroClient,
    fred_observation_params,
    parse_fred_observations,
    resolve_fred_vintage_date,
)
from app.services.intelligence import (
    _get_macro_context,
    neutral_news_context,
)


def test_fred_vintage_preserves_historical_date() -> None:
    assert resolve_fred_vintage_date(
        "2020-04-01",
        fred_today="2026-10-06",
    ) == "2020-04-01"


def test_fred_vintage_clamps_future_date_to_fred_today() -> None:
    assert resolve_fred_vintage_date(
        "2026-10-07",
        fred_today="2026-10-06",
    ) == "2026-10-06"


def test_fred_observation_request_is_point_in_time_pinned() -> None:
    params = fred_observation_params(
        series_id="CPIAUCSL",
        vintage_date="2020-04-01",
        api_key="secret",
    )

    assert params["realtime_start"] == "2020-04-01"
    assert params["realtime_end"] == "2020-04-01"
    assert params["observation_end"] == "2020-04-01"


def test_fred_observation_parser_skips_missing_values() -> None:
    parsed = parse_fred_observations(
        [
            {"date": "2020-04-03", "value": "."},
            {"date": "2020-04-02", "value": "0.63"},
            {"date": "2020-04-01", "value": "0.66"},
        ]
    )

    assert parsed == {
        "date": "2020-04-02",
        "value": 0.63,
        "previous_date": "2020-04-01",
        "previous_value": 0.66,
        "change": -0.03,
    }


def test_settings_parse_unique_fred_series() -> None:
    settings = Settings(
        fred_macro_series="DGS10,CPIAUCSL,DGS10"
    )

    assert settings.fred_macro_series_list == [
        "DGS10",
        "CPIAUCSL",
    ]


def test_macro_agent_receives_and_persists_fred_provenance() -> None:
    class FakeFredClient:
        async def fetch_context(self, *, as_of_date, series_ids):
            assert as_of_date == "2020-04-01"
            assert "DGS10" in series_ids
            return {
                "schema_version": "fred-macro-pit-v1",
                "provider": "fred",
                "point_in_time": True,
                "requested_as_of_date": as_of_date,
                "vintage_date": "2020-04-01",
                "available": True,
                "partial": False,
                "series_count": 1,
                "series": {
                    "DGS10": {
                        "series_id": "DGS10",
                        "label": "10-year Treasury yield",
                        "date": "2020-04-01",
                        "value": 0.62,
                        "previous_date": "2020-03-31",
                        "previous_value": 0.70,
                        "change": -0.08,
                    }
                },
                "errors": {},
            }

    class FakeRepository:
        def __init__(self) -> None:
            self.saved_outputs = []

        async def get_fresh_role_output(self, *, role, ttl_seconds):
            return None

        async def record_usage(self, *, run_id, result, purpose):
            return None

        async def save_output(self, *, run_id, result, parsed_output):
            self.saved_outputs.append(parsed_output)

    class FakeProviders:
        def __init__(self) -> None:
            self.prompt = ""

        async def call(self, *, role, system, prompt, **kwargs):
            assert role == "macro"
            self.prompt = prompt
            return ProviderResult(
                role="macro",
                provider="anthropic",
                model="claude-sonnet-5",
                text=(
                    '{"macro_regime":"risk_off","drivers":["falling yields"],'
                    '"btc_sensitivity":"neutral","eth_sensitivity":"neutral",'
                    '"uncertainties":[]}'
                ),
                input_tokens=100,
                output_tokens=40,
                cached_tokens=0,
                search_queries=0,
                source_urls=[],
                estimated_cost_usd=Decimal("0.001"),
                finish_reason="end_turn",
            )

    repository = FakeRepository()
    providers = FakeProviders()
    macro = asyncio.run(
        _get_macro_context(
            settings=Settings(
                fred_macro_enabled=True,
                fred_api_key="test-key",
            ),
            run_id=uuid4(),
            news=neutral_news_context(),
            quant_analysis={"symbols": {}},
            providers=providers,
            repository=repository,
            as_of_date="2020-04-01",
            fred_client=FakeFredClient(),
        )
    )

    fred = macro["deterministic_macro_context"]["fred"]
    assert fred["point_in_time"] is True
    assert fred["vintage_date"] == "2020-04-01"
    assert '"vintage_date":"2020-04-01"' in providers.prompt
    assert repository.saved_outputs[0] == macro


def test_fred_client_reports_partial_series_failures(monkeypatch) -> None:
    settings = Settings(fred_api_key="test-key")
    client = FredMacroClient(settings)

    async def fake_fetch_series(
        *,
        client,
        series_id,
        vintage_date,
    ):
        if series_id == "DGS10":
            return {
                "series_id": "DGS10",
                "label": "10-year Treasury yield",
                "date": vintage_date,
                "value": 4.0,
                "previous_date": None,
                "previous_value": None,
                "change": None,
                "source_url": "https://fred.stlouisfed.org/series/DGS10",
            }
        raise RuntimeError("provider failure")

    monkeypatch.setattr(
        client,
        "_fetch_series",
        fake_fetch_series,
    )

    context = asyncio.run(
        client.fetch_context(
            as_of_date="2020-04-01",
            series_ids=["DGS10", "CPIAUCSL"],
        )
    )

    assert context["available"] is True
    assert context["partial"] is True
    assert context["series_count"] == 1
    assert context["errors"]["CPIAUCSL"] == "RuntimeError"


def test_macro_cache_with_different_fred_as_of_date_is_not_reused() -> None:
    class FakeFredClient:
        async def fetch_context(self, *, as_of_date, series_ids):
            return {
                "schema_version": "fred-macro-pit-v1",
                "provider": "fred",
                "point_in_time": True,
                "requested_as_of_date": as_of_date,
                "vintage_date": as_of_date,
                "available": True,
                "partial": False,
                "series_count": 0,
                "series": {},
                "errors": {},
            }

    class FakeRepository:
        def __init__(self) -> None:
            self.saved_outputs = []
            self.cached_saved = False

        async def get_fresh_role_output(self, *, role, ttl_seconds):
            return {
                "provider": "anthropic",
                "model": "claude-sonnet-5",
                "output": {
                    "macro_regime": "risk_on",
                    "drivers": ["wrong vintage"],
                    "deterministic_macro_context": {
                        "fred": {
                            "requested_as_of_date": "2020-03-31",
                        }
                    },
                },
            }

        async def save_cached_role_output(self, **kwargs):
            self.cached_saved = True

        async def record_usage(self, *, run_id, result, purpose):
            return None

        async def save_output(self, *, run_id, result, parsed_output):
            self.saved_outputs.append(parsed_output)

    class FakeProviders:
        def __init__(self) -> None:
            self.called = False

        async def call(self, *, role, system, prompt, **kwargs):
            self.called = True
            return ProviderResult(
                role="macro",
                provider="anthropic",
                model="claude-sonnet-5",
                text=(
                    '{"macro_regime":"neutral","drivers":["correct vintage"],'
                    '"btc_sensitivity":"neutral","eth_sensitivity":"neutral",'
                    '"uncertainties":[]}'
                ),
                input_tokens=100,
                output_tokens=40,
                cached_tokens=0,
                search_queries=0,
                source_urls=[],
                estimated_cost_usd=Decimal("0.001"),
                finish_reason="end_turn",
            )

    repository = FakeRepository()
    providers = FakeProviders()
    macro = asyncio.run(
        _get_macro_context(
            settings=Settings(
                fred_macro_enabled=True,
                fred_api_key="test-key",
            ),
            run_id=uuid4(),
            news=neutral_news_context(),
            quant_analysis={"symbols": {}},
            providers=providers,
            repository=repository,
            as_of_date="2020-04-01",
            fred_client=FakeFredClient(),
        )
    )

    assert providers.called is True
    assert repository.cached_saved is False
    assert macro["drivers"] == ["correct vintage"]
    assert (
        macro["deterministic_macro_context"]["fred"]["requested_as_of_date"]
        == "2020-04-01"
    )
