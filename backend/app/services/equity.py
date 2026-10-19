from decimal import Decimal

from app.domain.models import AgentStatus, LifecycleRequest, LifecycleSnapshot
from app.services.lifecycle import CLONE_MULTIPLIER, DEATH_MULTIPLIER


def lifecycle_snapshot(payload: LifecycleRequest) -> LifecycleSnapshot:
    # AI usage is a platform overhead, not a trading loss.
    # Exchange execution costs remain part of strategy equity.
    total_cost = (
        payload.exchange_fee_usd
        + payload.funding_fee_usd
        + payload.slippage_cost_usd
        + payload.data_cost_usd
    )

    net_equity = max(Decimal("0"), payload.gross_equity_usd - total_cost)
    death_threshold = payload.birth_capital_usd * DEATH_MULTIPLIER
    clone_threshold = payload.birth_capital_usd * CLONE_MULTIPLIER

    if net_equity <= death_threshold:
        status = AgentStatus.DEAD
    elif net_equity >= clone_threshold:
        status = AgentStatus.REPRODUCE
    else:
        status = AgentStatus.ACTIVE

    return LifecycleSnapshot(
        birth_capital_usd=payload.birth_capital_usd,
        gross_equity_usd=payload.gross_equity_usd,
        total_cost_usd=total_cost,
        net_equity_usd=net_equity,
        death_threshold_usd=death_threshold,
        clone_threshold_usd=clone_threshold,
        status=status,
    )
