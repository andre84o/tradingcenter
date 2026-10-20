from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.ai.budget import AIBudgetBlockedError
from app.config import Settings
from app.services import agent_advisor_auto_synthesis as module
from app.services.agent_advisor_ai import semantic_fingerprint
from app.services.agent_advisor_auto_synthesis import (
    reset_auto_synthesis_state,
    run_advisor_auto_synthesis_once,
)
from app.services.agent_advisor_repository import AgentAdvisorRepositoryError

NOW = datetime(2026, 10, 20, 12, 0, tzinfo=timezone.utc)


def _settings(**overrides):
    base = {
        "advisor_ai_auto_synthesis_enabled": True,
        "advisor_ai_enabled": True,
        "advisor_ai_auto_synthesis_interval_hours": 24,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


class FakeRepo:
    def __init__(self, *, cached: dict | None = None, latest_at: datetime | None = None, fail: str | None = None):
        self.cached = cached
        self.latest_at = latest_at
        self.fail = fail
        self.collect_calls = 0
        self.saved: list[dict] = []

    async def collect_evidence(self, *, decision_hours, outcome_days):
        if self.fail == "evidence":
            raise AgentAdvisorRepositoryError("db down")
        self.collect_calls += 1
        assert (decision_hours, outcome_days) == (24, 30)
        return {"agents": [], "generated_at": NOW}

    async def get_ai_synthesis(self, *, semantic_fingerprint):
        if self.fail == "cache":
            raise AgentAdvisorRepositoryError("cache down")
        return self.cached

    async def latest_ai_synthesis_at(self):
        return self.latest_at

    async def record_ai_usage(self, *, result, purpose):
        return None

    async def save_ai_synthesis(self, **kwargs):
        self.saved.append(kwargs)
        result = kwargs["result"]
        return {
            "id": "s1", "created_at": NOW, "provider": result.provider, "model": result.model,
            "estimated_cost_usd": result.estimated_cost_usd,
            "synthesis": kwargs["synthesis"], "validation": kwargs["validation"],
            "semantic_fingerprint": kwargs["semantic_fingerprint"],
        }


class FakeProviders:
    def __init__(self, *, raise_budget: bool = False):
        self.calls = 0
        self.raise_budget = raise_budget

    async def call(self, *, role, system, prompt):
        self.calls += 1
        if self.raise_budget:
            raise AIBudgetBlockedError("daily cap")
        from app.ai.providers import ProviderResult

        return ProviderResult(
            role=role, provider="anthropic", model="claude-opus-5-5",
            text=(
                '{"headline":{"sv":"Rubrik","en":"Headline"},'
                '"summary":{"sv":"Sammanfattning","en":"Summary"},'
                '"agents":[],"ranked_recommendations":[]}'
            ),
            input_tokens=10, output_tokens=5, cached_tokens=0, search_queries=0,
            source_urls=[], estimated_cost_usd=Decimal("0.05"), finish_reason="stop",
        )


@pytest.fixture(autouse=True)
def _reset():
    reset_auto_synthesis_state()
    yield
    reset_auto_synthesis_state()


def _stub_report(monkeypatch, status="READY"):
    monkeypatch.setattr(module, "build_agent_advisor_report", lambda evidence: {
        "status": status, "findings": [], "agents": [], "recommendations": [], "version": "v2",
    })


def _run(coro):
    return asyncio.run(coro)


def test_disabled_flag_is_a_noop() -> None:
    repo = FakeRepo()
    result = _run(run_advisor_auto_synthesis_once(
        settings=_settings(advisor_ai_auto_synthesis_enabled=False),
        advisor_repository=repo, providers_factory=FakeProviders, now=NOW,
    ))
    assert result["status"] == "disabled"
    assert repo.collect_calls == 0


def test_requires_advisor_ai_enabled() -> None:
    result = _run(run_advisor_auto_synthesis_once(
        settings=_settings(advisor_ai_enabled=False),
        advisor_repository=FakeRepo(), providers_factory=FakeProviders, now=NOW,
    ))
    assert result["status"] == "blocked_ai_disabled"


def test_unchanged_fingerprint_makes_no_call(monkeypatch) -> None:
    _stub_report(monkeypatch)
    providers = FakeProviders()
    repo = FakeRepo(cached={"id": "old", "created_at": NOW - timedelta(days=3)})
    result = _run(run_advisor_auto_synthesis_once(
        settings=_settings(), advisor_repository=repo,
        providers_factory=lambda: providers, now=NOW,
    ))
    assert result["status"] == "unchanged"
    assert providers.calls == 0
    assert result["semantic_fingerprint"] == semantic_fingerprint(
        {"status": "READY", "findings": [], "agents": [], "recommendations": [], "version": "v2"}
    )


def test_new_fingerprint_makes_exactly_one_call_and_persists(monkeypatch) -> None:
    _stub_report(monkeypatch)
    providers = FakeProviders()
    repo = FakeRepo(cached=None, latest_at=NOW - timedelta(days=2))
    result = _run(run_advisor_auto_synthesis_once(
        settings=_settings(), advisor_repository=repo,
        providers_factory=lambda: providers, now=NOW,
    ))
    assert result["status"] == "synthesized"
    assert result["calls"] == 1
    assert providers.calls == 1
    assert len(repo.saved) == 1
    assert result["estimated_cost_usd"] == Decimal("0.05")


def test_spend_cap_blocks_second_call_within_interval(monkeypatch) -> None:
    _stub_report(monkeypatch)
    providers = FakeProviders()
    repo = FakeRepo(cached=None, latest_at=NOW - timedelta(hours=5))
    result = _run(run_advisor_auto_synthesis_once(
        settings=_settings(), advisor_repository=repo,
        providers_factory=lambda: providers, now=NOW,
    ))
    assert result["status"] == "skipped_spend_cap"
    assert providers.calls == 0
    assert result["next_call_after"] == NOW - timedelta(hours=5) + timedelta(hours=24)


def test_interval_guard_skips_report_rebuild_between_checks(monkeypatch) -> None:
    _stub_report(monkeypatch)
    repo = FakeRepo(cached={"id": "old", "created_at": NOW})
    first = _run(run_advisor_auto_synthesis_once(
        settings=_settings(), advisor_repository=repo, providers_factory=FakeProviders, now=NOW,
    ))
    second = _run(run_advisor_auto_synthesis_once(
        settings=_settings(), advisor_repository=repo, providers_factory=FakeProviders,
        now=NOW + timedelta(minutes=5),
    ))
    third = _run(run_advisor_auto_synthesis_once(
        settings=_settings(), advisor_repository=repo, providers_factory=FakeProviders,
        now=NOW + timedelta(hours=25),
    ))
    assert first["status"] == "unchanged"
    assert second["status"] == "skipped_interval"
    assert third["status"] == "unchanged"
    assert repo.collect_calls == 2


def test_incomplete_report_is_not_synthesized(monkeypatch) -> None:
    _stub_report(monkeypatch, status="INCOMPLETE")
    providers = FakeProviders()
    result = _run(run_advisor_auto_synthesis_once(
        settings=_settings(), advisor_repository=FakeRepo(),
        providers_factory=lambda: providers, now=NOW,
    ))
    assert result["status"] == "skipped_incomplete_report"
    assert providers.calls == 0


def test_budget_block_and_repository_errors_are_reported_not_raised(monkeypatch) -> None:
    _stub_report(monkeypatch)
    blocked = _run(run_advisor_auto_synthesis_once(
        settings=_settings(), advisor_repository=FakeRepo(latest_at=NOW - timedelta(days=2)),
        providers_factory=lambda: FakeProviders(raise_budget=True), now=NOW,
    ))
    assert blocked["status"] == "blocked_budget"
    assert blocked["errors"] == 1

    reset_auto_synthesis_state()
    failed = _run(run_advisor_auto_synthesis_once(
        settings=_settings(), advisor_repository=FakeRepo(fail="evidence"),
        providers_factory=FakeProviders, now=NOW,
    ))
    assert failed["status"] == "failed"
    assert "report_unavailable" in failed["error"]


def test_settings_validation() -> None:
    with pytest.raises(ValueError, match="ADVISOR_AI_ENABLED"):
        Settings(_env_file=None, advisor_ai_auto_synthesis_enabled=True, learning_enabled=True,
                 database_backend="postgres", database_url="postgresql://x")
    with pytest.raises(ValueError, match="LEARNING_ENABLED"):
        Settings(_env_file=None, advisor_ai_auto_synthesis_enabled=True, advisor_ai_enabled=True)
    with pytest.raises(ValueError, match="INTERVAL_HOURS"):
        Settings(_env_file=None, advisor_ai_auto_synthesis_interval_hours=0)
    ok = Settings(_env_file=None, advisor_ai_auto_synthesis_enabled=True, advisor_ai_enabled=True,
                  learning_enabled=True, database_backend="postgres", database_url="postgresql://x")
    assert ok.advisor_ai_auto_synthesis_interval_hours == 24


def test_token_limit_failure_counts_the_billed_call(monkeypatch) -> None:
    _stub_report(monkeypatch)

    class TruncatingProviders(FakeProviders):
        async def call(self, *, role, system, prompt):
            self.calls += 1
            from app.ai.providers import ProviderResult

            return ProviderResult(
                role=role, provider="anthropic", model="claude-opus-5-5", text="{",
                input_tokens=10, output_tokens=12000, cached_tokens=0, search_queries=0,
                source_urls=[], estimated_cost_usd=Decimal("0.24"), finish_reason="max_tokens",
            )

    providers = TruncatingProviders()
    result = _run(run_advisor_auto_synthesis_once(
        settings=_settings(), advisor_repository=FakeRepo(latest_at=NOW - timedelta(days=2)),
        providers_factory=lambda: providers, now=NOW,
    ))
    assert result["status"] == "failed"
    assert "token limit" in result["error"]
    assert result["calls"] == 1
    assert providers.calls == 1


def test_advisor_role_cap_and_prompt_brevity() -> None:
    from app.ai.catalog import get_model_spec
    from app.services.agent_advisor_ai import build_synthesis_prompt

    spec = get_model_spec("advisor")
    assert spec.max_output_tokens == 12000
    assert spec.reasoning_effort == "low"
    prompt = build_synthesis_prompt({"status": "READY", "findings": [], "agents": [], "recommendations": []})
    assert "at most two sentences" in prompt
    assert "at most three caveats per agent" in prompt
