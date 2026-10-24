"""Shared types of the futures PAPER execution engine (phase C).

docs/okx-futures-long-short.md, "Futures PAPER execution (phase C)".

The engine is split into a pure model (``futures_paper_model``), a pure
futures Risk Guard (``futures_risk_guard``), a PostgreSQL repository that
applies a plan atomically under row locks (``futures_paper_repository``) and
an orchestrator (``futures_paper_engine``). They meet only through the types
in this module, so every money amount, currency and identity is explicit.

Conventions:

* Every money amount is a ``Decimal``. ``*_usd`` amounts are in the USD PAPER
  ledger; ``*_native`` amounts are in the named currency.
* Instrument prices stay in the instrument's ``price_currency``; amounts
  (PnL, fees, funding, margin) are first computed in the instrument's
  ``settle_currency`` and converted to the USD ledger with an explicit,
  timestamped ``FxQuote``. Identity conversion exists only for the same
  currency code; USD and USDC are different currencies.
* Quantities: ``contracts`` are OKX contracts; ``base_quantity`` is
  contracts x ctVal x ctMult in the base asset. Both are absolute (never
  negative); the direction is ``PositionSide``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from enum import StrEnum
from typing import Any, AsyncContextManager, Mapping, Protocol, Sequence

from app.domain.trading import (
    MarketType,
    OrderSide,
    PositionEffect,
    PositionSide,
)
from app.services.paper_capital import free_cash_usd
from app.services.market_data.okx_futures import (
    FundingModel,
    FuturesInstrumentSpec,
    FuturesMarketSnapshot,
    PositionTier,
)

ZERO = Decimal("0")
ONE = Decimal("1")

PAPER_FUTURES_VENUE = "okx"
# execution_orders.exchange for simulated futures orders. Kept apart from
# the spot PAPER exchange value ('paper') so client order ids never collide.
PAPER_FUTURES_EXCHANGE = "paper_futures"
CLIENT_ORDER_PREFIX = "paper-futures:"


class FuturesExecutionError(RuntimeError):
    """A futures PAPER operation refused with a stable code."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


# Stable rejection codes. Tests and the documentation refer to these.
class RejectCode(StrEnum):
    FLAG_DISABLED = "paper_futures_execution_disabled"
    LIVE_NOT_SUPPORTED = "live_futures_not_supported"
    PERMISSION_DENIED = "permission_denied"
    LEVERAGE_ABOVE_CAP = "leverage_above_cap"
    INVALID_INTENT = "invalid_intent"
    CONTRACT_BLOCKED = "contract_model_blocked"
    METADATA_MISSING = "instrument_metadata_missing"
    TIERS_MISSING = "position_tiers_missing"
    FEES_UNVERIFIED = "fee_schedule_unverified"
    FUNDING_UNKNOWN = "funding_model_unknown"
    MARKET_STALE = "market_data_stale"
    MARKET_MISSING = "market_data_missing"
    FX_MISSING = "fx_rate_missing"
    FX_STALE = "fx_rate_stale"
    BELOW_MIN_SIZE = "below_min_order_size"
    LOT_SIZE = "invalid_lot_size"
    NO_LIQUIDITY = "no_liquidity"
    LIMIT_NOT_MARKETABLE = "resting_limit_orders_not_simulated"
    INSUFFICIENT_MARGIN = "insufficient_available_margin"
    POSITION_NOTIONAL_CAP = "position_notional_cap"
    MARGIN_UTILIZATION_CAP = "margin_utilization_cap"
    COMBINED_EXPOSURE_CAP = "combined_exposure_cap"
    AGENT_NOT_ACTIVE = "agent_not_active"
    ENTRIES_PAUSED = "paper_entries_paused"
    EXECUTION_HALTED = "execution_halted"
    LIQUIDATION_PENDING = "position_below_maintenance_margin"
    REDUCE_PRICE_UNAVAILABLE = "reduce_price_unavailable"
    STALE_STATE = "stale_position_state"
    IDEMPOTENCY_CONFLICT = "idempotency_key_reused_with_different_request"
    # P3: an add needs the agent's entry protections (risk.py); a missing
    # context fails closed. Agent #1's fixed policy has no futures sizing.
    ENTRY_PROTECTIONS_MISSING = "entry_protections_missing"
    AUTONOMOUS_POLICY_FUTURES = "autonomous_policy_futures_unsupported"
    # P4 market-risk caps on adds (owner's decision 2026-10-24).
    MARKET_LIMITS_MISSING = "market_limits_missing"
    SPREAD_CAP = "spread_above_cap"
    SLIPPAGE_CAP = "slippage_above_cap"
    FUNDING_RATE_UNKNOWN = "funding_rate_unknown"
    FUNDING_RATE_CAP = "funding_rate_above_cap"
    # P5: an add must leave the position with a valid stop-loss.
    STOP_LOSS_REQUIRED = "stop_loss_required"
    PROTECTIVE_LEVELS_INVALID = "protective_levels_invalid"


