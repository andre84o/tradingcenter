import asyncio
from decimal import Decimal

import pytest

from app.ai.budget import (
    AIBudgetExceededError,
    AIBudgetGuard,
)
from app.config import Settings
from app.domain.models import TradeAction
from app.services.risk import RiskContext, evaluate_risk


def _postgres_settings(**overrides):
    values = {
        "database_backend": "postgres",
        "database_url": "postgresql://unused",
        "ai_hourly_spend_limit_usd": Decimal("2"),
        "ai_daily_spend_limit_usd": Decimal("10"),
    }
    values.update(overrides)
    return Settings(**values)


def test_disabled_budget_does_not_read_database() -> None:
    async def fail_reader():
        raise AssertionError("disabled budget must not query spend")

    guard = AIBudgetGuard(
        Settings(),
        spend_reader=fail_reader,
    )

    snapshot = asyncio.run(
        guard.assert_available(
            provider="deepseek",
            role="quant",
        )
    )

    assert snapshot.enabled is False


def test_hourly_budget_blocks_new_provider_call() -> None:
    async def reader():
        return Decimal("2.00"), Decimal("4.00")

    guard = AIBudgetGuard(
        _postgres_settings(),
        spend_reader=reader,
    )

    with pytest.raises(AIBudgetExceededError, match="hourly"):
        asyncio.run(
            guard.assert_available(
                provider="deepseek",
                role="quant",
            )
        )


def test_daily_budget_blocks_new_provider_call() -> None:
    async def reader():
        return Decimal("1.00"), Decimal("10.00")

    guard = AIBudgetGuard(
        _postgres_settings(),
        spend_reader=reader,
    )

    with pytest.raises(AIBudgetExceededError, match="daily"):
        asyncio.run(
            guard.assert_available(
                provider="openai",
                role="synthesis",
            )
        )


def test_budget_allows_call_below_limits() -> None:
    async def reader():
        return Decimal("0.50"), Decimal("3.00")

    guard = AIBudgetGuard(
        _postgres_settings(),
        spend_reader=reader,
    )

    snapshot = asyncio.run(
        guard.assert_available(
            provider="anthropic",
            role="critic",
        )
    )

    assert snapshot.hourly_spend_usd == Decimal("0.50")
    assert snapshot.daily_spend_usd == Decimal("3.00")


def test_budget_limits_require_postgres() -> None:
    with pytest.raises(
        ValueError,
        match="AI spend limits require DATABASE_BACKEND=postgres",
    ):
        Settings(ai_hourly_spend_limit_usd=Decimal("1"))


def test_budget_entry_block_never_blocks_exit() -> None:
    context = RiskContext(
        agent_status="active",
        net_equity_usd=Decimal("100"),
        peak_net_equity_usd=Decimal("100"),
        cash_balance_usd=Decimal("50"),
        position_quantity=Decimal("0.5"),
        market_price_usd=Decimal("100"),
        last_trade_at=None,
        genome={},
        critic_block_entry=True,
    )

    buy = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("1"),
        context=context,
    )
    sell = evaluate_risk(
        action=TradeAction.SELL,
        confidence=Decimal("1"),
        context=context,
    )

    assert buy.approved is False
    assert buy.reason == "critic_entry_block"
    assert sell.approved is True
    assert sell.approved_action == TradeAction.CLOSE
