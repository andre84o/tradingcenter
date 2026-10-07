import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest

from app.ai.providers import ProviderResult
from app.config import Settings
from app.services.component_reachability_audit import (
    build_component_reachability_audit,
)
from app.services.intelligence import (
    _get_macro_context,
    _macro_analysis_input_fingerprint,
)
from app.services.market_intel_chain_verification import (
    FAIL,
    INTELLIGENCE_UNIT,
    MARKET_INTEL_UNIT,
    PASS,
    WARN,
    evaluate_service_environment,
    evaluate_snapshot_and_run,
    parse_env_file,
    parse_environ_bytes,
    summarize_checks,
)
from app.services.market_intelligence_snapshot import (
    build_market_intelligence_snapshot,
    snapshot_content_fingerprint,
)
from app.workers import market_intelligence as worker


NEWS = {
    "market_regime": "neutral",
    "summary": "1 deduplicated market events from 4 available sources.",
    "generated_at": "2026-10-07T10:00:00+00:00",
    "source_status": {"fed": {"ok": True, "latency_ms": 120}},
    "events": [
        {
            "headline": "FOMC statement",
            "impact": "neutral",
            "event_time": "2026-10-07T09:00:00+00:00",
            "event_risk": 0.2375,
        }
    ],
}
MACRO = {
    "schema_version": "fred-macro-pit-v1",
    "provider": "fred",
    "point_in_time": True,
    "requested_as_of_date": "2026-10-07",
    "available": True,
    "series_count": 1,
    "series": {"DGS10": {"date": "2026-10-06", "value": "4.1"}},
}


def _snapshot(
    *,
    observed_at: datetime,
    news: dict | None = None,
    macro: dict | None = None,
) -> dict:
    built = build_market_intelligence_snapshot(
        symbols=["BTC/USD", "ETH/USD"],
        news_context=dict(news or NEWS),
        macro_context=dict(macro or MACRO),
        observed_at=observed_at,
        available_at=observed_at,
    )
    return {**built, "id": uuid4()}


def test_content_fingerprint_ignores_per_cycle_timestamps() -> None:
    first = _snapshot(observed_at=datetime(2026, 10, 7, 10, tzinfo=timezone.utc))
    later_news = {
        **NEWS,
        "generated_at": "2026-10-07T10:15:00+00:00",
        "source_status": {"fed": {"ok": True, "latency_ms": 300}},
    }
    second = _snapshot(
        observed_at=datetime(2026, 10, 7, 10, 15, tzinfo=timezone.utc),
        news=later_news,
    )

    assert first["snapshot_fingerprint"] != second["snapshot_fingerprint"]
    assert snapshot_content_fingerprint(first) == snapshot_content_fingerprint(
        second
    )


def test_content_fingerprint_changes_with_evidence_or_fred_vintage() -> None:
    base = _snapshot(observed_at=datetime(2026, 10, 7, 10, tzinfo=timezone.utc))
    new_event = _snapshot(
        observed_at=datetime(2026, 10, 7, 10, tzinfo=timezone.utc),
        news={
            **NEWS,
            "events": [*NEWS["events"], {"headline": "CPI", "impact": "bearish"}],
        },
    )
    next_day = _snapshot(
        observed_at=datetime(2026, 10, 7, 10, tzinfo=timezone.utc),
        macro={**MACRO, "requested_as_of_date": "2026-10-08"},
    )

    fingerprint = snapshot_content_fingerprint(base)
    assert fingerprint != snapshot_content_fingerprint(new_event)
    assert fingerprint != snapshot_content_fingerprint(next_day)
    assert snapshot_content_fingerprint(None) is None


class _CacheRepository:
    def __init__(self, cached: dict | None) -> None:
        self.cached = cached
        self.reused: list[dict] = []
        self.saved: list[dict] = []

    async def get_fresh_role_output(self, *, role, ttl_seconds):
        assert role == "macro"
        return self.cached

    async def save_cached_role_output(self, *, run_id, role, cache):
        self.reused.append(cache["output"])

    async def record_usage(self, *, run_id, result, purpose):
        return None

    async def save_output(self, *, run_id, result, parsed_output):
        self.saved.append(parsed_output)


