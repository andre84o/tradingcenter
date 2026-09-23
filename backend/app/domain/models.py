from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, Field


class AgentStatus(StrEnum):
    ACTIVE = "active"
    REPRODUCE = "reproduce"
    DEAD = "dead"


class LifecycleRequest(BaseModel):
    birth_capital_usd: Decimal = Field(gt=0)
    gross_equity_usd: Decimal = Field(ge=0)
    ai_cost_usd: Decimal = Field(default=Decimal("0"), ge=0)
    exchange_fee_usd: Decimal = Field(default=Decimal("0"), ge=0)
    funding_fee_usd: Decimal = Field(default=Decimal("0"), ge=0)
    slippage_cost_usd: Decimal = Field(default=Decimal("0"), ge=0)
    data_cost_usd: Decimal = Field(default=Decimal("0"), ge=0)


class LifecycleSnapshot(BaseModel):
    birth_capital_usd: Decimal
    gross_equity_usd: Decimal
    total_cost_usd: Decimal
    net_equity_usd: Decimal
    death_threshold_usd: Decimal
    clone_threshold_usd: Decimal
    status: AgentStatus
