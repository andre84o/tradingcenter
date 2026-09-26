import asyncio
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from app.ai.catalog import estimate_cost_usd, get_model_spec
from app.ai.providers import ProviderResult
from app.services.intelligence import (
    IntelligenceError,
    _call_and_store,
    parse_json_object,
    validate_final_decisions,
)


def test_parse_json_object_accepts_markdown_fence() -> None:
    fence = chr(96) * 3
    payload = parse_json_object(
        fence
        + "json\n"
        + '{"market_regime":"neutral","events":[]}'
        + "\n"
        + fence
    )

    assert payload["market_regime"] == "neutral"


def test_parse_json_object_rejects_truncated_json() -> None:
    with pytest.raises(IntelligenceError):
        parse_json_object('{"symbols":{"BTC/USD":{"bias":"bullish"')


def test_validate_final_decisions_requires_every_symbol() -> None:
    payload = {
        "decisions": [
            {
                "symbol": "BTC/USD",
                "action": "hold",
                "confidence": 0.6,
                "thesis": "Mixed evidence.",
                "risk_note": "No clear edge.",
            }
        ]
    }

    with pytest.raises(IntelligenceError):
        validate_final_decisions(
            payload,
            symbols=["BTC/USD", "ETH/USD"],
        )


def test_validate_final_decisions_normalizes_valid_payload() -> None:
    payload = {
        "decisions": [
            {
                "symbol": "btc/usd",
                "action": "BUY",
                "confidence": 0.7,
                "thesis": "Momentum confirms.",
                "risk_note": "Event risk.",
            },
            {
                "symbol": "ETH/USD",
                "action": "hold",
                "confidence": 0.5,
                "thesis": "Signals conflict.",
                "risk_note": "Weak edge.",
            },
        ],
        "portfolio_note": "Keep exposure controlled.",
    }

    result = validate_final_decisions(
        payload,
        symbols=["BTC/USD", "ETH/USD"],
    )

    assert result["advisory_only"] is True
    assert result["decisions"][0]["action"] == "buy"


def test_gemini_cost_uses_current_introductory_rates() -> None:
    cost = estimate_cost_usd(
        spec=get_model_spec("news"),
        input_tokens=1000,
        output_tokens=100,
        search_queries=1,
        at=datetime(2026, 9, 26, tzinfo=timezone.utc),
    )

    assert cost == Decimal("0.01512500")


def test_deepseek_offpeak_cost() -> None:
    cost = estimate_cost_usd(
        spec=get_model_spec("quant"),
        input_tokens=1000,
        output_tokens=100,
        at=datetime(2026, 9, 26, 12, 0, tzinfo=timezone.utc),
    )

    assert cost == Decimal("0.00021000")


def test_call_and_store_retries_malformed_json_and_records_both_calls() -> None:
    class FakeProviders:
        def __init__(self) -> None:
            self.calls = 0

        async def call(self, *, role: str, system: str, prompt: str):
            self.calls += 1
            text = '{"broken":' if self.calls == 1 else '{"ok":true}'
            return ProviderResult(
                role=role,
                provider="deepseek",
                model="deepseek-flash",
                text=text,
                input_tokens=10,
                output_tokens=10,
                cached_tokens=0,
                search_queries=0,
                source_urls=[],
                estimated_cost_usd=Decimal("0.001"),
                finish_reason="stop",
            )

    class FakeRepository:
        def __init__(self) -> None:
            self.usages: list[str] = []
            self.outputs: list[dict] = []

        async def record_usage(self, *, run_id, result, purpose):
            self.usages.append(purpose)

        async def save_output(self, *, run_id, result, parsed_output):
            self.outputs.append(parsed_output)

    providers = FakeProviders()
    repository = FakeRepository()

    _, parsed = asyncio.run(
        _call_and_store(
            role="quant",
            prompt="Return JSON.",
            run_id=uuid4(),
            providers=providers,
            repository=repository,
        )
    )

    assert parsed == {"ok": True}
    assert providers.calls == 2
    assert repository.usages == [
        "shared_intelligence:quant",
        "shared_intelligence:quant:json_retry",
    ]
    assert repository.outputs == [{"ok": True}]
