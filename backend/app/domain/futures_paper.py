"""Shared types of the futures PAPER execution engine (phase C).

The engine (``app.services.paper_futures``), the futures Risk Guard
(``app.services.futures_risk``), the PostgreSQL persistence
(``PostgresColonyRepository.execute_futures_order`` and friends) and the
service/worker layer (``app.services.futures_paper_service``) exchange only
these frozen dataclasses. docs/okx-futures-long-short.md, "Phase C:
execution model".

Model in one paragraph: isolated margin per position, linear contracts whose
value is in the base asset, prices in the instrument's price currency (USD
for X-Perps) and PnL/fees/funding in the settlement currency (USDC for this
account), converted into the USD PAPER ledger with an explicit, timestamped
FX quote. Cash always includes the isolated margins; ``reserved_margin_usd``
is the part of cash that backs open futures positions. A loss is paid from
the position's own isolated margin only; anything beyond it is recorded as
``futures_deficit_usd`` (insolvency) instead of touching other capital.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any
from uuid import UUID

from app.domain.trading import OrderSide, PositionEffect, PositionSide

ENGINE_VERSION = "futures-paper-engine-v1"
LIQUIDATION_MODEL_VERSION = "futures-paper-liquidation-v1"
FUNDING_MODEL_VERSION = "futures-paper-funding-v1"
ZERO = Decimal("0")


class FuturesExecutionError(ValueError):
    """Any refusal of the engine. ``code`` is stable and machine-readable."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


@dataclass(frozen=True)
class FxQuote:
    """USD per 1 unit of ``currency``; explicit and timestamped.

    For ``currency == "USD"`` the only valid quote is the identity (bid = ask
    = 1, ``source="identity"``). Every other currency needs a real quote;
    USD and USDC are never treated as identical.
    """

    currency: str
    bid: Decimal
    ask: Decimal
    observed_at: datetime
    source: str


@dataclass(frozen=True)
class MarginTier:
    min_contracts: Decimal
    max_contracts: Decimal
    maintenance_margin_rate: Decimal
    initial_margin_rate: Decimal | None
    max_leverage: Decimal | None


@dataclass(frozen=True)
class FuturesContractTerms:
    """Everything about the instrument the math needs, all verified.

    Built only from OKX data (public instrument + account view + tiers +
    fee group) by the service layer; never hand-written outside fixtures.
    """

    internal_symbol: str
    venue: str
    instrument_id: str
    contract_value: Decimal
    contract_multiplier: Decimal
    contract_value_currency: str
    price_currency: str
    settle_currency: str
    tick_size: Decimal
    lot_size: Decimal
    min_size: Decimal
    max_leverage: Decimal | None
    tiers: tuple[MarginTier, ...]
    maker_fee_bps: Decimal
    taker_fee_bps: Decimal
    # "periodic" or "none", already reconciled with OKX (decision 2).
    funding_model: str
    metadata_fingerprint: str
    fee_group_id: str | None = None


@dataclass(frozen=True)
class BookLevel:
    price: Decimal
    contracts: Decimal


@dataclass(frozen=True)
class FuturesQuote:
    """Market state for one instrument, in its price currency."""

    instrument_id: str
    bid: Decimal
    ask: Decimal
    quote_observed_at: datetime
    mark: Decimal
    mark_observed_at: datetime
    bids: tuple[BookLevel, ...]
    asks: tuple[BookLevel, ...]
    book_observed_at: datetime
    index: Decimal | None = None
    index_observed_at: datetime | None = None


@dataclass(frozen=True)
class FuturesPositionState:
    agent_id: UUID
    symbol: str
    instrument_id: str
    side: PositionSide
    contracts: Decimal
    # Average entry price in the instrument's price currency.
    entry_price: Decimal
    leverage: Decimal
    # Isolated margin balance in USD (paper_positions.initial_margin_usd).
    margin_usd: Decimal
    realized_pnl_usd: Decimal = ZERO
    fees_paid_usd: Decimal = ZERO
    funding_net_usd: Decimal = ZERO
    last_funding_at: datetime | None = None
    position_episode_id: UUID | None = None
    version: int = 0
    liquidation_pending: bool = False