class LiquidityRole(StrEnum):
    MAKER = "maker"
    TAKER = "taker"


class OrderType(StrEnum):
    MARKET = "market"
    # Marketable limit (IOC): fills only against the book up to the limit
    # price. A limit order that would rest is refused (no resting book).
    LIMIT_IOC = "limit_ioc"


class OrderOrigin(StrEnum):
    AGENT_DECISION = "agent_decision"
    LIQUIDATION = "liquidation"
    # P5: a CLOSE made by the stop-loss / take-profit monitor (migration 110).
    PROTECTIVE_EXIT = "protective_exit"


class LedgerEntryType(StrEnum):
    """futures_paper_ledger_entries.entry_type (migration 108).

    ``amount_usd`` is the signed effect on ``paper_accounts.cash_balance_usd``
    for the cash types and on ``reserved_margin_usd`` for the margin types.
    """

    TRADING_FEE = "trading_fee"            # cash, <= 0 (a maker rebate > 0)
    REALIZED_PNL = "realized_pnl"          # cash, signed
    FUNDING = "funding"                    # cash, signed (paid < 0)
    LIQUIDATION_FEE = "liquidation_fee"    # cash, <= 0
    MARGIN_RESERVE = "margin_reserve"      # reserved, > 0
    MARGIN_RELEASE = "margin_release"      # reserved, < 0
    INSOLVENCY_DEFICIT = "insolvency_deficit"  # deficit, > 0 (see docs)


CASH_ENTRY_TYPES = frozenset(
    {
        LedgerEntryType.TRADING_FEE,
        LedgerEntryType.REALIZED_PNL,
        LedgerEntryType.FUNDING,
        LedgerEntryType.LIQUIDATION_FEE,
    }
)
MARGIN_ENTRY_TYPES = frozenset(
    {LedgerEntryType.MARGIN_RESERVE, LedgerEntryType.MARGIN_RELEASE}
)


# Market inputs ---------------------------------------------------------------


@dataclass(frozen=True)
class FxQuote:
    """``1 base = bid..ask quote`` at ``observed_at`` from ``source``.

    Identity quotes (same currency) are created only by
    ``futures_paper_model.identity_fx``; USD and USDC are never identical.
    """

    base_currency: str
    quote_currency: str
    bid: Decimal
    ask: Decimal
    observed_at: datetime
    source: str


@dataclass(frozen=True)
class FeeSchedule:
    """Operator-verified OKX fee rates as fractions of notional.

    A positive rate is a cost; a negative maker rate is a rebate.
    """

    maker_rate: Decimal
    taker_rate: Decimal
    source: str
    verified_at: datetime | None = None


@dataclass(frozen=True)
class BookLevel:
    price: Decimal
    contracts: Decimal


@dataclass(frozen=True)
class OrderBook:
    """Order book in the instrument's price currency; sizes in contracts."""

    bids: tuple[BookLevel, ...]
    asks: tuple[BookLevel, ...]
    observed_at: datetime


