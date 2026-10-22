from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, Field, model_validator


class AgentStatus(StrEnum):
    ACTIVE = "active"
    REPRODUCE = "reproduce"
    DEAD = "dead"


class ExecutionMode(StrEnum):
    BACKTEST = "backtest"
    PAPER = "paper"
    LIVE = "live"


class BacktestMode(StrEnum):
    FAITHFUL = "faithful"
    RESEARCH = "research"


class TradingStyle(StrEnum):
    DAY = "day"
    SWING = "swing"


class TradeAction(StrEnum):
    BUY = "buy"
    SELL = "sell"
    HOLD = "hold"
    CLOSE = "close"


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


class PaperOrderRequest(BaseModel):
    agent_id: UUID
    symbol: str = Field(min_length=3, max_length=32)
    action: TradeAction
    market_price_usd: Decimal = Field(gt=0)
    notional_usd: Decimal = Field(default=Decimal("0"), ge=0)
    cash_balance_usd: Decimal = Field(ge=0)
    # Cash backing open futures isolated margins (paper_accounts
    # .reserved_margin_usd). It stays inside cash_balance_usd; a SPOT BUY
    # may only use cash_balance_usd - reserved_margin_usd.
    reserved_margin_usd: Decimal = Field(default=Decimal("0"), ge=0)
    position_quantity: Decimal = Field(default=Decimal("0"), ge=0)
    average_entry_price_usd: Decimal = Field(default=Decimal("0"), ge=0)
    fee_bps: Decimal = Field(default=Decimal("0"), ge=0, le=1000)
    slippage_bps: Decimal = Field(default=Decimal("0"), ge=0, le=1000)
    trading_style: TradingStyle = TradingStyle.DAY

    @model_validator(mode="after")
    def validate_action_amount(self) -> "PaperOrderRequest":
        if ":" in self.symbol:
            raise ValueError(
                "PaperOrderRequest is SPOT only; futures symbols use the "
                "futures PAPER engine"
            )
        if self.reserved_margin_usd > self.cash_balance_usd:
            raise ValueError(
                "reserved_margin_usd cannot exceed cash_balance_usd"
            )
        if self.action in (TradeAction.BUY, TradeAction.SELL):
            if self.notional_usd <= 0:
                raise ValueError("BUY and SELL require notional_usd > 0")

        if self.action in (TradeAction.SELL, TradeAction.CLOSE):
            if self.position_quantity <= 0:
                raise ValueError("SELL and CLOSE require an open long position")

        return self


class PaperFill(BaseModel):
    agent_id: UUID
    symbol: str
    action: TradeAction
    simulated: bool = True
    filled: bool
    quantity: Decimal
    market_price_usd: Decimal
    fill_price_usd: Decimal
    gross_notional_usd: Decimal
    exchange_fee_usd: Decimal
    slippage_cost_usd: Decimal
    realized_pnl_usd: Decimal
    cash_balance_before_usd: Decimal
    cash_balance_after_usd: Decimal
    position_quantity_before: Decimal
    position_quantity_after: Decimal
    average_entry_price_before_usd: Decimal
    average_entry_price_after_usd: Decimal


class TimeExitRequest(BaseModel):
    opened_at: datetime
    trading_style: TradingStyle


class TimeExitResult(BaseModel):
    trading_style: TradingStyle
    opened_at: datetime
    deadline_at: datetime
    should_close: bool
    reason: str


class RuntimeStatus(BaseModel):
    execution_mode: ExecutionMode
    exchange_provider: str
    live_trading_enabled: bool
    live_execution_implemented: bool
    day_max_hold_minutes: int
    swing_max_hold_minutes: int


class UsernameLoginRequest(BaseModel):
    identifier: str = Field(min_length=1, max_length=320)
    password: str = Field(min_length=1, max_length=1024)


class AuthSession(BaseModel):
    access_token: str
    refresh_token: str
    expires_in: int
    token_type: str = "bearer"


class BacktestRequest(BaseModel):
    symbol: str = Field(default="BTC/USD", min_length=3, max_length=32)
    lineage: str = Field(default="momentum-day", min_length=1, max_length=128)
    agent_id: UUID | None = None
    mode: BacktestMode = BacktestMode.FAITHFUL
    interval_minutes: int = Field(default=1, ge=1)
    candle_limit: int = Field(default=720, ge=60, le=720)
    history_days: int = Field(default=0, ge=0, le=30)
    initial_capital_usd: Decimal = Field(default=Decimal("100"), gt=0)
    assumed_ai_cost_per_15m_usd: Decimal = Field(
        default=Decimal("0.008"),
        ge=0,
    )


class ResearchUrlRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2048)