@dataclass(frozen=True)
class FuturesAccountState:
    agent_id: UUID
    cash_usd: Decimal
    reserved_margin_usd: Decimal
    deficit_usd: Decimal = ZERO

    @property
    def available_usd(self) -> Decimal:
        """Cash not backing any futures position (spot and new margin)."""
        return self.cash_usd - self.reserved_margin_usd


@dataclass(frozen=True)
class FuturesOrderRequest:
    agent_id: UUID
    symbol: str
    side: PositionSide
    effect: PositionEffect
    contracts: Decimal
    leverage: Decimal
    # Fraction of each book level the simulated order may take (0, 1].
    max_book_participation: Decimal = Decimal("0.25")
    # Extra adverse slippage on top of the book walk, in bps (>= 0).
    extra_slippage_bps: Decimal = ZERO
    liquidity: str = "taker"
    liquidation: bool = False


@dataclass(frozen=True)
class FxConversion:
    rate: Decimal
    side: str  # "bid", "ask" or "identity"
    observed_at: datetime
    source: str


@dataclass(frozen=True)
class FuturesFillResult:
    """Outcome of one simulated IOC order; all amounts are deltas."""

    request: FuturesOrderRequest
    order_side: OrderSide
    requested_contracts: Decimal
    filled_contracts: Decimal
    avg_fill_price: Decimal
    reference_mid: Decimal
    levels: tuple[BookLevel, ...]
    notional_settle: Decimal
    notional_usd: Decimal
    fee_bps: Decimal
    fee_settle: Decimal
    fee_usd: Decimal
    # Gross of fees; zero for OPEN/INCREASE.
    realized_pnl_settle: Decimal
    realized_pnl_usd: Decimal
    slippage_cost_usd: Decimal
    margin_reserved_usd: Decimal
    margin_released_usd: Decimal
    cash_delta_usd: Decimal
    deficit_delta_usd: Decimal
    pnl_fx: FxConversion | None
    fee_fx: FxConversion
    notional_fx: FxConversion
    position_before: FuturesPositionState | None
    position_after: FuturesPositionState | None
    account_before: FuturesAccountState
    account_after: FuturesAccountState
    liquidation_price_after: Decimal | None
    maintenance_margin_after_usd: Decimal | None
    audit: dict[str, Any] = field(default_factory=dict)

    @property
    def partial(self) -> bool:
        return self.filled_contracts < self.requested_contracts


@dataclass(frozen=True)
class MarginHealth:
    unrealized_pnl_usd: Decimal
    margin_balance_usd: Decimal
    equity_usd: Decimal  # margin balance + unrealized PnL
    maintenance_margin_usd: Decimal
    # equity / maintenance; None when maintenance is zero.
    health_ratio: Decimal | None
    liquidatable: bool
    liquidation_price: Decimal | None
    mark_price: Decimal
    mark_observed_at: datetime


@dataclass(frozen=True)
class FundingPayment:
    funding_time: datetime
    funding_rate: Decimal
    contracts: Decimal
    mark_price: Decimal
    notional_settle: Decimal
    # Signed: positive = received, negative = paid.
    amount_settle: Decimal
    amount_usd: Decimal
    fx: FxConversion
    margin_before_usd: Decimal
    margin_after_usd: Decimal
    deficit_delta_usd: Decimal
    position_after: FuturesPositionState
    account_after: FuturesAccountState


@dataclass(frozen=True)
class FuturesRiskDecision:
    approved: bool
    reason: str
    # Contracts the guard allows (may be lower than requested; 0 = refused).
    approved_contracts: Decimal
    checks: dict[str, Any] = field(default_factory=dict)


__all__ = [
    "BookLevel",
    "ENGINE_VERSION",
    "FUNDING_MODEL_VERSION",
    "FundingPayment",
    "FuturesAccountState",
    "FuturesContractTerms",
    "FuturesExecutionError",
    "FuturesFillResult",
    "FuturesOrderRequest",
    "FuturesPositionState",
    "FuturesQuote",
    "FuturesRiskDecision",
    "FxConversion",
    "FxQuote",
    "LIQUIDATION_MODEL_VERSION",
    "MarginHealth",
    "MarginTier",
]
