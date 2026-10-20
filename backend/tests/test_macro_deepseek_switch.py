"""Macro on DeepSeek Flash with thinking explicitly off; Critic/Advisor untouched."""

from __future__ import annotations

import asyncio
from decimal import Decimal

from app.ai import providers as providers_module
from app.ai.catalog import ModelSpec, get_model_spec
from app.ai.providers import AIProviderClient, deepseek_request_body
from app.config import Settings
from app.services.intelligence import (
    MACRO_PROMPT_VERSION,
    build_macro_prompt,
    validate_macro_output,
)


def test_macro_body_sends_thinking_disabled_and_no_reasoning_effort() -> None:
    body = deepseek_request_body(get_model_spec("macro"), "sys", "prompt")

    assert body["model"] == "deepseek-flash"
    assert body["thinking"] == {"type": "disabled"}
    assert "reasoning_effort" not in body
    assert body["response_format"] == {"type": "json_object"}
    assert body["max_tokens"] == 1800
    assert body["stream"] is False


def test_macro_body_ignores_reasoning_override_when_thinking_disabled() -> None:
    body = deepseek_request_body(
        get_model_spec("macro"), "sys", "prompt", reasoning_effort_override="high"
    )
    assert body["thinking"] == {"type": "disabled"}
    assert "reasoning_effort" not in body


def test_quant_body_is_unchanged_reasoning_effort_without_thinking_key() -> None:
    quant = get_model_spec("quant")
    assert quant.deepseek_thinking is None
    body = deepseek_request_body(quant, "sys", "prompt")
    assert body["reasoning_effort"] == "low"
    assert "thinking" not in body
    retry = deepseek_request_body(quant, "sys", "prompt", reasoning_effort_override="none", max_output_tokens=2048)
    assert retry["reasoning_effort"] == "none"
    assert retry["max_tokens"] == 2048


def test_live_deepseek_call_posts_the_thinking_disabled_body(monkeypatch) -> None:
    captured: dict = {}

    async def fake_post(*, url, headers, json_body, **kwargs):
        captured["url"] = url
        captured["body"] = json_body
        return {
            "choices": [{"message": {"content": '{"macro_regime":"risk_on"}'}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        }

    class _Budget:
        async def assert_available(self, **kwargs):
            return None

    monkeypatch.setattr(providers_module, "_post_json", fake_post)
    settings = Settings(_env_file=None, deepseek_api_key="k", claude_macro_enabled=True)
    client = AIProviderClient(settings, budget_guard=_Budget())
    result = asyncio.run(client.call(role="macro", system="s", prompt="p"))

    assert captured["url"] == "https://api.deepseek.com/chat/completions"
    assert captured["body"]["thinking"] == {"type": "disabled"}
    assert "reasoning_effort" not in captured["body"]
    assert result.provider == "deepseek" and result.model == "deepseek-flash"
    assert result.estimated_cost_usd > Decimal("0")


def test_critic_and_advisor_specs_are_untouched() -> None:
    critic = get_model_spec("critic")
    advisor = get_model_spec("advisor")
    assert (critic.provider, critic.model, critic.max_output_tokens, critic.reasoning_effort) == (
        "anthropic", "claude-sonnet-5", 2400, "low"
    )
    assert (advisor.provider, advisor.model, advisor.max_output_tokens, advisor.thinking) == (
        "anthropic", "claude-opus-5-5", 12000, "adaptive"
    )


def test_macro_prompt_demands_json_only_and_exact_labels() -> None:
    prompt = build_macro_prompt(news={"market_regime": "neutral"}, fred_context={}, quant_analysis={"symbols": {}})
    assert "Return only valid JSON" in prompt
    assert "Do not include markdown fences or explanatory prose" in prompt
    assert '"risk_on", "neutral", "risk_off"' in prompt
    assert MACRO_PROMPT_VERSION == "macro-prompt-v3"


def test_macro_output_validation_coerces_unknown_label_to_neutral() -> None:
    valid = validate_macro_output(
        {"macro_regime": "Risk_On", "drivers": ["x"], "btc_sensitivity": "high",
         "eth_sensitivity": "high", "uncertainties": []}
    )
    assert valid["macro_regime"] == "risk_on"
    assert valid["macro_output_validation"]["status"] == "valid"

    coerced = validate_macro_output({"macro_regime": "bullish", "drivers": "one driver"})
    assert coerced["macro_regime"] == "neutral"
    assert coerced["drivers"] == ["one driver"]
    assert coerced["btc_sensitivity"] == "unknown"
    v = coerced["macro_output_validation"]
    assert v["status"] == "coerced"
    assert v["raw_macro_regime"] == "bullish"
    assert any(issue.startswith("macro_regime_invalid") for issue in v["issues"])
    assert "drivers_not_list" in v["issues"]
    assert "uncertainties_missing" in v["issues"]


def test_deepseek_thinking_field_defaults_off_for_other_specs() -> None:
    spec = ModelSpec("x", "deepseek", "deepseek-flash", 100, "low")
    assert spec.deepseek_thinking is None
    assert "reasoning_effort" in deepseek_request_body(spec, "s", "p")
