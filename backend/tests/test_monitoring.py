import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.config import Settings
from app.services.monitoring import build_paper_monitoring_snapshot


class FakeColonyRepository:
    async def get_colony_risk_net_equity(self, *, risk_date):
        return Decimal("480")

    async def get_or_create_colony_daily_baseline(
        self,
        *,
        risk_date,
        starting_net_equity_usd,
    ):
        assert starting_net_equity_usd == Decimal("480")
        return Decimal("500")

    async def get_colony_total_exposure_usd(self, *, exchange):
        assert exchange == "kraken"
        return Decimal("240")


class FakeIntelligenceRepository:
    async def get_latest_completed_run(self):
        now = datetime.now(timezone.utc)
        return {
            "id": "run-1",
            "completed_at": now - timedelta(minutes=5),
            "quant_context": {
                "BTC/USD": {
                    "1": {"score": 0.1},
                    "5": {"score": 0.2},
                    "15": {"score": 0.3},
                    "60": {"score": 0.4},
                }
            },
            "final_decisions": {
                "decision_engine": "python_agent_strategy_v2",
            },
            "outputs": [
                {
                    "role": "quant",
                    "provider": "deepseek",
                    "model": "deepseek-flash",
                    "reused_cache": False,
                    "estimated_cost_usd": Decimal("0.001"),
                    "created_at": now - timedelta(minutes=5),
                },
                {
                    "role": "macro",
                    "provider": "anthropic",
                    "model": "claude-sonnet-5",
                    "output": {"macro_regime": "neutral"},
                    "reused_cache": True,
                    "estimated_cost_usd": Decimal("0"),
                    "created_at": now - timedelta(minutes=5),
                },
                {
                    "role": "critic",
                    "provider": "python",
                    "model": "agreement-gate-v1",
                    "reused_cache": False,
                    "estimated_cost_usd": Decimal("0"),
                    "created_at": now - timedelta(minutes=5),
                },
                {
                    "role": "chief_trader",
                    "provider": "openai",
                    "model": "gpt-5.6-terra",
                    "reused_cache": False,
                    "estimated_cost_usd": Decimal("0.002"),
                    "created_at": now - timedelta(minutes=5),
                },
            ],
        }


class FakeBudgetSnapshot:
    enabled = True
    hourly_spend_usd = Decimal("0.25")
    daily_spend_usd = Decimal("1.50")
    hourly_limit_usd = Decimal("1")
    daily_limit_usd = Decimal("5")

    def exceeded_reason(self):
        return None


class FakeProviderBudgetSnapshot:
    def __init__(
        self,
        provider: str,
        *,
        status: str,
        hourly_spend: str,
        daily_spend: str,
    ) -> None:
        self.provider = provider
        self.enabled = True
        self.status = status
        self.hourly_spend_usd = Decimal(hourly_spend)
        self.daily_spend_usd = Decimal(daily_spend)
        self.hourly_soft_limit_usd = Decimal("0.40")
        self.hourly_hard_limit_usd = Decimal("0.50")
        self.daily_soft_limit_usd = Decimal("1.60")
        self.daily_hard_limit_usd = Decimal("2.00")

    def soft_warning_reason(self):
        if self.status == "soft_limit":
            return "provider soft warning"
        return None

    def hard_exceeded_reason(self):
        if self.status == "hard_limit":
            return "provider hard block"
        return None


class FakeBudgetGuard:
    def __init__(self, settings):
        self.settings = settings

    async def snapshot(self):
        return FakeBudgetSnapshot()

    async def provider_snapshots(self):
        return [
            FakeProviderBudgetSnapshot(
                "deepseek",
                status="ok",
                hourly_spend="0.08",
                daily_spend="0.44",
            ),
            FakeProviderBudgetSnapshot(
                "anthropic",
                status="soft_limit",
                hourly_spend="0.42",
                daily_spend="1.60",
            ),
        ]


class FakeQuantReliabilityReader:
    def __init__(self, database_url):
        assert database_url == "postgresql://test"

    async def snapshot(self):
        return {
            "available": True, "period": "utc_day", "first_calls": 90,
            "retry_calls": 66, "saved_provider_outputs": 88,
            "invalid_output_fallbacks": 2,
            "estimated_cost_usd": "0.46135",
            "billing_reconciled": False,
        }


class FakeLearningRepository:
    def __init__(self, *, database_url):
        assert database_url == "postgresql://test"

    async def get_ai_shadow_summary(self):
        now = datetime.now(timezone.utc)
        return [
            {
                "role": "macro",
                "provider": "anthropic",
                "model": "claude-sonnet-5",
                "horizon_minutes": 60,
                "samples": 20,
                "scored_samples": 20,
                "accuracy": Decimal("0.55"),
                "best_naive_strategy": "always_flat",
                "best_naive_accuracy": Decimal("0.50"),
                "edge_vs_best_naive_pp": Decimal("5"),
                "latest_labeled_at": now - timedelta(minutes=2),
            }
        ]