@dataclass(frozen=True)
class FuturesMarketInputs:
    """Everything the model needs for one symbol, from live data or fixtures.

    ``None`` means the input is unavailable; the engine never substitutes
    a default.
    """

    symbol: str
    instrument: FuturesInstrumentSpec | None
    market: FuturesMarketSnapshot | None
    order_book: OrderBook | None
    tiers: tuple[PositionTier, ...]
    fees: FeeSchedule | None
    funding_model: FundingModel
    # FX quotes keyed by (base_currency, quote_currency).
    fx: Mapping[tuple[str, str], FxQuote] = field(default_factory=dict)
    contract_blockers: tuple[str, ...] = ()
    as_of: datetime | None = None
    # futures_market_snapshots.id of ``market`` when it was stored (P5); a
    # fill records the observation it was priced from.
    market_snapshot_id: int | None = None


class FuturesMarketDataProvider(Protocol):
    async def market_inputs(
        self, symbol: str, *, now: datetime
    ) -> FuturesMarketInputs: ...


# Account and position state --------------------------------------------------


@dataclass(frozen=True)
class FuturesAccountState:
    agent_id: str
    cash_balance_usd: Decimal
    reserved_margin_usd: Decimal
    realized_pnl_usd: Decimal
    insolvency_deficit_usd: Decimal = ZERO

    @property
    def free_cash_usd(self) -> Decimal:
        # After an insolvency cash is pinned at the reserved margin and the
        # uncovered loss is carried as a deficit; later cash (e.g. a SPOT
        # sale) repays it before it can back new exposure. One rule for
        # SPOT and FUTURES (app.services.paper_capital).
        return free_cash_usd(
            cash_balance_usd=self.cash_balance_usd,
            reserved_margin_usd=self.reserved_margin_usd,
            insolvency_deficit_usd=self.insolvency_deficit_usd,
        )


@dataclass(frozen=True)
class FuturesPositionState:
    """One open futures position (``paper_positions`` FUTURES row)."""

    agent_id: str
    symbol: str
    instrument_id: str
    position_episode_id: str
    side: PositionSide
    contracts: Decimal
    base_quantity: Decimal
    contract_size: Decimal              # base asset per contract
    average_entry_price_native: Decimal  # in price_currency
    price_currency: str
    settle_currency: str
    leverage: Decimal
    initial_margin_usd: Decimal          # reserved for this position
    maintenance_margin_usd: Decimal
    liquidation_price_native: Decimal | None
    instrument_metadata_fingerprint: str
    opened_at: datetime
    last_funding_at: datetime | None = None
    # P5 protective levels in the price currency (migration 110).
    stop_loss_price_native: Decimal | None = None
    take_profit_price_native: Decimal | None = None


@dataclass(frozen=True)
class SpotExposure:
    """Open SPOT positions valued in USD, for the common capital base."""

    gross_notional_usd: Decimal
    valued_at: datetime | None = None
    # Gross notional per underlying asset (paper_capital.underlying_asset):
    # max_position_pct applies per asset across SPOT and FUTURES (P3).
    by_underlying: Mapping[str, Decimal] = field(default_factory=dict)


# Requests, plans and results -------------------------------------------------


@dataclass(frozen=True)
class FuturesOrderRequest:
    """One explicit futures operation.

    ``idempotency_key`` identifies the operation across retries and worker
    restarts; the same key with a different request is refused.
    ``contracts`` is the requested size (lot multiples); ``leverage`` is only
    used for OPEN (INCREASE keeps the position's leverage).
    """

    agent_id: str
    symbol: str
    side: PositionSide
    effect: PositionEffect
    contracts: Decimal
    idempotency_key: str
    decision_id: str | None
    leverage: Decimal | None = None
    order_type: OrderType = OrderType.MARKET
    limit_price_native: Decimal | None = None
    origin: OrderOrigin = OrderOrigin.AGENT_DECISION
    reason: str = ""
    # P5: protective levels in the price currency. An OPEN must set a
    # stop-loss; an INCREASE may replace the position's levels (unset keeps
    # them); a reduce never carries them.
    stop_loss_price_native: Decimal | None = None
    take_profit_price_native: Decimal | None = None

    @property
    def market_type(self) -> MarketType:
        return MarketType.FUTURES

    @property
    def client_order_id(self) -> str:
        return f"{CLIENT_ORDER_PREFIX}{self.idempotency_key}"


