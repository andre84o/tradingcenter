"""Strategy Lab AI panel (owner's decision 2026-10-28): Claude Opus designs,
DeepSeek reviews, Claude revises, Kimi reviews, Claude decides. Mocked
providers, no API cost."""

import asyncio
import json
from decimal import Decimal

import pytest

from app.ai.catalog import KIMI_MODEL_RATES, estimate_cost_usd, get_model_spec
from app.ai.providers import AIProviderClient, ProviderResult, kimi_request_body
from app.config import Settings
from app.services.strategy_lab_discovery import run_discovery
from app.services.strategy_lab_panel import PANEL_ROLES, PANEL_VERSION
from tests.strategy_lab_fakes import FakeLabRepository, raw_proposal
from tests.test_strategy_lab_discovery import Reader, universe_loader

PROVIDER = {
    "strategy_panel_lead": ("anthropic", "claude-opus-5-5"),
    "strategy_panel_deepseek": ("deepseek", "deepseek-flash"),
    "strategy_panel_kimi": ("kimi", "kimi-k3.1-pro"),
}
STEPS = ["lead_draft", "deepseek_review", "lead_revision", "kimi_review", "lead_final"]


def settings(**changes):
    values = dict(strategy_lab_discovery_enabled=True, strategy_lab_panel_enabled=True,
                  strategy_lab_research_brief="",
                  strategy_lab_daily_cost_limit_usd=Decimal("10"))
    values.update(changes)
    return Settings(_env_file=None, **values)


class Providers:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    async def call(self, **kwargs):
        self.calls.append(kwargs)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        provider, model = PROVIDER.get(kwargs["role"], ("deepseek", "deepseek-flash"))
        return ProviderResult(
            role=kwargs["role"], provider=provider, model=model, text=answer,
            input_tokens=10000, output_tokens=2000, cached_tokens=0, search_queries=0,
            source_urls=[], estimated_cost_usd=Decimal("0.10"), finish_reason="stop",
        )


def proposals(*items):
    return json.dumps({"lessons": [], "proposals": list(items)}, ensure_ascii=False)


def review(verdict, suggestion):
    return json.dumps({"overall": "ok", "reviews": [{"name": "x", "verdict": verdict, "issues": ["R1"],
                                                     "suggestions": [suggestion]}],
                       "improved_proposals": []}, ensure_ascii=False)


def discover(repo, providers, *, cfg=None, recorded=None):
    async def record(result, purpose):
        if recorded is not None:
            recorded.append(purpose)

    return asyncio.run(run_discovery(
        settings=cfg or settings(), repository=repo, reader=Reader(), providers=providers,
        queue_payload=None, universe_loader=universe_loader, record_usage=record, force=True,
    ))


def full_panel():
    return [
        proposals(raw_proposal(name="Utkast A")),
        review("change", "byt RSI-bandet till 50-65"),
        proposals(raw_proposal(name="Revision B")),
        review("change", "lägg till ett ADX-filter"),
        proposals(raw_proposal(name="Slutligt C")),
    ]


def test_panel_roles_are_claude_deepseek_and_kimi_behind_both_flags():
    assert [(get_model_spec(r).provider, get_model_spec(r).model) for r in PANEL_ROLES] == [
        PROVIDER[r] for r in PANEL_ROLES
    ]
    assert get_model_spec("strategy_panel_lead").thinking == "adaptive"
    assert settings().ai_role_enabled("strategy_panel_kimi") is True
    assert settings(strategy_lab_panel_enabled=False).ai_role_enabled("strategy_panel_lead") is False
    assert settings(strategy_lab_discovery_enabled=False).ai_role_enabled("strategy_panel_deepseek") is False
    assert Settings(_env_file=None).strategy_lab_panel_enabled is False


def test_kimi_is_priced_from_its_list_prices_and_an_unknown_model_refuses():
    spec = get_model_spec("strategy_panel_kimi")
    rate_in, rate_out, _ = KIMI_MODEL_RATES[spec.model]
    cost = estimate_cost_usd(spec=spec, input_tokens=1_000_000, output_tokens=1_000_000)
    assert cost == rate_in + rate_out
    from dataclasses import replace

    with pytest.raises(ValueError):
        estimate_cost_usd(spec=replace(spec, model="kimi-unknown"), input_tokens=1, output_tokens=1)