def test_paper_monitoring_uses_colony_risk_semantics(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.services.monitoring.create_colony_repository",
        lambda settings: FakeColonyRepository(),
    )
    monkeypatch.setattr(
        "app.services.monitoring.create_intelligence_repository",
        lambda settings: FakeIntelligenceRepository(),
    )
    monkeypatch.setattr(
        "app.services.monitoring.AIBudgetGuard",
        FakeBudgetGuard,
    )
    monkeypatch.setattr(
        "app.services.monitoring.PostgresLearningRepository",
        FakeLearningRepository,
    )
    monkeypatch.setattr(
        "app.services.monitoring.PostgresQuantReliabilityReader",
        FakeQuantReliabilityReader,
    )

    async def fake_worker_health():
        return [
            {
                "unit": "tradingcenter-quant.service",
                "status": "healthy",
                "active_state": "active",
                "sub_state": "running",
                "main_pid": 123,
                "restart_count": 0,
            }
        ]

    monkeypatch.setattr(
        "app.services.monitoring.get_core_worker_health",
        fake_worker_health,
    )

    now = datetime.now(timezone.utc)
    overview = {
        "latest_quant": [
            {
                "calculated_at": (
                    now - timedelta(seconds=30)
                ).isoformat()
            }
        ],
        "recent_decisions": [
            {
                "created_at": (
                    now - timedelta(minutes=5)
                ).isoformat()
            }
        ],
    }
    settings = Settings(
        paper_score_normalization_policy="legacy-retained-v1",
        database_backend="postgres",
        database_url="postgresql://test",
        market_data_provider="kraken",
        colony_max_daily_loss_pct=Decimal("0.10"),
        colony_max_total_exposure_pct=Decimal("0.60"),
        ai_hourly_spend_limit_usd=Decimal("1"),
        ai_daily_spend_limit_usd=Decimal("5"),
        quant_poll_seconds=60,
        intelligence_poll_seconds=900,
        claude_critic_enabled=False,
    )

    snapshot = asyncio.run(
        build_paper_monitoring_snapshot(
            settings=settings,
            overview=overview,
        )
    )

    risk = snapshot["risk"]
    assert risk["available"] is True
    assert risk["starting_net_equity_usd"] == "500"
    assert risk["current_net_equity_usd"] == "480"
    assert risk["daily_pnl_usd"] == "-20"
    assert risk["daily_loss_pct"] == "4.00"
    assert risk["daily_loss_limit_usd"] == "50.00"
    assert risk["daily_loss_utilization_pct"] == "40.0"
    assert risk["total_exposure_usd"] == "240"
    assert risk["exposure_pct"] == "50.0"
    assert risk["exposure_limit_usd"] == "288.00"
    assert float(risk["exposure_utilization_pct"]) == pytest.approx(
        83.3333333333
    )

    budget = snapshot["ai_budget"]
    assert snapshot["ai_kill_switches"] == {
        "deepseek_quant_enabled": True,
        "claude_macro_enabled": True,
        "claude_critic_enabled": False,
        "openai_synthesis_enabled": True,
    }
    assert budget["hourly_spend_usd"] == "0.25"
    assert budget["daily_spend_usd"] == "1.50"
    assert budget["blocked_reason"] is None
    assert budget["providers"][0]["provider"] == "deepseek"
    assert budget["providers"][0]["status"] == "ok"
    assert budget["providers"][1]["provider"] == "anthropic"
    assert budget["providers"][1]["status"] == "soft_limit"
    assert budget["quant_reliability"]["available"] is True
    assert budget["quant_reliability"]["retry_calls"] == 66
    assert budget["quant_reliability"]["invalid_output_fallbacks"] == 2
    assert (
        budget["providers"][1]["soft_warning_reason"]
        == "provider soft warning"
    )

    agents = {
        row["role"]: row
        for row in snapshot["ai_agents"]
    }
    assert agents["quant"]["provider"] == "deepseek"
    assert agents["macro"]["provider"] == "anthropic"
    assert agents["macro"]["model"] == "claude-sonnet-5"
    assert agents["macro"]["reused_cache"] is True
    assert agents["critic"]["provider"] == "python"
    assert agents["synthesis"]["provider"] == "openai"
    assert agents["synthesis"]["model"] == "gpt-5.6-terra"

    capability = {
        row["lineage"]: row
        for row in snapshot["genome_capability_statuses"]
    }
    assert capability["momentum-day"]["status"] == "READY"
    # Without the Python-Chief reserve (score-agent-availability-v2) quant=+1
    # reaches balanced-day under neutral macro (1.0 / 2.6 >= 0.34).
    assert capability["balanced-day"]["status"] == "READY"
    assert (
        capability["news-reactive-day"]["status"]
        == "INCOMPATIBLE_WITH_RUNTIME"
    )
    assert (
        capability["conservative-day"]["status"]
        == "INCOMPATIBLE_WITH_RUNTIME"
    )
    assert (
        capability["macro-swing"]["status"]
        == "CURRENTLY_UNREACHABLE"
    )

    shadow = snapshot["shadow_summary"][0]
    assert shadow["edge_vs_best_naive_pp"] == "5"
    assert snapshot["freshness"]["quant"]["status"] == "healthy"
    assert (
        snapshot["freshness"]["intelligence"]["status"]
        == "healthy"
    )
    assert (
        snapshot["freshness"]["learning_labels"]["status"]
        == "observed"
    )
    assert snapshot["worker_health"][0]["status"] == "healthy"
    assert snapshot["worker_health"][0]["restart_count"] == 0