@dataclass(frozen=True)
class FillSlice:
    """One simulated fill against one book level (or the fallback price)."""

    contracts: Decimal
    base_quantity: Decimal
    price_native: Decimal         # tick-rounded, incl. slippage
    reference_price_native: Decimal  # book/mark price before slippage
    liquidity_role: LiquidityRole
    fee_settle: Decimal           # >0 cost, <0 rebate, settle currency
    fee_usd: Decimal              # cash effect is -fee_usd
    slippage_cost_usd: Decimal    # >= 0, informational (already in price)
    realized_pnl_settle: Decimal
    realized_pnl_usd: Decimal
    # The fill price converted to USD with the plan's FX (stored as
    # execution_fills.fill_price_usd). Optional only when the price currency
    # is USD itself; the repository refuses a non-USD slice without it.
    price_usd: Decimal | None = None


@dataclass(frozen=True)
class LedgerEntryPlan:
    entry_type: LedgerEntryType
    amount_usd: Decimal
    amount_native: Decimal
    currency: str
    event_key: str                # globally unique, idempotency
    fx: Mapping[str, Any] = field(default_factory=dict)
    details: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PositionAfter:
    """The position after the plan; ``contracts == 0`` means closed."""

    side: PositionSide | None
    contracts: Decimal
    base_quantity: Decimal
    average_entry_price_native: Decimal
    leverage: Decimal
    initial_margin_usd: Decimal
    maintenance_margin_usd: Decimal
    liquidation_price_native: Decimal | None
    stop_loss_price_native: Decimal | None = None
    take_profit_price_native: Decimal | None = None


@dataclass(frozen=True)
class ExecutionPlan:
    """A fully computed, not yet persisted futures execution.

    ``requested_contracts`` may exceed ``filled_contracts`` (partial fill);
    the unfilled rest is cancelled (IOC), never left resting.
    """

    request: FuturesOrderRequest
    order_side: OrderSide
    reduce_only: bool
    instrument_id: str
    metadata_fingerprint: str
    price_currency: str
    settle_currency: str
    requested_contracts: Decimal
    filled_contracts: Decimal
    fills: tuple[FillSlice, ...]
    ledger: tuple[LedgerEntryPlan, ...]
    position_before: FuturesPositionState | None
    position_after: PositionAfter
    # Sum of the cash ledger entries (the full loss). Cash moves by
    # cash_delta_usd + insolvency_deficit_delta_usd.
    cash_delta_usd: Decimal
    reserved_margin_delta_usd: Decimal  # sum of margin ledger entries
    insolvency_deficit_delta_usd: Decimal
    risk_snapshot: Mapping[str, Any]
    market_snapshot: Mapping[str, Any]
    planned_at: datetime

    @property
    def order_status(self) -> str:
        if self.filled_contracts == ZERO:
            return "rejected"
        if self.filled_contracts < self.requested_contracts:
            return "partially_filled"
        return "filled"


@dataclass(frozen=True)
class ExecutionResult:
    order_id: str
    client_order_id: str
    status: str
    filled_contracts: Decimal
    replayed: bool                  # True: idempotent replay, nothing written
    position_episode_id: str | None
    fill_ids: tuple[str, ...] = ()
    reject_code: str | None = None


@dataclass(frozen=True)
class RiskDecision:
    approved: bool
    reason: str
    snapshot: Mapping[str, Any] = field(default_factory=dict)


# Persistence protocol ---------------------------------------------------------


