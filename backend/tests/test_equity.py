from decimal import Decimal

from app.domain.models import AgentStatus, LifecycleRequest
from app.services.equity import lifecycle_snapshot


def test_ai_cost_prevents_early_clone() -> None:
    snapshot = lifecycle_snapshot(
        LifecycleRequest(
            birth_capital_usd=Decimal("100"),
            gross_equity_usd=Decimal("300"),
            ai_cost_usd=Decimal("5"),
        )
    )
    assert snapshot.net_equity_usd == Decimal("295")
    assert snapshot.status == AgentStatus.ACTIVE


def test_clone_requires_300_percent_net_equity() -> None:
    snapshot = lifecycle_snapshot(
        LifecycleRequest(
            birth_capital_usd=Decimal("100"),
            gross_equity_usd=Decimal("307"),
            ai_cost_usd=Decimal("5"),
            exchange_fee_usd=Decimal("2"),
        )
    )
    assert snapshot.net_equity_usd == Decimal("300")
    assert snapshot.status == AgentStatus.REPRODUCE


def test_death_uses_net_equity_after_costs() -> None:
    snapshot = lifecycle_snapshot(
        LifecycleRequest(
            birth_capital_usd=Decimal("100"),
            gross_equity_usd=Decimal("55"),
            ai_cost_usd=Decimal("3"),
            exchange_fee_usd=Decimal("2"),
        )
    )
    assert snapshot.net_equity_usd == Decimal("50")
    assert snapshot.status == AgentStatus.DEAD