def test_kimi_call_uses_the_openai_compatible_endpoint_in_json_mode(monkeypatch):
    import app.ai.providers as providers

    sent = {}

    async def fake_post(*, url, headers, json_body, timeout_seconds=90.0):
        sent.update(url=url, headers=headers, body=json_body)
        return {"choices": [{"message": {"content": '{"overall": "ok"}'}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1200, "completion_tokens": 300}}

    monkeypatch.setattr(providers, "_post_json", fake_post)

    class Guard:
        async def assert_available(self, **kwargs):
            return None

    cfg = settings(kimi_api_key="sk-test", kimi_api_base_url="https://kimi.example/v1/")
    result = asyncio.run(AIProviderClient(cfg, budget_guard=Guard()).call(
        role="strategy_panel_kimi", system="sys", prompt="p"))
    assert sent["url"] == "https://kimi.example/v1/chat/completions"
    assert sent["headers"]["Authorization"] == "Bearer sk-test"
    assert sent["body"] == kimi_request_body(get_model_spec("strategy_panel_kimi"), "sys", "p")
    assert sent["body"]["response_format"] == {"type": "json_object"}
    assert (result.provider, result.text, result.input_tokens, result.output_tokens) == (
        "kimi", '{"overall": "ok"}', 1200, 300)


def test_a_panel_run_is_five_steps_and_only_the_final_answer_is_stored():
    repo, providers, recorded = FakeLabRepository(), Providers(full_panel()), []
    outcome = discover(repo, providers, recorded=recorded)
    assert outcome["status"] == "completed" and len(outcome["created"]) == 1
    assert [c["role"] for c in providers.calls] == [
        "strategy_panel_lead", "strategy_panel_deepseek", "strategy_panel_lead",
        "strategy_panel_kimi", "strategy_panel_lead",
    ]
    # Each reviewer sees the evidence and the answer it reviews; each
    # revision sees its own earlier answer and that review.
    deepseek, revision, kimi, final = (providers.calls[i]["prompt"] for i in (1, 2, 3, 4))
    assert "[EVIDENS]" in deepseek and "Utkast A" in deepseek
    assert "Utkast A" in revision and "50-65" in revision and "DEEPSEEK" in revision
    assert "Revision B" in kimi and "Utkast A" not in kimi
    assert "ADX-filter" in final and "KIMI" in final and "sista steget" in final
    (row,) = repo.rows.values()
    assert row["name"] == "Slutligt C"
    assert (row["provider"], row["model"]) == ("anthropic", "claude-opus-5-5")
    run = repo.runs[0]
    assert run["ai_calls"] == 5 and run["estimated_cost_usd"] == Decimal("0.50")
    assert run["panel"]["version"] == PANEL_VERSION and run["panel"]["failed_step"] is None
    assert [s["step"] for s in run["panel"]["steps"]] == STEPS
    assert [s["provider"] for s in run["panel"]["steps"]] == [
        "anthropic", "deepseek", "anthropic", "kimi", "anthropic"]
    assert recorded == [f"strategy_lab:panel:{step}" for step in STEPS]
    # Every call reserved its maximum cost first and released it after.
    assert repo.reservations == 5 and run["reserved_cost_usd"] == 0


def test_a_step_without_a_readable_answer_fails_the_run_and_stores_nothing():
    answers = full_panel()
    answers[3:] = ["{not json", "{still not json"]
    repo, providers = FakeLabRepository(), Providers(answers)
    outcome = discover(repo, providers)
    assert outcome["status"] == "failed" and outcome["failed_step"] == "kimi_review"
    assert not repo.rows
    run = repo.runs[0]
    assert run["error"] == "panel step kimi_review gave no readable answer"
    assert [s["step"] for s in run["panel"]["steps"]] == STEPS[:4]
    failed = run["panel"]["steps"][-1]
    assert failed["calls"] == 2  # one retry, like a single discovery call
    # Why each attempt was unreadable is kept (finish reason, size, the
    # first 200 characters), never the whole answer.
    assert [a["head"] for a in failed["unreadable_attempts"]] == ["{not json", "{still not json"]
    assert {a["finish_reason"] for a in failed["unreadable_attempts"]} == {"stop"}


def test_a_reviewer_cannot_slip_an_unchecked_proposal_through():
    answers = full_panel()
    # The final answer carries an invented figure: refused like any answer.
    answers[4] = proposals(raw_proposal(name="Slutligt C", why="R1 visar 37,5 % vinst."))
    repo = FakeLabRepository()
    outcome = discover(repo, Providers(answers))
    assert outcome["status"] == "completed" and outcome["created"] == []
    assert not [r for r in repo.rows.values() if r["status"] == "proposed"]


def test_the_panel_is_skipped_when_the_whole_panel_does_not_fit_the_budget():
    from app.services.strategy_lab_discovery import SYSTEM_PROMPT, call_max_cost_usd
    from app.services.strategy_lab_panel import worst_case_calls

    # Enough for the first call, not for all five: no call is made (a run
    # stopped half-way has been paid for and gives nothing).
    repo, providers = FakeLabRepository(), Providers(full_panel())
    outcome = discover(repo, providers, cfg=settings(strategy_lab_daily_cost_limit_usd=Decimal("1.00")))
    assert outcome["status"] == "skipped" and "the panel may cost up to" in outcome["reason"]
    assert not providers.calls and getattr(repo, "reservations", 0) == 0
    assert "panel" not in repo.runs[0]
    # The check is the five steps at their largest, each above its real prompt.
    calls = worst_case_calls("p" * 1000, SYSTEM_PROMPT)
    assert [r for r, _, _ in calls] == [
        "strategy_panel_lead", "strategy_panel_deepseek", "strategy_panel_lead",
        "strategy_panel_kimi", "strategy_panel_lead",
    ]
    assert all(call_max_cost_usd(p, role=r, system=s) > 0 for r, s, p in calls)


def test_a_panel_stopped_by_the_budget_mid_run_is_reported_as_budget_not_unreadable():
    repo, providers = FakeLabRepository(), Providers(full_panel())

    async def record(result, purpose):
        # Another spender uses the rest of today's budget after the draft.
        repo.cost_today = Decimal("10")

    outcome = asyncio.run(run_discovery(
        settings=settings(), repository=repo, reader=Reader(), providers=providers,
        queue_payload=None, universe_loader=universe_loader, record_usage=record, force=True,
    ))
    assert outcome["status"] == "failed" and outcome["reason"] == "ai_budget"
    assert outcome["failed_step"] == "deepseek_review" and len(providers.calls) == 1
    run = repo.runs[0]
    assert run["error"].startswith("panel step deepseek_review stopped by the daily budget: ")
    assert run["panel"]["steps"][-1]["calls"] == 0 and not repo.rows


def test_without_the_panel_flag_discovery_is_one_deepseek_call():
    repo, single = FakeLabRepository(), Providers([proposals(raw_proposal())])
    outcome = discover(repo, single, cfg=settings(strategy_lab_panel_enabled=False))
    assert outcome["status"] == "completed"
    assert [c["role"] for c in single.calls] == ["strategy_discovery"] and "panel" not in repo.runs[0]