class LockedFuturesState(Protocol):
    """State of one agent locked for one transaction.

    Obtained from ``FuturesPaperRepository.lock_agent``; the account row and
    every futures position row of the agent are locked ``FOR UPDATE`` until
    the context exits. ``apply`` and the other writers run in the same
    transaction; an exception rolls everything back.
    """

    account: FuturesAccountState
    positions: Sequence[FuturesPositionState]

    def position(self, symbol: str) -> FuturesPositionState | None: ...

    async def find_order(
        self, client_order_id: str
    ) -> ExecutionResult | None: ...

    async def request_fingerprint(
        self, client_order_id: str
    ) -> str | None: ...

    async def apply(self, plan: ExecutionPlan) -> ExecutionResult: ...

    async def record_rejection(
        self, request: FuturesOrderRequest, *, code: str,
        details: Mapping[str, Any],
    ) -> ExecutionResult: ...

    async def apply_funding(
        self, entries: Sequence["FundingAccrual"]
    ) -> int: ...

    async def liquidation_count(self, position_episode_id: str) -> int: ...

    async def record_liquidation(
        self, *, position_episode_id: str, symbol: str, sequence: int,
        kind: str, trigger_mark_price_native: Decimal,
        position_equity_usd: Decimal, maintenance_margin_usd: Decimal,
        contracts_before: Decimal, contracts_liquidated: Decimal,
        order_id: str, details: Mapping[str, Any] | None = None,
    ) -> str: ...


@dataclass(frozen=True)
class FundingAccrual:
    """One funding settlement for one position episode at one time."""

    agent_id: str
    position_episode_id: str
    symbol: str
    instrument_id: str
    funding_time: datetime
    side: PositionSide
    base_quantity: Decimal
    mark_price_native: Decimal
    funding_rate: Decimal
    amount_settle: Decimal       # signed cash effect in settle currency
    amount_usd: Decimal          # signed cash effect in USD
    settle_currency: str
    fx: Mapping[str, Any]

    @property
    def event_key(self) -> str:
        # UTC-normalised so the key never depends on a session time zone.
        at = self.funding_time.astimezone(timezone.utc).isoformat()
        return f"funding:{self.position_episode_id}:{at}"


class FuturesPaperRepository(Protocol):
    def lock_agent(
        self, agent_id: str
    ) -> AsyncContextManager[LockedFuturesState]: ...

    async def list_open_futures_positions(
        self, agent_id: str | None = None
    ) -> list[FuturesPositionState]: ...

    async def base_quantity_at(
        self, position_episode_id: str, at: datetime
    ) -> Decimal: ...

    async def reconcile(
        self, agent_id: str | None = None
    ) -> list[dict[str, Any]]: ...


def _canonical_decimal(value: Decimal | None) -> str | None:
    if value is None:
        return None
    normalized = Decimal(value).normalize()
    return format(normalized, "f")


def request_fingerprint(request: FuturesOrderRequest) -> str:
    """sha256 of the canonical request, stored as
    ``execution_orders.request_fingerprint`` (migration 108).

    The same idempotency key with a different fingerprint is
    ``IDEMPOTENCY_CONFLICT``. ``reason`` is descriptive text and not part of
    the identity; decimals are normalized (``1.0`` == ``1``).
    """
    import hashlib
    import json

    payload = {
        "agent_id": str(request.agent_id),
        "symbol": request.symbol,
        "side": PositionSide(request.side).value,
        "effect": PositionEffect(request.effect).value,
        "contracts": _canonical_decimal(request.contracts),
        "idempotency_key": request.idempotency_key,
        "decision_id": (
            str(request.decision_id) if request.decision_id else None
        ),
        "leverage": _canonical_decimal(request.leverage),
        "order_type": OrderType(request.order_type).value,
        "limit_price_native": _canonical_decimal(request.limit_price_native),
        "origin": OrderOrigin(request.origin).value,
    }
    # P5 levels join the identity only when set, so every fingerprint stored
    # before them is unchanged.
    if request.stop_loss_price_native is not None:
        payload["stop_loss_price_native"] = _canonical_decimal(
            request.stop_loss_price_native
        )
    if request.take_profit_price_native is not None:
        payload["take_profit_price_native"] = _canonical_decimal(
            request.take_profit_price_native
        )
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


__all__ = [name for name in dir() if not name.startswith("_")]