class _MacroProvider:
    def __init__(self) -> None:
        self.calls = 0

    async def call(self, *, role, **kwargs):
        assert role == "macro"
        self.calls += 1
        return ProviderResult(
            role="macro",
            provider="anthropic",
            model="claude-sonnet-5",
            text=(
                '{"macro_regime":"risk_on","drivers":[],'
                '"btc_sensitivity":"neutral","eth_sensitivity":"neutral",'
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


def _snapshot_settings() -> Settings:
    return Settings(
        market_intel_snapshot_enabled=True,
        database_backend="postgres",
        database_url="postgresql://localhost/test",
        macro_analysis_cache_seconds=10800,
    )


def _run_macro(
    snapshot: dict,
    repository,
    provider,
    *,
    news: dict | None = None,
    quant_analysis: dict | None = None,
) -> dict:
    return asyncio.run(
        _get_macro_context(
            settings=_snapshot_settings(),
            run_id=uuid4(),
            news=news or {"events": []},
            quant_analysis=quant_analysis or {"symbols": {}},
            providers=provider,
            repository=repository,
            market_intel_snapshot=snapshot,
        )
    )


def test_macro_persists_content_fingerprint_for_snapshot_grounding() -> None:
    snapshot = _snapshot(
        observed_at=datetime(2026, 10, 7, 10, tzinfo=timezone.utc)
    )
    repository = _CacheRepository(cached=None)
    provider = _MacroProvider()

    macro = _run_macro(snapshot, repository, provider)

    context = macro["deterministic_macro_context"]
    assert provider.calls == 1
    assert context["market_intel_snapshot_id"] == str(snapshot["id"])
    assert (
        context["market_intel_snapshot_fingerprint"]
        == snapshot["snapshot_fingerprint"]
    )
    assert context[
        "market_intel_snapshot_content_fingerprint"
    ] == snapshot_content_fingerprint(snapshot)
    assert context["macro_analysis_input_fingerprint"] == (
        _macro_analysis_input_fingerprint(
            news={"events": []},
            quant_analysis={"symbols": {}},
            market_intel_snapshot=snapshot,
        )
    )


def test_macro_cache_reused_for_content_identical_newer_snapshot() -> None:
    earlier = _snapshot(
        observed_at=datetime(2026, 10, 7, 10, tzinfo=timezone.utc)
    )
    later = _snapshot(
        observed_at=datetime(2026, 10, 7, 10, 15, tzinfo=timezone.utc),
        news={**NEWS, "generated_at": "2026-10-07T10:15:00+00:00"},
    )
    cached_output = {
        "macro_regime": "risk_on",
        "drivers": [],
        "deterministic_macro_context": {
            "market_intel_snapshot_id": str(earlier["id"]),
            "market_intel_snapshot_fingerprint": earlier[
                "snapshot_fingerprint"
            ],
            "market_intel_snapshot_content_fingerprint": (
                snapshot_content_fingerprint(earlier)
            ),
            "macro_analysis_input_fingerprint": (
                _macro_analysis_input_fingerprint(
                    news={"events": []},
                    quant_analysis={"symbols": {}},
                    market_intel_snapshot=earlier,
                )
            ),
        },
    }
    repository = _CacheRepository(
        cached={
            "provider": "anthropic",
            "model": "claude-sonnet-5",
            "output": cached_output,
        }
    )
    provider = _MacroProvider()

    macro = _run_macro(later, repository, provider)

    assert provider.calls == 0
    assert repository.reused == [cached_output]
    assert macro["macro_regime"] == "risk_on"


def test_macro_cache_not_reused_when_evidence_changed() -> None:
    earlier = _snapshot(
        observed_at=datetime(2026, 10, 7, 10, tzinfo=timezone.utc)
    )
    changed = _snapshot(
        observed_at=datetime(2026, 10, 7, 10, 15, tzinfo=timezone.utc),
        news={
            **NEWS,
            "events": [{"headline": "CPI hot", "impact": "bearish"}],
        },
    )
    repository = _CacheRepository(
        cached={
            "provider": "anthropic",
            "model": "claude-sonnet-5",
            "output": {
                "macro_regime": "risk_on",
                "deterministic_macro_context": {
                    "market_intel_snapshot_fingerprint": earlier[
                        "snapshot_fingerprint"
                    ],
                    "market_intel_snapshot_content_fingerprint": (
                        snapshot_content_fingerprint(earlier)
                    ),
                    "macro_analysis_input_fingerprint": (
                        _macro_analysis_input_fingerprint(
                            news={"events": []},
                            quant_analysis={"symbols": {}},
                            market_intel_snapshot=earlier,
                        )
                    ),
                },
            },
        }
    )
    provider = _MacroProvider()

    _run_macro(changed, repository, provider)

    assert provider.calls == 1
    assert repository.reused == []


def test_macro_cache_not_reused_when_quant_analysis_changes() -> None:
    snapshot = _snapshot(
        observed_at=datetime(2026, 10, 7, 10, tzinfo=timezone.utc)
    )
    cached_quant = {
        "symbols": {
            "BTC/USD": {"bias": "neutral", "strength": 0.2},
        }
    }
    changed_quant = {
        "symbols": {
            "BTC/USD": {"bias": "bearish", "strength": 0.9},
        }
    }
    cached_output = {
        "macro_regime": "neutral",
        "drivers": [],
        "deterministic_macro_context": {
            "market_intel_snapshot_id": str(snapshot["id"]),
            "market_intel_snapshot_fingerprint": snapshot[
                "snapshot_fingerprint"
            ],
            "market_intel_snapshot_content_fingerprint": (
                snapshot_content_fingerprint(snapshot)
            ),
            "macro_analysis_input_fingerprint": (
                _macro_analysis_input_fingerprint(
                    news={"events": []},
                    quant_analysis=cached_quant,
                    market_intel_snapshot=snapshot,
                )
            ),
        },
    }
    repository = _CacheRepository(
        cached={
            "provider": "anthropic",
            "model": "claude-sonnet-5",
            "output": cached_output,
        }
    )
    provider = _MacroProvider()

    _run_macro(
        snapshot,
        repository,
        provider,
        quant_analysis=changed_quant,
    )

    assert provider.calls == 1
    assert repository.reused == []


def test_disabled_macro_fallback_is_never_reused_as_cache() -> None:
    snapshot = _snapshot(
        observed_at=datetime(2026, 10, 7, 10, tzinfo=timezone.utc)
    )
    repository = _CacheRepository(
        cached={
            "provider": "anthropic",
            "model": "claude-sonnet-5",
            "output": {
                "macro_regime": "neutral",
                "agent_disabled": True,
                "disabled_reason": "budget",
                "deterministic_macro_context": {
                    "market_intel_snapshot_fingerprint": snapshot[
                        "snapshot_fingerprint"
                    ],
                },
            },
        }
    )
    provider = _MacroProvider()

    _run_macro(snapshot, repository, provider)

    assert provider.calls == 1


def _run_with_outputs(outputs: list[dict]) -> dict:
    return {
        "id": str(uuid4()),
        "quant_context": {"BTC/USD": {"1": {"score": 0.1, "bias": "neutral"}}},
        "final_decisions": {"decision_engine": "python_agent_strategy_v2"},
        "outputs": outputs,
    }


def test_snapshot_missing_news_is_not_reported_as_available_neutral() -> None:
    run = _run_with_outputs(
        [
            {
                "role": "news",
                "output": {
                    "events": [],
                    "market_intel_snapshot": {
                        "available": False,
                        "required": True,
                    },
                },
            },
            {"role": "macro", "output": {"macro_regime": "neutral"}},
        ]
    )

    audit = build_component_reachability_audit(
        settings=Settings(market_event_feeds_enabled=True),
        intelligence_run=run,
    )

    news = audit["components"]["news"]
    assert news["availability"] == "temporarily_unavailable"
    assert news["reason"] == "market_intel_snapshot_missing"
    assert news["contribution_available"] is False


def test_snapshot_missing_macro_reports_disabled_reason() -> None:
    run = _run_with_outputs(
        [
            {
                "role": "macro",
                "output": {
                    "macro_regime": "neutral",
                    "agent_disabled": True,
                    "disabled_reason": (
                        "Required market intelligence snapshot is unavailable"
                    ),
                },
            },
        ]
    )

    audit = build_component_reachability_audit(
        settings=Settings(),
        intelligence_run=run,
    )

    macro = audit["components"]["macro"]
    assert macro["availability"] == "temporarily_unavailable"
    assert "snapshot is unavailable" in macro["reason"]


def test_worker_refuses_to_idle_when_effective_flag_disabled(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        worker,
        "get_settings",
        lambda: Settings(market_intel_snapshot_enabled=False),
    )

    with pytest.raises(SystemExit) as exc:
        asyncio.run(worker.run_forever())

    assert exc.value.code == worker.EXIT_CONFIG_DISABLED


def test_market_intel_unit_prevents_restart_on_config_exit() -> None:
    unit = (
        Path(__file__).resolve().parents[2]
        / "deploy/systemd/tradingcenter-market-intel.service"
    ).read_text()

    assert "RestartPreventExitStatus=78" in unit
    assert "EnvironmentFile=/etc/tradingcenter/.env" in unit


def test_effective_config_provenance_names_each_source(tmp_path) -> None:
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        "MARKET_EVENT_FEEDS_ENABLED=true\nFRED_API_KEY=secret\n"
    )
    settings = Settings(
        market_intel_snapshot_enabled=True,
        database_backend="postgres",
        database_url="postgresql://localhost/test",
        fred_api_key="secret",
    )

    provenance = worker.effective_config_provenance(
        settings,
        environ={"MARKET_INTEL_SNAPSHOT_ENABLED": "true"},
        dotenv_path=dotenv,
    )

    keys = provenance["keys"]
    assert keys["MARKET_INTEL_SNAPSHOT_ENABLED"]["source"] == "process_env"
    assert keys["MARKET_EVENT_FEEDS_ENABLED"]["source"] == (
        "working_directory_dotenv"
    )
    assert keys["FRED_MACRO_ENABLED"]["source"] == "code_default"
    assert provenance["working_directory_dotenv_present"] is True
    assert provenance["fred_api_key_configured"] is True
    assert "secret" not in str(provenance)


def test_env_parsers_handle_systemd_and_proc_formats() -> None:
    parsed = parse_env_file(
        "# comment\nexport A=1\nB=\"two\"\n\nC='three'\n"
    )
    assert parsed == {"A": "1", "B": "two", "C": "three"}
    assert parse_environ_bytes(b"A=1\0B=x=y\0") == {"A": "1", "B": "x=y"}


def _unit(environ: dict | None, started: datetime) -> dict:
    return {
        "active_state": "active",
        "sub_state": "running",
        "main_pid": 123,
        "drop_in_paths": [],
        "started_at": started,
        "environ": environ,
    }


def test_service_environment_detects_disabled_effective_flag() -> None:
    env_mtime = datetime(2026, 10, 7, 9, tzinfo=timezone.utc)
    env_file = {
        "MARKET_INTEL_SNAPSHOT_ENABLED": "true",
        "DATABASE_URL": "postgresql://a",
    }
    checks = evaluate_service_environment(
        units={
            MARKET_INTEL_UNIT: _unit(
                {
                    "MARKET_INTEL_SNAPSHOT_ENABLED": "false",
                    "DATABASE_URL": "postgresql://b",
                },
                started=env_mtime - timedelta(hours=1),
            ),
            INTELLIGENCE_UNIT: _unit(
                dict(env_file),
                started=env_mtime + timedelta(hours=1),
            ),
        },
        env_file=env_file,
        env_file_mtime=env_mtime,
        working_directory_dotenv={"MARKET_INTEL_SNAPSHOT_ENABLED": "false"},
    )
    by_name = {item["check"]: item for item in checks}

    assert by_name["market_intel_effective_flag"]["status"] == FAIL
    mismatch = by_name["effective_environment_matches_env_file"]
    assert mismatch["status"] == FAIL
    assert "postgresql://" not in str(mismatch)
    assert by_name["processes_started_after_env_change"]["status"] == WARN
    assert by_name["working_directory_dotenv_fallback"]["status"] == WARN


def _healthy_run(snapshot: dict) -> dict:
    return {
        "id": uuid4(),
        "completed_at": datetime(2026, 10, 7, 10, 20, tzinfo=timezone.utc),
        "outputs": [
            {
                "role": "news",
                "provider": "market_intel_snapshot",
                "output": {
                    "events": [],
                    "market_intel_snapshot": {
                        "available": True,
                        "required": True,
                        "id": str(snapshot["id"]),
                    },
                },
            },
            {
                "role": "macro",
                "provider": "anthropic",
                "model": "claude-sonnet-5",
                "reused_cache": False,
                "output": {
                    "macro_regime": "risk_on",
                    "deterministic_macro_context": {
                        "market_intel_snapshot_id": str(snapshot["id"]),
                        "market_intel_snapshot_fingerprint": snapshot[
                            "snapshot_fingerprint"
                        ],
                        "market_intel_snapshot_content_fingerprint": (
                            snapshot_content_fingerprint(snapshot)
                        ),
                    },
                },
            },
        ],
    }


def _reachability(macro_availability: str) -> dict:
    return {
        "components": {
            "macro": {"availability": macro_availability},
            "news": {"availability": "available"},
        }
    }


def test_snapshot_and_run_checks_pass_for_healthy_new_run() -> None:
    snapshot = _snapshot(
        observed_at=datetime(2026, 10, 7, 10, 10, tzinfo=timezone.utc)
    )
    checks = evaluate_snapshot_and_run(
        now=datetime(2026, 10, 7, 10, 21, tzinfo=timezone.utc),
        max_age_seconds=1800,
        latest_snapshot=snapshot,
        snapshots_in_window=2,
        window_seconds=1800,
        run=_healthy_run(snapshot),
        linked_snapshot=snapshot,
        reachability_audit=_reachability("available"),
        required_new_run_after=datetime(
            2026, 10, 7, 10, 0, tzinfo=timezone.utc
        ),
    )

    assert {item["status"] for item in checks} == {PASS}
    assert summarize_checks(checks)["verdict"] == "MACRO_CHAIN_HEALTHY"


def test_snapshot_and_run_checks_flag_neutral_disabled_macro() -> None:
    snapshot = _snapshot(
        observed_at=datetime(2026, 10, 7, 8, tzinfo=timezone.utc)
    )
    run = _healthy_run(snapshot)
    run["outputs"][1]["output"] = {
        "macro_regime": "neutral",
        "agent_disabled": True,
        "disabled_reason": "Required market intelligence snapshot is unavailable",
    }
    checks = evaluate_snapshot_and_run(
        now=datetime(2026, 10, 7, 10, 21, tzinfo=timezone.utc),
        max_age_seconds=1800,
        latest_snapshot=snapshot,
        snapshots_in_window=0,
        window_seconds=1800,
        run=run,
        linked_snapshot=None,
        reachability_audit=_reachability("temporarily_unavailable"),
    )
    failed = summarize_checks(checks)["failed_checks"]

    assert "latest_snapshot_fresh" in failed
    assert "snapshot_cadence" in failed
    assert "macro_not_disabled_fallback" in failed
    assert "reachability_macro_available" in failed
    assert "run_linked_to_snapshot" in failed
    assert summarize_checks(checks)["verdict"] == "MACRO_CHAIN_BROKEN"
