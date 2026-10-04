import asyncio
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

from app.workers import colony


class _Repository:
    def __init__(self) -> None:
        self.reactivation_calls = 0

    async def get_account(self, agent_id):
        return {"cash_balance_usd": Decimal("100")}

    async def get_position(self, *, agent_id, symbol):
        return None

    async def get_last_trade_at(self, agent_id):
        return None

    async def get_reactivation_completed_episode_count(
        self,
        *,
        agent_id,
        reactivated_at,
    ):
        self.reactivation_calls += 1
        return 7


def test_risk_context_carries_lifecycle_policy_and_reactivation(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        colony,
        "get_settings",
        lambda: SimpleNamespace(
            critic_high_risk_size_multiplier=Decimal("0.50")
        ),
    )
    repository = _Repository()
    agent = {
        "id": "11111111-1111-4111-8111-111111111111",
        "status": "active",
        "net_equity_usd": Decimal("100"),
        "peak_net_equity_usd": Decimal("110"),
        "genome": {},
        "risk_policy_version": "risk-guard-recovery-v1",
        "lifecycle_policy_version": "lifecycle-policy-v1",
        "lifecycle_state": "ACTIVE",
        "reactivated_at": datetime(
            2026, 10, 1, tzinfo=timezone.utc
        ),
        "execution_halted": False,
    }

    context, _ = asyncio.run(
        colony._risk_context(
            repository=repository,
            agent=agent,
            symbol="BTC/USD",
            price=Decimal("100"),
        )
    )

    assert context.risk_policy_version == "risk-guard-recovery-v1"
    assert context.lifecycle_policy_version == "lifecycle-policy-v1"
    assert context.lifecycle_state == "ACTIVE"
    assert context.reactivation_completed_episodes == 7
    assert context.execution_halted is False
    assert repository.reactivation_calls == 1


def test_legacy_risk_context_does_not_request_reactivation_count(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        colony,
        "get_settings",
        lambda: SimpleNamespace(
            critic_high_risk_size_multiplier=Decimal("0.50")
        ),
    )
    repository = _Repository()
    agent = {
        "id": "22222222-2222-4222-8222-222222222222",
        "status": "active",
        "net_equity_usd": Decimal("100"),
        "peak_net_equity_usd": Decimal("100"),
        "genome": {},
        "risk_policy_version": "legacy-risk-v0",
        "lifecycle_policy_version": "legacy-lifecycle-v0",
        "lifecycle_state": None,
        "reactivated_at": None,
        "execution_halted": False,
    }

    context, _ = asyncio.run(
        colony._risk_context(
            repository=repository,
            agent=agent,
            symbol="BTC/USD",
            price=Decimal("100"),
        )
    )

    assert context.risk_policy_version == "legacy-risk-v0"
    assert context.reactivation_completed_episodes is None
    assert repository.reactivation_calls == 0
