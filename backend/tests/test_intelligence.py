import asyncio
import json
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from app.ai.budget import AIProviderBudgetExceededError
from app.ai.catalog import estimate_cost_usd, get_model_spec
from app.ai.providers import (
    AIProviderClient,
    AIProviderDisabledError,
    ProviderResult,
)
from app.config import Settings
from app.services.intelligence import (
    IntelligenceError,
    _call_and_store,
    _event_risk_level,
    _get_news_context,
    compact_quant_analysis_context,
    compact_quant_context,
    critic_has_flags,
    neutral_critic_context,
    neutral_macro_context,
    neutral_quant_analysis,
    quant_macro_disagreements,
    run_intelligence_cycle,
    _get_macro_context,
    neutral_news_context,
    normalize_news_output,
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


def test_quant_macro_disagreement_is_deterministic() -> None:
    quant = {
        "symbols": {
            "BTC/USD": {"bias": "bullish"},
            "ETH/USD": {"bias": "neutral"},
        }
    }
    macro = {"macro_regime": "risk_on"}

    assert quant_macro_disagreements(
        quant_analysis=quant,
        macro=macro,
        symbols=["BTC/USD", "ETH/USD"],
    ) == ["ETH/USD"]


def test_neutral_critic_has_no_flags() -> None:
    critic = neutral_critic_context(
        ["BTC/USD", "ETH/USD"]
    )

    assert critic["critic_skipped"] is True
    assert critic_has_flags(
        critic,
        symbols=["BTC/USD", "ETH/USD"],
    ) is False


def test_neutral_ai_kill_switch_contexts_are_safe() -> None:
    quant = neutral_quant_analysis(
        ["BTC/USD", "ETH/USD"],
        reason="quant disabled",
    )
    macro = neutral_macro_context(reason="macro disabled")
    critic = neutral_critic_context(
        ["BTC/USD", "ETH/USD"],
        reason="critic disabled",
    )

    assert quant["agent_disabled"] is True
    assert quant["symbols"]["BTC/USD"]["bias"] == "neutral"
    assert macro["agent_disabled"] is True
    assert macro["macro_regime"] == "neutral"
    assert critic["agent_disabled"] is True
    assert critic["risk_level"] == "low"
    assert critic_has_flags(
        critic,
        symbols=["BTC/USD", "ETH/USD"],
    ) is False


def test_provider_boundary_rejects_disabled_quant() -> None:
    client = AIProviderClient(
        Settings(
            deepseek_quant_enabled=False,
            deepseek_api_key="should-not-be-used",
        )
    )

    with pytest.raises(
        AIProviderDisabledError,
        match="quant",
    ):
        asyncio.run(
            client.call(
                role="quant",
                system="system",
                prompt="prompt",
            )
        )


def test_all_paper_ai_kill_switches_fail_soft_without_provider_calls() -> None:
    intervals = [1, 5, 15, 60, 240, 1440]
    snapshots = {
        symbol: {
            str(interval): {
                "id": index * 10 + interval,
                "interval_minutes": interval,
                "close_price": "100",
                "atr_14": "1",
                "volatility_20_pct": "1",
                "score": "0",
                "bias": "neutral",
            }
            for interval in intervals
        }
        for index, symbol in enumerate(
            ["BTC/USD", "ETH/USD"],
            start=1,
        )
    }

    class FakeRepository:
        def __init__(self) -> None:
            self.saved_outputs: list[tuple[str, str, dict]] = []
            self.completed: dict | None = None

        async def get_latest_quant_snapshots(self, **kwargs):
            return snapshots

        async def create_run(self, **kwargs):
            return uuid4()

        async def save_output(
            self,
            *,
            run_id,
            result,
            parsed_output,
        ):
            self.saved_outputs.append(
                (result.role, result.model, parsed_output)
            )

        async def complete_run(
            self,
            *,
            run_id,
            final_decisions,
        ):
            self.completed = final_decisions
            return Decimal("0")

        async def fail_run(self, **kwargs):
            raise AssertionError("disabled AI roles must not fail the run")

    class NoProviderCalls:
        async def call(self, **kwargs):
            raise AssertionError(
                "provider call attempted while all PAPER AI roles disabled"
            )

    repository = FakeRepository()
    result = asyncio.run(
        run_intelligence_cycle(
            settings=Settings(
                database_backend="supabase",
                deepseek_quant_enabled=False,
                claude_macro_enabled=False,
                claude_critic_enabled=False,
                openai_synthesis_enabled=False,
            ),
            repository=repository,
            providers=NoProviderCalls(),
        )
    )

    assert result["estimated_ai_cost_usd"] == "0"
    saved = {
        role: (model, output)
        for role, model, output in repository.saved_outputs
    }
    assert saved["quant"][0] == "kill-switch-v1"
    assert saved["quant"][1]["agent_disabled"] is True
    assert saved["macro"][0] == "kill-switch-v1"
    assert saved["macro"][1]["macro_regime"] == "neutral"
    assert saved["critic"][0] == "kill-switch-v1"
    assert saved["critic"][1]["risk_level"] == "low"

    gate = result["final_decisions"]["analysis_gate"]
    assert gate["deepseek_macro_disagreements"] == []
    assert gate["critic_called"] is False
    assert gate["openai_synthesis_called"] is False
    assert gate["gate_inputs_enabled"] is False
    assert gate["kill_switches"] == {
        "deepseek_quant_enabled": False,
        "claude_macro_enabled": False,
        "claude_critic_enabled": False,
        "openai_synthesis_enabled": False,
    }


def test_snapshot_mode_links_exact_snapshot_to_intelligence_run() -> None:
    intervals = [1, 5, 15, 60, 240, 1440]
    snapshots = {
        symbol: {
            str(interval): {
                "id": index * 10 + interval,
                "interval_minutes": interval,
                "close_price": "100",
                "atr_14": "1",
                "volatility_20_pct": "1",
                "score": "0",
                "bias": "neutral",
            }
            for interval in intervals
        }
        for index, symbol in enumerate(
            ["BTC/USD", "ETH/USD"],
            start=1,
        )
    }
    run_id = uuid4()
    snapshot_id = uuid4()

    class FakeRepository:
        def __init__(self) -> None:
            self.saved_outputs = []

        async def get_latest_quant_snapshots(self, **kwargs):
            return snapshots

        async def create_run(self, **kwargs):
            return run_id

        async def save_output(
            self,
            *,
            run_id,
            result,
            parsed_output,
        ):
            self.saved_outputs.append(
                (result.role, result.model, parsed_output)
            )

        async def complete_run(
            self,
            *,
            run_id,
            final_decisions,
        ):
            return Decimal("0")

        async def fail_run(self, **kwargs):
            raise AssertionError(
                "snapshot-linked disabled-AI cycle must not fail"
            )

    class FakeSnapshotRepository:
        def __init__(self) -> None:
            self.links = []

        async def get_latest_fresh(self, *, max_age_seconds):
            assert max_age_seconds == 1800
            return {
                "id": snapshot_id,
                "schema_version": "market-intel-snapshot-v1",
                "snapshot_fingerprint": "d" * 64,
                "observed_at": "2026-10-07T10:00:00+00:00",
                "available_at": "2026-10-07T10:00:01+00:00",
                "freshness_seconds": 10.0,
                "source_manifest": [],
                "news_context": {
                    "market_regime": "neutral",
                    "summary": "Persisted snapshot.",
                    "events": [],
                },
                "macro_context": {
                    "provider": "fred",
                    "available": False,
                    "series_count": 0,
                    "series": {},
                    "errors": {},
                },
            }

        async def link_intelligence_run(
            self,
            *,
            intelligence_run_id,
            snapshot_id,
        ):
            self.links.append(
                (intelligence_run_id, snapshot_id)
            )
            return {
                "intelligence_run_id": intelligence_run_id,
                "snapshot_id": snapshot_id,
            }

    class NoProviderCalls:
        async def call(self, **kwargs):
            raise AssertionError(
                "disabled AI cycle must not call providers"
            )

    snapshot_repository = FakeSnapshotRepository()
    result = asyncio.run(
        run_intelligence_cycle(
            settings=Settings(
                database_backend="postgres",
                database_url="postgresql://test",
                market_intel_snapshot_enabled=True,
                deepseek_quant_enabled=False,
                claude_macro_enabled=False,
                claude_critic_enabled=False,
                openai_synthesis_enabled=False,
            ),
            repository=FakeRepository(),
            providers=NoProviderCalls(),
            market_intelligence_repository=snapshot_repository,
        )
    )

    assert snapshot_repository.links == [
        (run_id, snapshot_id)
    ]
    assert result["estimated_ai_cost_usd"] == "0"


def test_macro_cache_reuse_skips_macro_provider() -> None:
    class FakeRepository:
        def __init__(self) -> None:
            self.saved = []

        async def get_fresh_role_output(self, *, role, ttl_seconds):
            assert role == "macro"
            assert ttl_seconds == 10800
            return {
                "provider": "deepseek",
                "model": "deepseek-flash",
                "output": {
                    "macro_regime": "risk_on",
                    "drivers": [],
                },
                "raw_text": "{}",
                "source_urls": [],
            }

        async def save_cached_role_output(
            self,
            *,
            run_id,
            role,
            cache,
        ):
            self.saved.append((role, cache["output"]))

    class FakeProviders:
        async def call(self, **kwargs):
            raise AssertionError("Macro must not run while macro cache is fresh")

    repository = FakeRepository()
    macro = asyncio.run(
        _get_macro_context(
            settings=Settings(
                macro_analysis_cache_seconds=10800
            ),
            run_id=uuid4(),
            news=neutral_news_context(),
            quant_analysis={"symbols": {}},
            providers=FakeProviders(),
            repository=repository,
        )
    )

    assert macro["macro_regime"] == "risk_on"
    assert repository.saved == [
        (
            "macro",
            {
                "macro_regime": "risk_on",
                "drivers": [],
            },
        )
    ]


def test_stale_kimi_macro_cache_is_not_reused() -> None:
    class FakeRepository:
        def __init__(self) -> None:
            self.saved_outputs = []
            self.usages = []

        async def get_fresh_role_output(self, *, role, ttl_seconds):
            assert role == "macro"
            assert ttl_seconds == 10800
            return {
                "provider": "kimi",
                "model": "kimi-k3",
                "output": {
                    "macro_regime": "risk_off",
                    "drivers": ["legacy"],
                },
                "raw_text": "{}",
                "source_urls": [],
            }

        async def save_cached_role_output(self, **kwargs):
            raise AssertionError("stale Kimi cache must not be reused")

        async def record_usage(self, *, run_id, result, purpose):
            self.usages.append((result.provider, result.model, purpose))

        async def save_output(self, *, run_id, result, parsed_output):
            self.saved_outputs.append(
                (result.provider, result.model, parsed_output)
            )

    class FakeProviders:
        async def call(self, *, role, **kwargs):
            assert role == "macro"
            return ProviderResult(
                role="macro",
                provider="anthropic",
                model="claude-sonnet-5",
                text=(
                    '{"macro_regime":"risk_on","drivers":["fresh"],'
                    '"btc_sensitivity":"positive",'
                    '"eth_sensitivity":"positive",'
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
    macro = asyncio.run(
        _get_macro_context(
            settings=Settings(
                macro_analysis_cache_seconds=10800
            ),
            run_id=uuid4(),
            news=neutral_news_context(),
            quant_analysis={"symbols": {}},
            providers=FakeProviders(),
            repository=repository,
        )
    )

    assert macro["macro_regime"] == "risk_on"
    assert repository.saved_outputs[0][0:2] == (
        "anthropic",
        "claude-sonnet-5",
    )
    assert repository.usages[0][0:2] == (
        "anthropic",
        "claude-sonnet-5",
    )


def test_macro_is_deepseek_flash_without_thinking_and_critic_stays_claude() -> None:
    macro = get_model_spec("macro")
    critic = get_model_spec("critic")
    advisor = get_model_spec("advisor")

    assert macro.role == "macro"
    assert macro.provider == "deepseek"
    assert macro.model == "deepseek-flash"
    assert macro.deepseek_thinking == "disabled"
    assert macro.reasoning_effort is None

    assert critic.role == "critic"
    assert critic.provider == "anthropic"
    assert critic.model == "claude-sonnet-5"
    assert critic.deepseek_thinking is None

    assert advisor.provider == "anthropic"
    assert advisor.model == "claude-opus-5-5"


def test_event_risk_levels_match_local_feed_scale() -> None:
    assert _event_risk_level(0.0) == "none"
    assert _event_risk_level(0.1999) == "low"
    assert _event_risk_level(0.20) == "medium"
    assert _event_risk_level(0.2999) == "medium"
    assert _event_risk_level(0.30) == "high"
    assert _event_risk_level(0.3999) == "high"
    assert _event_risk_level(0.40) == "critical"


def test_neutral_news_context_has_zero_event_risk() -> None:
    news = neutral_news_context()

    assert news["research_enabled"] is False
    assert news["event_risk"] == 0.0
    assert news["event_risk_level"] == "none"
    assert news["events"] == []


def test_macro_observation_does_not_raise_event_risk() -> None:
    news = normalize_news_output(
        {
            "market_regime": "neutral",
            "summary": "Latest macro observations.",
            "events": [
                {
                    "headline": "BLS CPI all items: 321.5",
                    "category": "macro",
                    "severity": "low",
                    "impact": "neutral",
                    "confidence": 0.95,
                    "source_quality": "primary",
                    "symbols": ["BTC/USD", "ETH/USD"],
                    "surprise": 0,
                    "is_observation": True,
                }
            ],
        },
        symbols=["BTC/USD", "ETH/USD"],
    )

    assert news["events"][0]["is_observation"] is True
    assert news["events"][0]["event_risk"] == 0.0
    assert news["event_risk"] == 0.0


def test_news_taxonomy_scores_critical_macro_above_low_signal() -> None:
    news = normalize_news_output(
        {
            "market_regime": "risk_off",
            "summary": "Two events.",
            "events": [
                {
                    "headline": "Unexpected central-bank decision",
                    "category": "macro",
                    "severity": "critical",
                    "impact": "bearish",
                    "confidence": 1,
                    "source_quality": "primary",
                    "event_time": "2026-09-28T08:00:00Z",
                    "symbols": ["BTC/USD", "ETH/USD"],
                    "surprise": 1,
                },
                {
                    "headline": "Influencer opinion",
                    "category": "low_signal",
                    "severity": "high",
                    "impact": "bullish",
                    "confidence": 1,
                    "source_quality": "low",
                    "event_time": "2026-09-28T08:05:00Z",
                    "symbols": ["BTC/USD"],
                    "surprise": 1,
                },
            ],
        },
        symbols=["BTC/USD", "ETH/USD"],
    )

    assert news["research_enabled"] is True
    assert news["event_risk"] == 1.0
    assert news["event_risk_level"] == "critical"
    assert news["events"][0]["event_risk"] == 1.0
    assert news["events"][1]["event_risk"] < 0.1


def test_disabled_news_loader_never_touches_cache_or_provider() -> None:
    class FakeRepository:
        async def get_fresh_news_cache(self):
            raise AssertionError("news cache must not be read while disabled")

    class FakeProviders:
        async def call(self, **kwargs):
            raise AssertionError("Gemini/provider must not be called while disabled")

    news = asyncio.run(
        _get_news_context(
            settings=Settings(news_research_enabled=False),
            symbols=["BTC/USD", "ETH/USD"],
            now="2026-09-28T08:00:00+00:00",
            run_id=uuid4(),
            providers=FakeProviders(),
            repository=FakeRepository(),
        )
    )

    assert news["research_enabled"] is False
    assert news["event_risk"] == 0.0


def test_local_event_feeds_bypass_ai_provider() -> None:
    class FakeRepository:
        def __init__(self) -> None:
            self.saved_outputs: list[dict] = []
            self.saved_caches: list[dict] = []

        async def get_fresh_news_cache(self):
            return None

        async def save_output(self, *, run_id, result, parsed_output):
            self.saved_outputs.append(parsed_output)

        async def save_news_cache(
            self,
            *,
            result,
            parsed_output,
            ttl_seconds,
        ):
            self.saved_caches.append(parsed_output)
            return uuid4()

    class FakeProviders:
        async def call(self, **kwargs):
            raise AssertionError("AI news provider must not run for local feeds")

    class FakeEventFeeds:
        async def fetch_news_payload(self, *, symbols):
            return {
                "market_regime": "risk_off",
                "summary": "Geopolitical escalation.",
                "generated_at": "2026-09-28T08:00:00+00:00",
                "source_status": {"gdelt": {"ok": True, "events": 1}},
                "source_urls": ["https://example.com/event"],
                "events": [
                    {
                        "headline": "Missile strike expands regional war",
                        "summary": "Shipping risk increased.",
                        "source": "gdelt",
                        "url": "https://example.com/event",
                        "category": "geopolitics",
                        "severity": "high",
                        "impact": "bearish",
                        "confidence": 0.65,
                        "source_quality": "medium",
                        "event_time": "2026-09-28T07:55:00+00:00",
                        "symbols": ["BTC/USD", "ETH/USD"],
                        "surprise": 0.5,
                    }
                ],
            }

    repository = FakeRepository()
    news = asyncio.run(
        _get_news_context(
            settings=Settings(market_event_feeds_enabled=True),
            symbols=["BTC/USD", "ETH/USD"],
            now="2026-09-28T08:00:00+00:00",
            run_id=uuid4(),
            providers=FakeProviders(),
            repository=repository,
            event_feeds=FakeEventFeeds(),
        )
    )

    assert news["research_enabled"] is True
    assert news["market_regime"] == "risk_off"
    assert news["events"][0]["category"] == "geopolitics"
    assert news["events"][0]["source"] == "gdelt"
    assert repository.saved_outputs == [news]
    assert repository.saved_caches == [news]


def test_gemini_cost_uses_current_introductory_rates() -> None:
    cost = estimate_cost_usd(
        spec=get_model_spec("news"),
        input_tokens=1000,
        output_tokens=100,
        search_queries=1,
        at=datetime(2026, 9, 26, tzinfo=timezone.utc),
    )

    assert cost == Decimal("0.01512500")


def test_openai_synthesis_alias_keeps_legacy_storage_role() -> None:
    spec = get_model_spec("synthesis")

    assert spec.provider == "openai"
    assert spec.role == "chief_trader"
    assert get_model_spec("chief_trader").provider == "openai"


def test_quant_model_keeps_reasoning_with_expanded_output_budget() -> None:
    spec = get_model_spec("quant")

    assert spec.provider == "deepseek"
    assert spec.reasoning_effort == "low"
    assert spec.max_output_tokens == 6144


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
            self.options: list[tuple[str | None, int | None]] = []

        async def call(
            self,
            *,
            role: str,
            system: str,
            prompt: str,
            reasoning_effort_override: str | None = None,
            max_output_tokens_override: int | None = None,
        ):
            self.calls += 1
            self.options.append(
                (reasoning_effort_override, max_output_tokens_override)
            )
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
    assert providers.options == [
        (None, None),
        ("none", 2048),
    ]
    assert repository.usages == [
        "shared_intelligence:quant",
        "shared_intelligence:quant:json_retry",
    ]
    assert repository.outputs == [{"ok": True}]


def test_quant_invalid_json_uses_auditable_fail_soft_fallback() -> None:
    class FakeProviders:
        def __init__(self) -> None:
            self.calls = 0

        async def call(
            self,
            *,
            role: str,
            system: str,
            prompt: str,
            reasoning_effort_override: str | None = None,
            max_output_tokens_override: int | None = None,
        ):
            self.calls += 1
            return ProviderResult(
                role=role,
                provider="deepseek",
                model="deepseek-flash",
                text='{"broken":',
                input_tokens=100,
                output_tokens=100,
                cached_tokens=0,
                search_queries=0,
                source_urls=[],
                estimated_cost_usd=Decimal("0.001"),
                finish_reason="length" if self.calls == 1 else "stop",
            )

    class FakeRepository:
        def __init__(self) -> None:
            self.usages: list[str] = []
            self.saved: list[tuple[str, str, dict]] = []

        async def record_usage(self, *, run_id, result, purpose):
            self.usages.append(purpose)

        async def save_output(self, *, run_id, result, parsed_output):
            self.saved.append(
                (result.provider, result.model, parsed_output)
            )

    providers = FakeProviders()
    repository = FakeRepository()

    result, parsed = asyncio.run(
        _call_and_store(
            role="quant",
            prompt="Return JSON.",
            run_id=uuid4(),
            providers=providers,
            repository=repository,
            invalid_output_fallback=lambda reason: neutral_quant_analysis(
                ["BTC/USD", "ETH/USD"],
                reason=reason,
            ),
        )
    )

    assert result is None
    assert providers.calls == 2
    assert repository.usages == [
        "shared_intelligence:quant",
        "shared_intelligence:quant:json_retry",
    ]
    assert len(repository.saved) == 1
    provider, model, persisted = repository.saved[0]
    assert provider == "python"
    assert model == "provider-output-fallback-v1"
    assert persisted["agent_disabled"] is True
    assert persisted["provider_output_invalid"] is True
    assert "invalid JSON after 2 attempts" in (
        persisted["provider_output_reason"]
    )
    assert parsed == persisted


def test_invalid_json_without_explicit_fallback_still_fails_closed() -> None:
    class FakeProviders:
        async def call(
            self,
            *,
            role: str,
            system: str,
            prompt: str,
            reasoning_effort_override: str | None = None,
            max_output_tokens_override: int | None = None,
        ):
            return ProviderResult(
                role=role,
                provider="anthropic",
                model="claude-sonnet-5",
                text='{"broken":',
                input_tokens=10,
                output_tokens=10,
                cached_tokens=0,
                search_queries=0,
                source_urls=[],
                estimated_cost_usd=Decimal("0.001"),
                finish_reason="stop",
            )

    class FakeRepository:
        async def record_usage(self, *, run_id, result, purpose):
            return None

        async def save_output(self, *, run_id, result, parsed_output):
            raise AssertionError("invalid provider output must not be saved")

    with pytest.raises(
        IntelligenceError,
        match="macro returned invalid JSON after 2 attempts",
    ):
        asyncio.run(
            _call_and_store(
                role="macro",
                prompt="Return JSON.",
                run_id=uuid4(),
                providers=FakeProviders(),
                repository=FakeRepository(),
            )
        )


def test_deepseek_empty_content_preserves_usage_for_bounded_retry(
    monkeypatch,
) -> None:
    async def fake_post_json(*, url, headers, json_body, timeout_seconds=90.0):
        return {
            "choices": [
                {
                    "message": {
                        "content": "",
                        "reasoning_content": "Internal reasoning.",
                    },
                    "finish_reason": "length",
                }
            ],
            "usage": {
                "prompt_tokens": 900,
                "completion_tokens": 2400,
                "prompt_tokens_details": {
                    "cached_tokens": 100,
                },
            },
        }

    monkeypatch.setattr(
        "app.ai.providers._post_json",
        fake_post_json,
    )

    client = AIProviderClient(
        Settings(deepseek_api_key="test-key")
    )
    result = asyncio.run(
        client._call_deepseek(
            get_model_spec("quant"),
            "Return JSON only.",
            "Analyze quant context.",
        )
    )

    assert result.text == ""
    assert result.input_tokens == 900
    assert result.output_tokens == 2400
    assert result.cached_tokens == 100
    assert result.finish_reason == "length"


def test_deepseek_quant_first_pass_retains_reasoning_with_json_headroom(
    monkeypatch,
) -> None:
    sent = {}

    async def fake_post_json(*, url, headers, json_body, timeout_seconds=90.0):
        sent.update(json_body)
        return {
            "choices": [{
                "message": {"content": '{"symbols":{}}'},
                "finish_reason": "stop",
            }],
            "usage": {"prompt_tokens": 5450, "completion_tokens": 4800},
        }

    monkeypatch.setattr("app.ai.providers._post_json", fake_post_json)
    client = AIProviderClient(Settings(deepseek_api_key="test-key"))
    spec = get_model_spec("quant")
    result = asyncio.run(client._call_deepseek(
        spec, "Analyze evidence and return JSON.", "Quant context.",
    ))

    assert sent["reasoning_effort"] == "low"
    assert sent["max_tokens"] == 6144
    assert sent["response_format"] == {"type": "json_object"}
    assert result.finish_reason == "stop"
    assert result.output_tokens == 4800


def test_deepseek_retry_override_disables_reasoning_and_caps_output(
    monkeypatch,
) -> None:
    captured: dict = {}

    async def fake_post_json(*, url, headers, json_body, timeout_seconds=90.0):
        captured["body"] = json_body
        return {
            "choices": [
                {
                    "message": {
                        "content": '{"ok":true}',
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": 100,
                "completion_tokens": 20,
            },
        }

    monkeypatch.setattr(
        "app.ai.providers._post_json",
        fake_post_json,
    )

    client = AIProviderClient(
        Settings(deepseek_api_key="test-key")
    )
    result = asyncio.run(
        client._call_deepseek(
            get_model_spec("quant"),
            "Return JSON only.",
            "Analyze quant context.",
            reasoning_effort_override="none",
            max_output_tokens_override=2048,
        )
    )

    assert captured["body"]["reasoning_effort"] == "none"
    assert captured["body"]["max_tokens"] == 2048
    assert captured["body"]["response_format"] == {"type": "json_object"}
    assert result.text == '{"ok":true}'
    assert result.finish_reason == "stop"


def test_call_and_store_retries_empty_provider_output_and_records_usage() -> None:
    class FakeProviders:
        def __init__(self) -> None:
            self.calls = 0

        async def call(
            self,
            *,
            role: str,
            system: str,
            prompt: str,
            reasoning_effort_override: str | None = None,
            max_output_tokens_override: int | None = None,
        ):
            self.calls += 1
            return ProviderResult(
                role=role,
                provider="deepseek",
                model="deepseek-flash",
                text="" if self.calls == 1 else '{"ok":true}',
                input_tokens=100,
                output_tokens=20,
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


def test_anthropic_critic_disables_thinking_and_preserves_empty_usage(
    monkeypatch,
) -> None:
    captured: dict = {}

    async def fake_post_json(*, url, headers, json_body, timeout_seconds=90.0):
        captured["body"] = json_body
        return {
            "content": [
                {
                    "type": "thinking",
                    "thinking": "Internal reasoning only.",
                }
            ],
            "usage": {
                "input_tokens": 120,
                "output_tokens": 1800,
            },
            "stop_reason": "max_tokens",
        }

    monkeypatch.setattr(
        "app.ai.providers._post_json",
        fake_post_json,
    )

    client = AIProviderClient(
        Settings(anthropic_api_key="test-key")
    )

    result = asyncio.run(
        client._call_anthropic(
            get_model_spec("critic"),
            "Return JSON only.",
            "Review risk.",
        )
    )

    assert captured["body"]["thinking"] == {"type": "disabled"}
    assert captured["body"]["output_config"] == {"effort": "low"}
    assert result.text == ""
    assert result.output_tokens == 1800
    assert result.finish_reason == "max_tokens"



def test_compact_quant_context_keeps_market_structure() -> None:
    snapshots = {
        "BTC/USD": {
            "15": {
                "id": 1,
                "interval_minutes": 15,
                "close_price": 100,
                "support_levels": [
                    {
                        "price": 95,
                        "strength": 80,
                        "strength_label": "strong",
                        "touches": 4,
                        "role_reversal": True,
                        "avg_reaction_atr": 1.5,
                        "distance_pct": 5,
                        "avg_volume_ratio": 2.0,
                    },
                    {"price": 94, "strength": 70},
                    {"price": 93, "strength": 60},
                    {"price": 92, "strength": 50},
                ],
                "resistance_levels": [
                    {
                        "price": 105,
                        "strength": 75,
                        "strength_label": "strong",
                    }
                ],
                "nearest_support": 95,
                "nearest_support_strength": 80,
                "nearest_support_distance_pct": 5,
                "nearest_resistance": 105,
                "nearest_resistance_strength": 75,
                "nearest_resistance_distance_pct": 5,
                "market_structure_version": "pivot-cluster-v1",
            }
        }
    }

    compact = compact_quant_context(snapshots)

    assert compact["BTC/USD"]["15"][
        "nearest_support_strength"
    ] == 80
    levels = compact["BTC/USD"]["15"]["support_levels"]
    assert levels[0]["strength_label"] == "strong"
    assert len(levels) == 3
    assert "avg_volume_ratio" not in levels[0]


def test_compact_quant_context_keeps_research_indicators() -> None:
    research_fields = {
        "ema_200": 95,
        "ema_200_distance_pct": 5.25,
        "ema_200_warmup_complete": True,
        "bollinger_middle_20": 100,
        "bollinger_upper_20": 105,
        "bollinger_lower_20": 95,
        "bollinger_bandwidth_pct": 10,
        "bollinger_breakout_up": False,
        "bollinger_breakout_down": False,
        "volume_ratio_20": 1.75,
    }
    snapshots = {
        "BTC/USD": {
            "15": {
                "id": 1,
                "interval_minutes": 15,
                "close_price": 100,
                **research_fields,
            }
        }
    }

    compact = compact_quant_context(snapshots)

    for key, value in research_fields.items():
        assert compact["BTC/USD"]["15"][key] == value


def test_compact_quant_analysis_context_removes_redundant_payload() -> None:
    snapshots = {
        "BTC/USD": {
            "1": {
                "id": 1,
                "calculated_at": "2026-09-28T08:00:00Z",
                "close_price": 100,
                "rsi_14": 48,
                "macd_histogram": 1.5,
                "order_book_imbalance": 0.25,
                "support_20": 90,
                "resistance_20": 110,
                "support_levels": [{"price": 95, "strength": 80}],
                "resistance_levels": [{"price": 105, "strength": 75}],
                "score": 0.1,
                "bias": "neutral",
            },
            "15": {
                "id": 2,
                "close_price": 101,
                "rsi_14": 52,
                "macd_histogram": 2.5,
                "order_book_imbalance": 0.25,
                "support_levels": [
                    {"price": 96, "strength": 90, "touches": 4},
                    {"price": 94, "strength": 80, "touches": 3},
                    {"price": 92, "strength": 70, "touches": 2},
                ],
                "resistance_levels": [
                    {"price": 106, "strength": 88},
                    {"price": 108, "strength": 78},
                    {"price": 110, "strength": 68},
                ],
                "nearest_support": 96,
                "nearest_support_strength": 90,
                "nearest_support_distance_pct": 4.95,
                "nearest_resistance": 106,
                "nearest_resistance_strength": 88,
                "nearest_resistance_distance_pct": 4.95,
                "score": 0.3,
                "bias": "bullish",
            },
            "240": {
                "id": 3,
                "close_price": 102,
                "order_book_imbalance": 0.25,
                "support_levels": [{"price": 85, "strength": 95}],
                "resistance_levels": [{"price": 120, "strength": 92}],
                "nearest_support": 85,
                "nearest_resistance": 120,
                "score": 0.4,
                "bias": "bullish",
            },
        }
    }

    compact = compact_quant_analysis_context(snapshots)
    btc = compact["BTC/USD"]

    assert btc["live_order_book_imbalance"] == 0.25
    regime = btc["deterministic_market_regime"]
    assert regime["regime"] == "trending_up"
    assert regime["primary_regime"] == "trend_up"
    assert regime["decision_effect"] == "metadata_only"
    assert "id" not in btc["timeframes"]["1"]
    assert "calculated_at" not in btc["timeframes"]["1"]
    assert "support_20" not in btc["timeframes"]["1"]
    assert "order_book_imbalance" not in btc["timeframes"]["1"]
    assert "support_levels" not in btc["timeframes"]["1"]
    assert len(btc["timeframes"]["15"]["support_levels"]) == 2
    assert len(btc["timeframes"]["15"]["resistance_levels"]) == 2
    assert btc["timeframes"]["240"]["support_levels"][0]["strength"] == 95



def test_macro_provider_budget_hard_limit_falls_back_without_failing() -> None:
    class FakeRepository:
        def __init__(self) -> None:
            self.saved = []

        async def get_fresh_role_output(self, *, role, ttl_seconds):
            return None

        async def save_output(
            self,
            *,
            run_id,
            result,
            parsed_output,
        ):
            self.saved.append(
                (result.provider, result.model, parsed_output)
            )

    class BudgetBlockedProviders:
        async def call(self, *, role, **kwargs):
            assert role == "macro"
            raise AIProviderBudgetExceededError(
                provider="anthropic",
                reason="hourly provider AI spend hard limit reached",
            )

    repository = FakeRepository()
    macro = asyncio.run(
        _get_macro_context(
            settings=Settings(),
            run_id=uuid4(),
            news=neutral_news_context(),
            quant_analysis={"symbols": {}},
            providers=BudgetBlockedProviders(),
            repository=repository,
        )
    )

    assert macro["macro_regime"] == "neutral"
    assert macro["provider_budget_blocked"] is True
    assert macro["agent_disabled"] is True
    assert repository.saved[0][0] == "python"
    assert repository.saved[0][1] == "budget-guard-v1"


def test_snapshot_mode_news_never_calls_live_sources() -> None:
    class FakeRepository:
        def __init__(self) -> None:
            self.saved = []

        async def get_fresh_news_cache(self):
            raise AssertionError(
                "news cache must not be read in snapshot mode"
            )

        async def save_output(
            self,
            *,
            run_id,
            result,
            parsed_output,
        ):
            self.saved.append(
                (result.provider, result.model, parsed_output)
            )

    class NoProviderCalls:
        async def call(self, **kwargs):
            raise AssertionError(
                "AI news discovery must not run in snapshot mode"
            )

    class NoLiveFeeds:
        async def fetch_news_payload(self, *, symbols):
            raise AssertionError(
                "market-event feeds must not run in snapshot mode"
            )

    snapshot = {
        "id": uuid4(),
        "schema_version": "market-intel-snapshot-v1",
        "snapshot_fingerprint": "a" * 64,
        "observed_at": datetime(
            2026, 10, 7, 8, 0, tzinfo=timezone.utc
        ),
        "available_at": datetime(
            2026, 10, 7, 8, 0, 1, tzinfo=timezone.utc
        ),
        "freshness_seconds": 10.0,
        "source_manifest": [
            {
                "source_url": "https://example.test/event",
            }
        ],
        "news_context": {
            "market_regime": "risk_off",
            "summary": "Persisted event context.",
            "events": [
                {
                    "headline": "Persisted policy event",
                    "category": "macro",
                    "severity": "high",
                    "impact": "bearish",
                    "confidence": 1,
                    "source_quality": "primary",
                    "event_time": "2026-10-07T07:55:00+00:00",
                    "symbols": ["BTC/USD", "ETH/USD"],
                    "surprise": 0.5,
                }
            ],
        },
        "macro_context": {},
    }

    repository = FakeRepository()
    result = asyncio.run(
        _get_news_context(
            settings=Settings(
                database_backend="postgres",
                database_url="postgresql://test",
                market_intel_snapshot_enabled=True,
                market_event_feeds_enabled=True,
                news_research_enabled=True,
            ),
            symbols=["BTC/USD", "ETH/USD"],
            now="2026-10-07T08:00:00+00:00",
            run_id=uuid4(),
            providers=NoProviderCalls(),
            repository=repository,
            event_feeds=NoLiveFeeds(),
            market_intel_snapshot=snapshot,
        )
    )

    assert result["market_regime"] == "risk_off"
    assert (
        result["market_intel_snapshot"]["snapshot_fingerprint"]
        == "a" * 64
    )
    assert (
        result["market_intel_snapshot"]["observed_at"]
        == "2026-10-07T08:00:00+00:00"
    )
    assert (
        result["market_intel_snapshot"]["available_at"]
        == "2026-10-07T08:00:01+00:00"
    )
    json.dumps(repository.saved[0][2])
    assert repository.saved[0][0] == "market_intel_snapshot"


def test_snapshot_mode_missing_news_fails_soft_without_fallback() -> None:
    class FakeRepository:
        def __init__(self) -> None:
            self.saved = []

        async def get_fresh_news_cache(self):
            raise AssertionError(
                "news cache must not be read in snapshot mode"
            )

        async def save_output(
            self,
            *,
            run_id,
            result,
            parsed_output,
        ):
            self.saved.append(
                (result.provider, result.model, parsed_output)
            )

    class NoProviderCalls:
        async def call(self, **kwargs):
            raise AssertionError(
                "snapshot miss must not fall back to AI discovery"
            )

    result = asyncio.run(
        _get_news_context(
            settings=Settings(
                database_backend="postgres",
                database_url="postgresql://test",
                market_intel_snapshot_enabled=True,
                market_event_feeds_enabled=True,
                news_research_enabled=True,
            ),
            symbols=["BTC/USD", "ETH/USD"],
            now="2026-10-07T08:00:00+00:00",
            run_id=uuid4(),
            providers=NoProviderCalls(),
            repository=FakeRepository(),
            market_intel_snapshot=None,
        )
    )

    assert result["event_risk"] == 0.0
    assert result["market_intel_snapshot"]["available"] is False


def test_snapshot_mode_macro_never_calls_fred_directly() -> None:
    class FakeRepository:
        def __init__(self) -> None:
            self.saved = []

        async def get_fresh_role_output(
            self,
            *,
            role,
            ttl_seconds,
        ):
            return None

        async def record_usage(
            self,
            *,
            run_id,
            result,
            purpose,
        ):
            return None

        async def save_output(
            self,
            *,
            run_id,
            result,
            parsed_output,
        ):
            self.saved.append(parsed_output)

    class FakeProviders:
        async def call(self, *, role, **kwargs):
            assert role == "macro"
            return ProviderResult(
                role="macro",
                provider="anthropic",
                model="claude-sonnet-5",
                text=(
                    '{"macro_regime":"neutral","drivers":[],'
                    '"btc_sensitivity":"neutral",'
                    '"eth_sensitivity":"neutral",'
                    '"uncertainties":[]}'
                ),
                input_tokens=10,
                output_tokens=10,
                cached_tokens=0,
                search_queries=0,
                source_urls=[],
                estimated_cost_usd=Decimal("0.001"),
                finish_reason="end_turn",
            )

    class NoFredCalls:
        async def fetch_context(self, **kwargs):
            raise AssertionError(
                "FRED must not be called directly in snapshot mode"
            )

    snapshot = {
        "id": uuid4(),
        "snapshot_fingerprint": "b" * 64,
        "macro_context": {
            "schema_version": "fred-macro-pit-v1",
            "provider": "fred",
            "point_in_time": True,
            "requested_as_of_date": "2026-10-07",
            "available": True,
            "series_count": 1,
            "series": {
                "DGS10": {
                    "date": "2026-10-06",
                    "value": 4.1,
                }
            },
            "errors": {},
        },
    }

    repository = FakeRepository()
    result = asyncio.run(
        _get_macro_context(
            settings=Settings(
                database_backend="postgres",
                database_url="postgresql://test",
                market_intel_snapshot_enabled=True,
                fred_macro_enabled=True,
                fred_api_key="test-key",
            ),
            run_id=uuid4(),
            news=neutral_news_context(),
            quant_analysis={"symbols": {}},
            providers=FakeProviders(),
            repository=repository,
            as_of_date="2026-10-07",
            fred_client=NoFredCalls(),
            market_intel_snapshot=snapshot,
        )
    )

    deterministic = result["deterministic_macro_context"]
    assert deterministic["fred"]["series_count"] == 1
    assert (
        deterministic["market_intel_snapshot_fingerprint"]
        == "b" * 64
    )
