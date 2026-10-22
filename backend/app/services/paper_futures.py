"""Pure futures PAPER execution engine (phase C).

Deterministic ``Decimal`` math only: no I/O, no clock reads (``now`` is
always a parameter), no randomness. The persistence layer runs these
functions on the *locked* account/position state and writes what they
return; nothing here books anything by itself.

Model (docs/okx-futures-long-short.md, "Phase C: execution model"):

* linear contracts whose value is in the base asset; prices in the
  instrument's price currency (USD for X-Perps), PnL/fees/funding in the
  settlement currency (USDC for this account);
* every settlement amount enters the USD ledger through an explicit FX quote:
  credits at the FX bid, debits (fees, margins, losses) at the FX ask; USD
  settlement needs the identity quote, USD and USDC are never identical;
* isolated margin per position; cash includes all isolated margins and
  ``reserved_margin_usd`` is the part of cash backing open positions; a loss
  is paid from the position's own margin only and anything beyond it becomes
  ``futures_deficit_usd``;
* every order is an IOC against the stored order book (whole lots, at most
  ``max_book_participation`` of each level); no liquidity is a refusal, never
  an invented price.

Rounding is always against the agent and at the database scale: USD amounts
to 8 decimals (``numeric(20, 8)``), settlement amounts and prices to 12
(``numeric(30, 12)``). Credits round down, debits/requirements round up, fill
prices round to the tick against the trader.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import ROUND_CEILING, ROUND_DOWN, ROUND_FLOOR, Decimal
from typing import Any

from app.domain.futures_paper import (
    ENGINE_VERSION,
    FUNDING_MODEL_VERSION,
    LIQUIDATION_MODEL_VERSION,
    BookLevel,
    FundingPayment,
    FuturesAccountState,
    FuturesContractTerms,
    FuturesExecutionError,
    FuturesFillResult,
    FuturesOrderRequest,
    FuturesPositionState,
    FuturesQuote,
    FxConversion,
    FxQuote,
    MarginHealth,
    MarginTier,
)
from app.domain.trading import (
    ADDING_EFFECTS,
    MarketType,
    OrderIntent,
    PositionEffect,
    PositionSide,
    PositionState,
    TradingModelError,
    order_side_for,
    validate_intent,
)
from app.services.market_data.okx_futures import (
    FundingModel,
    FundingObservation,
    FuturesInstrumentSpec,
    OKXFuturesError,
    PositionTier,
    contract_model_blockers,
    fee_bps_for_group,
    reconcile_account_instrument,
    resolve_funding_model,
)
from app.services.market_data.paper_usdc_fx import (
    MAX_SPREAD_BPS as USDC_MAX_SPREAD_BPS,
    MAX_USDC_USD,
    MIN_USDC_USD,
)
from app.services.trading_permissions import FUTURES_LEVERAGE_HARD_CAP

ZERO = Decimal("0")
ONE = Decimal("1")
BPS = Decimal("10000")
USD_QUANTUM = Decimal("0.00000001")
SETTLE_QUANTUM = Decimal("0.000000000001")
PRICE_QUANTUM = SETTLE_QUANTUM
RATIO_QUANTUM = Decimal("0.00000001")
MAX_CLOCK_SKEW_SECONDS = Decimal("5")
# A funding period is valued at the mark observed at (or close to) its
# funding time; anything further away is refused instead of guessed.
DEFAULT_FUNDING_MARK_MAX_DISTANCE_SECONDS = Decimal("300")
SUPPORTED_PRICE_CURRENCIES = frozenset({"USD"})
FUNDING_MODELS_FOR_EXECUTION = frozenset({"periodic", "none"})
# Blockers that must stop new exposure but never trap an open position: a
# REDUCE/CLOSE near expiry or with an unverified funding model must still be
# executable (``build_contract_terms(..., reduce_only=True)``).
REDUCE_TOLERATED_BLOCKERS = frozenset({
    "instrument_near_expiry",
    "funding_model_unknown",
})
LIQUIDITY_TAKER = "taker"
LIQUIDITY_MAKER = "maker"


# Small helpers --------------------------------------------------------------


def _s(value: Any) -> Any:
    """Audit representation: Decimals/datetimes/enums as strings."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if hasattr(value, "value") and isinstance(getattr(value, "value"), str):
        return value.value
    if isinstance(value, (list, tuple)):
        return [_s(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _s(item) for key, item in value.items()}
    return str(value)


def _q(value: Decimal, quantum: Decimal, rounding: str) -> Decimal:
    return value.quantize(quantum, rounding=rounding)


def _require_aware(at: datetime, *, code: str, name: str) -> None:
    if not isinstance(at, datetime) or at.tzinfo is None:
        raise FuturesExecutionError(code, f"{name} must be timezone-aware")


def _age_seconds(now: datetime, at: datetime) -> Decimal:
    return Decimal(str((now - at).total_seconds()))


def _finite_positive(value: Any, *, code: str, name: str) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite() or value <= ZERO:
        raise FuturesExecutionError(code, f"{name} must be a positive Decimal")
    return value


def _sign(side: PositionSide) -> Decimal:
    return ONE if side is PositionSide.LONG else -ONE


# FX -------------------------------------------------------------------------


def _validate_fx(
    fx: FxQuote,
    *,
    settle_currency: str,
    now: datetime,
    max_age_seconds: Decimal,
) -> bool:
    """Validate ``fx`` for ``settle_currency``; return True for identity."""
    if not isinstance(fx, FxQuote):
        raise FuturesExecutionError("fx_invalid", "FX quote missing")
    _require_aware(now, code="invalid_clock", name="now")
    settle = str(settle_currency or "").strip().upper()
    if not settle:
        raise FuturesExecutionError("fx_currency_mismatch", "Settlement currency missing")
    currency = str(fx.currency or "").strip().upper()
    if settle == "USD":
        if (
            currency != "USD"
            or fx.source != "identity"
            or fx.bid != ONE
            or fx.ask != ONE
        ):
            raise FuturesExecutionError(
                "fx_identity_required",
                "USD settlement requires the identity quote (bid = ask = 1)",
            )
        return True
    if currency != settle:
        raise FuturesExecutionError(
            "fx_currency_mismatch",
            f"FX quote is for {currency or '<empty>'}, settlement is {settle}",
        )
    if fx.source == "identity" or currency == "USD":
        raise FuturesExecutionError(
            "fx_invalid",
            f"{settle} needs a real FX quote; USD and {settle} are not identical",
        )
    for name in ("bid", "ask"):
        _finite_positive(getattr(fx, name), code="fx_invalid", name=f"FX {name}")
    if fx.bid > fx.ask:
        raise FuturesExecutionError("fx_invalid", "Crossed FX quote")
    _require_aware(fx.observed_at, code="fx_invalid", name="FX observed_at")
    age = _age_seconds(now, fx.observed_at)
    if age < -MAX_CLOCK_SKEW_SECONDS:
        raise FuturesExecutionError("fx_from_future", "FX quote is from the future")
    if age > max_age_seconds:
        raise FuturesExecutionError(
            "fx_stale", f"FX quote is {age}s old (max {max_age_seconds}s)",
        )
    if settle == "USDC":
        if not MIN_USDC_USD <= fx.bid <= fx.ask <= MAX_USDC_USD:
            raise FuturesExecutionError("fx_depeg", "USDC/USD outside the peg band")
        mid = (fx.bid + fx.ask) / 2
        if (fx.ask - fx.bid) / mid * BPS > USDC_MAX_SPREAD_BPS:
            raise FuturesExecutionError(
                "fx_spread_too_wide", "USDC/USD spread exceeds the safety cap",
            )
    return False


def fx_to_usd(
    amount_settle: Decimal,
    fx: FxQuote,
    *,
    settle_currency: str,
    now: datetime,
    max_age_seconds: Decimal,
) -> tuple[Decimal, FxConversion]:
    """Convert a signed settlement amount into USD (8 decimals).

    A credit to the agent (amount > 0) uses the FX bid, a debit (amount < 0)
    and zero use the ask; the result rounds down, i.e. always against the
    agent. ``settle_currency == "USD"`` needs the identity quote.
    """
    if not isinstance(amount_settle, Decimal) or not amount_settle.is_finite():
        raise FuturesExecutionError("invalid_amount", "Amount must be a finite Decimal")
    identity = _validate_fx(
        fx, settle_currency=settle_currency, now=now, max_age_seconds=max_age_seconds,
    )
    if identity:
        rate, side = ONE, "identity"
    elif amount_settle > ZERO:
        rate, side = fx.bid, "bid"
    else:
        rate, side = fx.ask, "ask"
    usd = _q(amount_settle * rate, USD_QUANTUM, ROUND_FLOOR)
    return usd, FxConversion(
        rate=rate, side=side, observed_at=fx.observed_at, source=fx.source,
    )


def fx_debit_to_usd(
    amount_settle_positive: Decimal,
    fx: FxQuote,
    *,
    settle_currency: str,
    now: datetime,
    max_age_seconds: Decimal,
) -> tuple[Decimal, FxConversion]:
    """USD value of a cost or requirement (>= 0) at the FX ask, rounded up."""
    if (
        not isinstance(amount_settle_positive, Decimal)
        or not amount_settle_positive.is_finite()
        or amount_settle_positive < ZERO
    ):
        raise FuturesExecutionError(
            "invalid_amount", "A debit amount must be a finite Decimal >= 0",
        )
    usd, conversion = fx_to_usd(
        -amount_settle_positive,
        fx,
        settle_currency=settle_currency,
        now=now,
        max_age_seconds=max_age_seconds,
    )
    # fx_to_usd floors the negative value (larger debit); report it positive.
    return -usd, conversion


def _usd_to_settle_units(
    amount_usd: Decimal,
    fx: FxQuote,
    *,
    settle_currency: str,
    now: datetime,
    max_age_seconds: Decimal,
) -> Decimal:
    """Settlement units a USD balance buys (at the FX ask, rounded down)."""
    identity = _validate_fx(
        fx, settle_currency=settle_currency, now=now, max_age_seconds=max_age_seconds,
    )
    rate = ONE if identity else fx.ask
    return _q(amount_usd / rate, SETTLE_QUANTUM, ROUND_FLOOR)


# Contract terms -------------------------------------------------------------


def _margin_tiers(
    tiers: list[PositionTier],
    *,
    lot_size: Decimal,
    min_size: Decimal,
) -> tuple[tuple[MarginTier, ...], list[str]]:
    blockers: list[str] = []
    if not tiers:
        return (), ["position_tiers_missing"]
    ordered = sorted(tiers, key=lambda tier: (tier.min_size, tier.max_size))
    converted = tuple(
        MarginTier(
            min_contracts=tier.min_size,
            max_contracts=tier.max_size,
            maintenance_margin_rate=tier.maintenance_margin_rate,
            initial_margin_rate=tier.initial_margin_rate,
            max_leverage=tier.max_leverage,
        )
        for tier in ordered
    )
    if converted[0].min_contracts > min_size:
        blockers.append("position_tiers_not_covering_min_size")
    for previous, current in zip(converted, converted[1:]):
        if current.min_contracts < previous.max_contracts:
            blockers.append("position_tiers_overlap")
        elif current.min_contracts - previous.max_contracts > lot_size:
            blockers.append("position_tiers_gap")
    for tier in converted:
        if tier.max_contracts < tier.min_contracts:
            blockers.append("position_tiers_invalid")
        if not ZERO < tier.maintenance_margin_rate < ONE:
            blockers.append("position_tiers_invalid")
    return converted, blockers


def build_contract_terms(
    public: FuturesInstrumentSpec,
    account: FuturesInstrumentSpec | None,
    tiers: list[PositionTier],
    trade_fee_rows: list[dict],
    funding_observation: FundingObservation,
    *,
    operator_funding_model: str,
    verified_settle_currencies: frozenset[str],
    now: datetime,
    reduce_only: bool = False,
) -> FuturesContractTerms:
    """Verified contract terms for the engine, or a refusal.

    The account instrument view is authoritative for settlement currency,
    fee group and the sizes the math uses; the public view supplies the price
    currency. Every blocker is collected; the first one is the error code and
    the message lists all of them.

    ``reduce_only=True`` tolerates the blockers in
    ``REDUCE_TOLERATED_BLOCKERS`` (expiry nearing, funding model unknown) so
    an open position can always be reduced or closed; the result then carries
    ``funding_model="unknown"`` when funding is not verified, which the engine
    refuses for OPEN/INCREASE and for funding. Valuation blockers (settlement
    currency, contract type, fees, tiers) are never tolerated.
    """
    _require_aware(now, code="invalid_clock", name="now")
    blockers: list[str] = []
    try:
        reconciled = reconcile_account_instrument(public, account)
    except OKXFuturesError as exc:
        raise FuturesExecutionError(exc.code, str(exc)) from None
    blockers.extend(reconciled["blockers"])

    price_currency = public.price_currency
    if not price_currency:
        blockers.append("price_currency_unknown")
    elif price_currency not in SUPPORTED_PRICE_CURRENCIES:
        blockers.append("price_currency_not_supported")

    maker_bps = taker_bps = None
    margin_tiers: tuple[MarginTier, ...] = ()
    if account is not None:
        blockers.extend(
            contract_model_blockers(
                account,
                verified_settle_currencies=frozenset(verified_settle_currencies),
                now=now,
            )
        )
        for name in ("tick_size", "lot_size", "min_size"):
            if getattr(public, name) != getattr(account, name):
                blockers.append(f"contract_terms_disagree:{name}")
        if account.fee_group_id is not None:
            try:
                fees = fee_bps_for_group(list(trade_fee_rows), account.fee_group_id)
            except OKXFuturesError as exc:
                blockers.append(exc.code)
            else:
                maker_bps = fees["maker_fee_bps"]
                taker_bps = fees["taker_fee_bps"]
                if taker_bps < ZERO:
                    # A taker rebate is not a model v1 supports.
                    blockers.append("taker_fee_negative")
        margin_tiers, tier_blockers = _margin_tiers(
            list(tiers), lot_size=account.lot_size, min_size=account.min_size,
        )
        blockers.extend(tier_blockers)
    else:
        if not tiers:
            blockers.append("position_tiers_missing")

    model = resolve_funding_model(
        funding_observation, operator_verified_model=operator_funding_model,
    )
    if model is FundingModel.PERIODIC_VERIFIED:
        funding_model = "periodic"
    elif model is FundingModel.NONE_VERIFIED:
        funding_model = "none"
    else:
        funding_model = "unknown"
        blockers.append("funding_model_unknown")

    unique: list[str] = []
    for blocker in blockers:
        if blocker not in unique:
            unique.append(blocker)
    effective = [
        blocker
        for blocker in unique
        if not (reduce_only and blocker in REDUCE_TOLERATED_BLOCKERS)
    ]
    if effective:
        raise FuturesExecutionError(
            effective[0],
            "Futures contract terms blocked: " + ", ".join(unique),
        )
    assert account is not None and maker_bps is not None and taker_bps is not None

    max_leverage_values = [
        value
        for value in (public.max_leverage, account.max_leverage)
        if value is not None
    ]
    return FuturesContractTerms(
        internal_symbol=account.internal_symbol,
        venue="okx",
        instrument_id=account.instrument_id,
        contract_value=account.contract_value,
        contract_multiplier=account.contract_multiplier,
        contract_value_currency=account.contract_value_currency,
        price_currency=price_currency,
        settle_currency=str(reconciled["settle_currency"]).upper(),
        tick_size=account.tick_size,
        lot_size=account.lot_size,
        min_size=account.min_size,
        max_leverage=min(max_leverage_values) if max_leverage_values else None,
        tiers=margin_tiers,
        maker_fee_bps=maker_bps,
        taker_fee_bps=taker_bps,
        funding_model=funding_model,
        metadata_fingerprint=account.metadata_fingerprint,
        fee_group_id=account.fee_group_id,
    )


# Contract math --------------------------------------------------------------


def base_quantity(terms: FuturesContractTerms, contracts: Decimal) -> Decimal:
    """Base-asset units of ``contracts`` (contracts × ctVal × ctMult)."""
    if not isinstance(contracts, Decimal) or not contracts.is_finite():
        raise FuturesExecutionError("invalid_contracts", "Contracts must be a Decimal")
    if contracts < ZERO:
        raise FuturesExecutionError("negative_contracts", "Contracts cannot be negative")
    return contracts * terms.contract_value * terms.contract_multiplier


def validate_contracts(
    terms: FuturesContractTerms,
    contracts: Decimal,
    *,
    adds_exposure: bool,
) -> Decimal:
    """Positive, a whole multiple of ``lot_size``, >= ``min_size`` when adding."""
    if not isinstance(contracts, Decimal) or not contracts.is_finite():
        raise FuturesExecutionError("invalid_contracts", "Contracts must be a Decimal")
    if contracts <= ZERO:
        raise FuturesExecutionError("non_positive_quantity", "Contracts must be positive")
    if contracts % terms.lot_size != ZERO:
        raise FuturesExecutionError(
            "not_lot_multiple",
            f"{contracts} contracts is not a multiple of lot size {terms.lot_size}",
        )
    if adds_exposure and contracts < terms.min_size:
        raise FuturesExecutionError(
            "below_min_size",
            f"{contracts} contracts is below the minimum size {terms.min_size}",
        )
    return contracts


def tier_for(terms: FuturesContractTerms, contracts: Decimal) -> MarginTier:
    """The margin tier for a position size (the stricter one on a boundary)."""
    matching = [
        tier
        for tier in terms.tiers
        if tier.min_contracts <= contracts <= tier.max_contracts
    ]
    if not matching:
        raise FuturesExecutionError(
            "size_outside_tiers",
            f"{contracts} contracts is outside the published margin tiers",
        )
    return max(matching, key=lambda tier: tier.maintenance_margin_rate)


def _round_to_tick(terms: FuturesContractTerms, price: Decimal, *, buys: bool) -> Decimal:
    ticks = (price / terms.tick_size).to_integral_value(
        rounding=ROUND_CEILING if buys else ROUND_FLOOR
    )
    return ticks * terms.tick_size


def fee_settle_for(
    terms: FuturesContractTerms,
    notional_settle: Decimal,
    *,
    liquidity: str,
) -> tuple[Decimal, Decimal]:
    """(fee_bps, fee in settlement units rounded up) for one fill."""
    if liquidity == LIQUIDITY_TAKER:
        fee_bps = terms.taker_fee_bps
    elif liquidity == LIQUIDITY_MAKER:
        fee_bps = terms.maker_fee_bps
    else:
        raise FuturesExecutionError("invalid_liquidity", f"Unknown liquidity {liquidity!r}")
    fee = _q(notional_settle * fee_bps / BPS, SETTLE_QUANTUM, ROUND_CEILING)
    return fee_bps, fee


def _fee_to_usd(
    fee_settle: Decimal,
    fx: FxQuote,
    *,
    settle_currency: str,
    now: datetime,
    max_age_seconds: Decimal,
) -> tuple[Decimal, FxConversion]:
    """Fee cost in USD (positive = paid; a rebate is a negative cost)."""
    usd, conversion = fx_to_usd(
        -fee_settle,
        fx,
        settle_currency=settle_currency,
        now=now,
        max_age_seconds=max_age_seconds,
    )
    return -usd, conversion


def simulate_book_fill(
    levels: tuple[BookLevel, ...],
    contracts: Decimal,
    *,
    lot_size: Decimal,
    max_participation: Decimal,
) -> tuple[Decimal, tuple[BookLevel, ...], Decimal]:
    """Walk ``levels`` in the given order (best first).

    Takes at most ``max_participation`` of each level, in whole lots, until
    ``contracts`` are filled. Returns (filled, consumed levels, VWAP); the
    VWAP is 0 when nothing was filled.
    """
    if not ZERO < max_participation <= ONE:
        raise FuturesExecutionError(
            "invalid_participation", "max_participation must be in (0, 1]",
        )
    if lot_size <= ZERO:
        raise FuturesExecutionError("invalid_lot_size", "lot_size must be positive")
    if contracts <= ZERO:
        raise FuturesExecutionError("non_positive_quantity", "Contracts must be positive")
    remaining = contracts
    consumed: list[BookLevel] = []
    value = ZERO
    for level in levels:
        if remaining <= ZERO:
            break
        if not level.price.is_finite() or level.price <= ZERO:
            raise FuturesExecutionError("invalid_book", "Book level price must be positive")
        if not level.contracts.is_finite() or level.contracts < ZERO:
            raise FuturesExecutionError("invalid_book", "Book level size cannot be negative")
        available = (
            (level.contracts * max_participation / lot_size).to_integral_value(
                rounding=ROUND_DOWN
            )
            * lot_size
        )
        take = min(available, remaining)
        if take <= ZERO:
            continue
        consumed.append(BookLevel(price=level.price, contracts=take))
        value += level.price * take
        remaining -= take
    filled = contracts - remaining
    vwap = value / filled if filled > ZERO else ZERO
    return filled, tuple(consumed), vwap


# Market data ----------------------------------------------------------------


def _check_fresh(
    at: datetime | None,
    *,
    now: datetime,
    max_age_seconds: Decimal,
    name: str,
) -> Decimal:
    if at is None:
        raise FuturesExecutionError("market_data_missing", f"{name} timestamp missing")
    _require_aware(at, code="market_data_missing", name=name)
    age = _age_seconds(now, at)
    if age < -MAX_CLOCK_SKEW_SECONDS:
        raise FuturesExecutionError("market_data_from_future", f"{name} is from the future")
    if age > max_age_seconds:
        raise FuturesExecutionError(
            "market_data_stale", f"{name} is {age}s old (max {max_age_seconds}s)",
        )
    return age


def _validate_quote_prices(quote: FuturesQuote) -> Decimal:
    _finite_positive(quote.bid, code="invalid_quote", name="bid")
    _finite_positive(quote.ask, code="invalid_quote", name="ask")
    _finite_positive(quote.mark, code="invalid_quote", name="mark")
    if quote.bid > quote.ask:
        raise FuturesExecutionError("crossed_quote", "Quote bid is above ask")
    return (quote.bid + quote.ask) / 2


def _sorted_book(quote: FuturesQuote) -> tuple[tuple[BookLevel, ...], tuple[BookLevel, ...]]:
    bids = tuple(sorted(quote.bids, key=lambda level: level.price, reverse=True))
    asks = tuple(sorted(quote.asks, key=lambda level: level.price))
    if bids and asks and bids[0].price >= asks[0].price:
        raise FuturesExecutionError("crossed_book", "Order book is crossed")
    return bids, asks


# Margin and liquidation -----------------------------------------------------


def maintenance_margin_usd(
    position: FuturesPositionState,
    terms: FuturesContractTerms,
    mark: Decimal,
    fx: FxQuote,
    *,
    now: datetime,
    fx_max_age_seconds: Decimal,
) -> Decimal:
    """``mmr(tier) × to_usd_debit(mark × base) + estimated taker close fee``."""
    _finite_positive(mark, code="invalid_quote", name="mark")
    tier = tier_for(terms, position.contracts)
    notional_settle = mark * base_quantity(terms, position.contracts)
    notional_usd, _ = fx_debit_to_usd(
        notional_settle,
        fx,
        settle_currency=terms.settle_currency,
        now=now,
        max_age_seconds=fx_max_age_seconds,
    )
    _, close_fee_settle = fee_settle_for(terms, notional_settle, liquidity=LIQUIDITY_TAKER)
    close_fee_usd, _ = _fee_to_usd(
        close_fee_settle,
        fx,
        settle_currency=terms.settle_currency,
        now=now,
        max_age_seconds=fx_max_age_seconds,
    )
    maintenance = _q(
        tier.maintenance_margin_rate * notional_usd, USD_QUANTUM, ROUND_CEILING,
    )
    return maintenance + max(close_fee_usd, ZERO)


def estimated_liquidation_price(
    position: FuturesPositionState,
    terms: FuturesContractTerms,
    fx: FxQuote,
    *,
    now: datetime,
    fx_max_age_seconds: Decimal,
) -> Decimal | None:
    """Estimated liquidation price in the price currency (simulation only).

    LONG ``P = (E·b − M) / (b·(1 − m − f))``, SHORT
    ``P = (E·b + M) / (b·(1 + m + f))`` with ``M`` the isolated margin in
    settlement units (USD → settlement at the FX ask), ``m`` the tier mmr and
    ``f`` the taker fee rate. None when the formula gives no positive price.
    Rounded towards the mark (earlier liquidation).
    """
    if position.contracts <= ZERO:
        return None
    b = base_quantity(terms, position.contracts)
    m = tier_for(terms, position.contracts).maintenance_margin_rate
    f = max(terms.taker_fee_bps, ZERO) / BPS
    margin_settle = _usd_to_settle_units(
        position.margin_usd,
        fx,
        settle_currency=terms.settle_currency,
        now=now,
        max_age_seconds=fx_max_age_seconds,
    )
    entry_value = position.entry_price * b
    if position.side is PositionSide.LONG:
        denominator = b * (ONE - m - f)
        if denominator <= ZERO:
            return None
        price = (entry_value - margin_settle) / denominator
        rounding = ROUND_CEILING
    else:
        denominator = b * (ONE + m + f)
        price = (entry_value + margin_settle) / denominator
        rounding = ROUND_FLOOR
    if price <= ZERO:
        return None
    price = _q(price, PRICE_QUANTUM, rounding)
    return price if price > ZERO else None


def _unrealized_usd(
    position: FuturesPositionState,
    terms: FuturesContractTerms,
    mark: Decimal,
    fx: FxQuote,
    *,
    now: datetime,
    fx_max_age_seconds: Decimal,
) -> tuple[Decimal, Decimal]:
    unrealized_settle = _q(
        _sign(position.side)
        * (mark - position.entry_price)
        * base_quantity(terms, position.contracts),
        SETTLE_QUANTUM,
        ROUND_FLOOR,
    )
    unrealized_usd, _ = fx_to_usd(
        unrealized_settle,
        fx,
        settle_currency=terms.settle_currency,
        now=now,
        max_age_seconds=fx_max_age_seconds,
    )
    return unrealized_settle, unrealized_usd


def margin_health(
    position: FuturesPositionState,
    terms: FuturesContractTerms,
    quote: FuturesQuote,
    fx: FxQuote,
    *,
    now: datetime,
    fx_max_age_seconds: Decimal,
    mark_max_age_seconds: Decimal,
) -> MarginHealth:
    """Isolated-margin health on a fresh mark (a stale mark raises)."""
    _require_aware(now, code="invalid_clock", name="now")
    if quote.instrument_id != terms.instrument_id:
        raise FuturesExecutionError("quote_instrument_mismatch", "Quote is for another instrument")
    if position.instrument_id != terms.instrument_id:
        raise FuturesExecutionError("position_instrument_mismatch", "Position is for another instrument")
    _finite_positive(quote.mark, code="invalid_quote", name="mark")
    _check_fresh(
        quote.mark_observed_at,
        now=now,
        max_age_seconds=mark_max_age_seconds,
        name="mark price",
    )
    _, unrealized_usd = _unrealized_usd(
        position, terms, quote.mark, fx, now=now, fx_max_age_seconds=fx_max_age_seconds,
    )
    maintenance = maintenance_margin_usd(
        position, terms, quote.mark, fx, now=now, fx_max_age_seconds=fx_max_age_seconds,
    )
    equity = position.margin_usd + unrealized_usd
    health = (
        _q(equity / maintenance, RATIO_QUANTUM, ROUND_FLOOR)
        if maintenance > ZERO
        else None
    )
    return MarginHealth(
        unrealized_pnl_usd=unrealized_usd,
        margin_balance_usd=position.margin_usd,
        equity_usd=equity,
        maintenance_margin_usd=maintenance,
        health_ratio=health,
        liquidatable=equity <= maintenance,
        liquidation_price=estimated_liquidation_price(
            position, terms, fx, now=now, fx_max_age_seconds=fx_max_age_seconds,
        ),
        mark_price=quote.mark,
        mark_observed_at=quote.mark_observed_at,
    )


# Orders ---------------------------------------------------------------------


def _check_leverage(
    terms: FuturesContractTerms,
    leverage: Decimal,
    tier: MarginTier,
) -> None:
    if not isinstance(leverage, Decimal) or not leverage.is_finite():
        raise FuturesExecutionError("invalid_leverage", "Leverage must be a Decimal")
    if leverage < ONE:
        raise FuturesExecutionError("leverage_below_one", "Leverage must be at least 1")
    if leverage > FUTURES_LEVERAGE_HARD_CAP:
        raise FuturesExecutionError(
            "leverage_above_hard_cap",
            f"Leverage {leverage} above the hard cap {FUTURES_LEVERAGE_HARD_CAP}",
        )
    if terms.max_leverage is not None and leverage > terms.max_leverage:
        raise FuturesExecutionError(
            "leverage_above_instrument_max",
            f"Leverage {leverage} above the instrument maximum {terms.max_leverage}",
        )
    if tier.max_leverage is not None and leverage > tier.max_leverage:
        raise FuturesExecutionError(
            "leverage_above_tier_max",
            f"Leverage {leverage} above the tier maximum {tier.max_leverage}",
        )


def _validate_terms(terms: FuturesContractTerms) -> None:
    for name in ("contract_value", "contract_multiplier", "tick_size", "lot_size", "min_size"):
        _finite_positive(getattr(terms, name), code="contract_terms_invalid", name=name)
    if not terms.tiers:
        raise FuturesExecutionError("position_tiers_missing", "Contract terms have no margin tiers")
    if terms.price_currency not in SUPPORTED_PRICE_CURRENCIES:
        raise FuturesExecutionError(
            "price_currency_not_supported",
            f"Price currency {terms.price_currency!r} is not supported by model v1",
        )
    if not terms.settle_currency:
        raise FuturesExecutionError("settle_currency_unknown", "Settlement currency missing")


def simulate_futures_order(
    position: FuturesPositionState | None,
    account: FuturesAccountState,
    request: FuturesOrderRequest,
    terms: FuturesContractTerms,
    quote: FuturesQuote,
    fx: FxQuote,
    *,
    now: datetime,
    fx_max_age_seconds: Decimal,
    quote_max_age_seconds: Decimal,
) -> FuturesFillResult:
    """Simulate one IOC order against the stored book; return all deltas.

    Raises ``FuturesExecutionError`` for every refusal; nothing is booked by
    this function.
    """
    _require_aware(now, code="invalid_clock", name="now")
    _validate_terms(terms)

    # Identity and instrument consistency.
    if request.symbol != terms.internal_symbol:
        raise FuturesExecutionError("symbol_mismatch", "Request symbol differs from the contract terms")
    if request.agent_id != account.agent_id:
        raise FuturesExecutionError("agent_mismatch", "Request and account belong to different agents")
    if quote.instrument_id != terms.instrument_id:
        raise FuturesExecutionError("quote_instrument_mismatch", "Quote is for another instrument")
    flat = position is None or position.contracts == ZERO
    if position is not None:
        if position.agent_id != account.agent_id:
            raise FuturesExecutionError("agent_mismatch", "Position belongs to another agent")
        if position.instrument_id != terms.instrument_id or position.symbol != terms.internal_symbol:
            raise FuturesExecutionError(
                "position_instrument_mismatch", "Position is for another instrument",
            )
        if position.contracts < ZERO:
            raise FuturesExecutionError("negative_contracts", "Position contracts cannot be negative")
    for name in ("cash_usd", "reserved_margin_usd", "deficit_usd"):
        value = getattr(account, name)
        if not value.is_finite() or value < ZERO:
            raise FuturesExecutionError("account_state_invalid", f"Account {name} is invalid")
    if account.reserved_margin_usd > account.cash_usd:
        raise FuturesExecutionError("account_state_invalid", "Reserved margin exceeds cash")

    effect = request.effect
    adds = effect in ADDING_EFFECTS
    order_side = order_side_for(request.side, effect)
    buys = order_side.value == "BUY"

    # Intent: OPEN needs flat, no reversal, REDUCE <= position, CLOSE full.
    try:
        before_state = PositionState(
            MarketType.FUTURES,
            None if flat else position.side,  # type: ignore[union-attr]
            ZERO if flat else position.contracts,  # type: ignore[union-attr]
        )
        after_state = validate_intent(
            before_state,
            OrderIntent(MarketType.FUTURES, request.side, effect, request.contracts),
        )
    except TradingModelError as exc:
        raise FuturesExecutionError(exc.code, str(exc)) from None
    validate_contracts(terms, request.contracts, adds_exposure=adds)
    if (
        effect is PositionEffect.REDUCE
        and ZERO < after_state.quantity < terms.min_size
    ):
        raise FuturesExecutionError(
            "reduce_leaves_below_min_size",
            "A REDUCE that leaves less than the minimum size must be a CLOSE",
        )

    if request.liquidation and (effect is not PositionEffect.CLOSE):
        raise FuturesExecutionError("liquidation_requires_close", "A liquidation is a full CLOSE")
    if request.liquidity != LIQUIDITY_TAKER:
        # Every order is an IOC that takes liquidity from the stored book;
        # the maker fee would understate its cost. Maker is reserved for a
        # later resting order type.
        raise FuturesExecutionError(
            "maker_not_supported", "IOC orders are always taker in model v1",
        )
    if not ZERO < request.max_book_participation <= ONE:
        raise FuturesExecutionError("invalid_participation", "max_book_participation must be in (0, 1]")
    if not request.extra_slippage_bps.is_finite() or request.extra_slippage_bps < ZERO:
        raise FuturesExecutionError("invalid_slippage", "extra_slippage_bps must be >= 0")

    tier_after: MarginTier | None = None
    if adds:
        if terms.funding_model not in FUNDING_MODELS_FOR_EXECUTION:
            raise FuturesExecutionError(
                "funding_model_unknown", "Funding model is not verified; no new exposure",
            )
        if account.deficit_usd > ZERO:
            raise FuturesExecutionError("insolvent", "Account has an unpaid futures deficit")
        if position is not None and position.liquidation_pending:
            raise FuturesExecutionError("liquidation_pending", "Position is being liquidated")
        tier_after = tier_for(terms, after_state.quantity)
        _check_leverage(terms, request.leverage, tier_after)
        if effect is PositionEffect.INCREASE and request.leverage != position.leverage:  # type: ignore[union-attr]
            raise FuturesExecutionError(
                "leverage_change_not_supported",
                "INCREASE must use the open position's leverage",
            )

    # FX first: no valid FX, no fill.
    _validate_fx(
        fx,
        settle_currency=terms.settle_currency,
        now=now,
        max_age_seconds=fx_max_age_seconds,
    )

    # Market data: quote and book always fresh; adds also need a fresh mark.
    mid = _validate_quote_prices(quote)
    quote_age = _check_fresh(
        quote.quote_observed_at, now=now, max_age_seconds=quote_max_age_seconds, name="quote",
    )
    book_age = _check_fresh(
        quote.book_observed_at, now=now, max_age_seconds=quote_max_age_seconds, name="order book",
    )
    mark_fresh = True
    try:
        mark_age: Decimal | None = _check_fresh(
            quote.mark_observed_at,
            now=now,
            max_age_seconds=quote_max_age_seconds,
            name="mark price",
        )
    except FuturesExecutionError:
        if adds:
            raise
        mark_fresh, mark_age = False, None
    bids, asks = _sorted_book(quote)

    filled, consumed, vwap = simulate_book_fill(
        asks if buys else bids,
        request.contracts,
        lot_size=terms.lot_size,
        max_participation=request.max_book_participation,
    )
    if filled <= ZERO:
        raise FuturesExecutionError("no_liquidity", "The stored book cannot fill a single lot")

    slip = request.extra_slippage_bps / BPS
    raw_price = vwap * (ONE + slip) if buys else vwap * (ONE - slip)
    fill_price = _round_to_tick(terms, raw_price, buys=buys)
    if fill_price <= ZERO:
        raise FuturesExecutionError("no_liquidity", "Fill price rounds to zero")

    base_filled = base_quantity(terms, filled)
    notional_settle = fill_price * base_filled
    settle = terms.settle_currency
    notional_usd, notional_fx = fx_debit_to_usd(
        notional_settle, fx, settle_currency=settle, now=now, max_age_seconds=fx_max_age_seconds,
    )
    fee_bps, fee_settle = fee_settle_for(terms, notional_settle, liquidity=request.liquidity)
    fee_usd, fee_fx = _fee_to_usd(
        fee_settle, fx, settle_currency=settle, now=now, max_age_seconds=fx_max_age_seconds,
    )
    slippage_cost_usd, _ = fx_debit_to_usd(
        abs(fill_price - mid) * base_filled,
        fx,
        settle_currency=settle,
        now=now,
        max_age_seconds=fx_max_age_seconds,
    )

    audit: dict[str, Any] = {
        "engine_version": ENGINE_VERSION,
        "now": now,
        "request": {
            "agent_id": str(request.agent_id),
            "symbol": request.symbol,
            "side": request.side,
            "effect": effect,
            "order_side": order_side,
            "contracts": request.contracts,
            "leverage": request.leverage,
            "max_book_participation": request.max_book_participation,
            "extra_slippage_bps": request.extra_slippage_bps,
            "liquidity": request.liquidity,
            "liquidation": request.liquidation,
        },
        "terms": {
            "instrument_id": terms.instrument_id,
            "metadata_fingerprint": terms.metadata_fingerprint,
            "contract_value": terms.contract_value,
            "contract_multiplier": terms.contract_multiplier,
            "price_currency": terms.price_currency,
            "settle_currency": settle,
            "tick_size": terms.tick_size,
            "lot_size": terms.lot_size,
            "min_size": terms.min_size,
            "max_leverage": terms.max_leverage,
            "maker_fee_bps": terms.maker_fee_bps,
            "taker_fee_bps": terms.taker_fee_bps,
            "funding_model": terms.funding_model,
            "fee_group_id": terms.fee_group_id,
        },
        "market": {
            "bid": quote.bid,
            "ask": quote.ask,
            "mid": mid,
            "mark": quote.mark,
            "quote_observed_at": quote.quote_observed_at,
            "book_observed_at": quote.book_observed_at,
            "mark_observed_at": quote.mark_observed_at,
            "quote_age_seconds": quote_age,
            "book_age_seconds": book_age,
            "mark_age_seconds": mark_age,
            "mark_fresh": mark_fresh,
            "quote_max_age_seconds": quote_max_age_seconds,
        },
        "fx": {
            "currency": fx.currency,
            "bid": fx.bid,
            "ask": fx.ask,
            "observed_at": fx.observed_at,
            "source": fx.source,
            "max_age_seconds": fx_max_age_seconds,
        },
        "fill": {
            "filled_contracts": filled,
            "levels": [[level.price, level.contracts] for level in consumed],
            "vwap": vwap,
            "price_before_tick": raw_price,
            "fill_price": fill_price,
            "base_filled": base_filled,
            "notional_settle": notional_settle,
            "notional_usd": notional_usd,
            "fee_bps": fee_bps,
            "fee_settle": fee_settle,
            "fee_usd": fee_usd,
            "slippage_cost_usd": slippage_cost_usd,
        },
        "account_before": {
            "cash_usd": account.cash_usd,
            "reserved_margin_usd": account.reserved_margin_usd,
            "deficit_usd": account.deficit_usd,
            "available_usd": account.available_usd,
        },
    }

    margin_reserved = ZERO
    margin_released = ZERO
    realized_settle = ZERO
    realized_usd = ZERO
    pnl_fx: FxConversion | None = None
    deficit_delta = ZERO

    if adds:
        assert tier_after is not None
        imr = max(ONE / request.leverage, tier_after.initial_margin_rate or ZERO)
        margin_reserved = _q(notional_usd * imr, USD_QUANTUM, ROUND_CEILING)
        required = margin_reserved + fee_usd
        audit["margin"] = {
            "tier_min_contracts": tier_after.min_contracts,
            "tier_max_contracts": tier_after.max_contracts,
            "tier_initial_margin_rate": tier_after.initial_margin_rate,
            "tier_max_leverage": tier_after.max_leverage,
            "initial_margin_rate": imr,
            "margin_add_usd": margin_reserved,
            "required_usd": required,
        }
        if account.available_usd < required:
            raise FuturesExecutionError(
                "insufficient_margin",
                f"Available {account.available_usd} USD < margin {margin_reserved} + fee {fee_usd}",
            )
        cash_delta = -fee_usd
        account_after = FuturesAccountState(
            agent_id=account.agent_id,
            cash_usd=account.cash_usd + cash_delta,
            reserved_margin_usd=account.reserved_margin_usd + margin_reserved,
            deficit_usd=account.deficit_usd,
        )
        if flat:
            position_after = FuturesPositionState(
                agent_id=request.agent_id,
                symbol=terms.internal_symbol,
                instrument_id=terms.instrument_id,
                side=request.side,
                contracts=filled,
                entry_price=fill_price,
                leverage=request.leverage,
                margin_usd=margin_reserved,
                fees_paid_usd=fee_usd,
                # Funding anchor: no period before the open is ever charged.
                last_funding_at=now,
            )
        else:
            assert position is not None
            total = position.contracts + filled
            entry = _q(
                (position.entry_price * position.contracts + fill_price * filled) / total,
                PRICE_QUANTUM,
                ROUND_CEILING if request.side is PositionSide.LONG else ROUND_FLOOR,
            )
            position_after = replace(
                position,
                contracts=total,
                entry_price=entry,
                margin_usd=position.margin_usd + margin_reserved,
                fees_paid_usd=position.fees_paid_usd + fee_usd,
            )
    else:
        assert position is not None
        fraction = filled / position.contracts
        realized_settle = _q(
            _sign(position.side) * (fill_price - position.entry_price) * base_filled,
            SETTLE_QUANTUM,
            ROUND_FLOOR,
        )
        realized_usd, pnl_fx = fx_to_usd(
            realized_settle, fx, settle_currency=settle, now=now, max_age_seconds=fx_max_age_seconds,
        )
        net_usd = realized_usd - fee_usd
        margin_total = position.margin_usd
        margin_release = (
            margin_total
            if filled == position.contracts
            else _q(margin_total * fraction, USD_QUANTUM, ROUND_FLOOR)
        )
        loss = -net_usd if net_usd < ZERO else ZERO
        extra_taken = min(max(loss - margin_release, ZERO), margin_total - margin_release)
        cash_delta = max(net_usd, -margin_total)
        deficit_delta = max(ZERO, loss - margin_total)
        margin_released = margin_release + extra_taken
        account_after = FuturesAccountState(
            agent_id=account.agent_id,
            cash_usd=account.cash_usd + cash_delta,
            reserved_margin_usd=account.reserved_margin_usd - margin_released,
            deficit_usd=account.deficit_usd + deficit_delta,
        )
        audit["close"] = {
            "fraction": fraction,
            "entry_price": position.entry_price,
            "realized_pnl_settle": realized_settle,
            "realized_pnl_usd": realized_usd,
            "net_usd": net_usd,
            "margin_total_usd": margin_total,
            "margin_release_usd": margin_release,
            "extra_margin_taken_usd": extra_taken,
            "deficit_delta_usd": deficit_delta,
        }
        remaining = position.contracts - filled
        if remaining == ZERO:
            position_after = None
        else:
            position_after = replace(
                position,
                contracts=remaining,
                margin_usd=margin_total - margin_released,
                realized_pnl_usd=position.realized_pnl_usd + realized_usd,
                fees_paid_usd=position.fees_paid_usd + fee_usd,
                liquidation_pending=(
                    True if request.liquidation else position.liquidation_pending
                ),
            )

    if account_after.cash_usd < ZERO or account_after.reserved_margin_usd < ZERO:
        raise FuturesExecutionError("account_state_invalid", "Order would make cash or reserve negative")
    if account_after.reserved_margin_usd > account_after.cash_usd:
        raise FuturesExecutionError("account_state_invalid", "Reserved margin would exceed cash")

    liquidation_price_after: Decimal | None = None
    maintenance_after: Decimal | None = None
    if position_after is not None:
        liquidation_price_after = estimated_liquidation_price(
            position_after, terms, fx, now=now, fx_max_age_seconds=fx_max_age_seconds,
        )
        if mark_fresh:
            maintenance_after = maintenance_margin_usd(
                position_after, terms, quote.mark, fx, now=now,
                fx_max_age_seconds=fx_max_age_seconds,
            )
    audit["result"] = {
        "cash_delta_usd": cash_delta,
        "margin_reserved_usd": margin_reserved,
        "margin_released_usd": margin_released,
        "deficit_delta_usd": deficit_delta,
        "account_after": {
            "cash_usd": account_after.cash_usd,
            "reserved_margin_usd": account_after.reserved_margin_usd,
            "deficit_usd": account_after.deficit_usd,
        },
        "position_after_contracts": position_after.contracts if position_after else ZERO,
        "position_after_entry_price": position_after.entry_price if position_after else None,
        "position_after_margin_usd": position_after.margin_usd if position_after else None,
        "liquidation_price_after": liquidation_price_after,
        "maintenance_margin_after_usd": maintenance_after,
        "partial": filled < request.contracts,
    }

    return FuturesFillResult(
        request=request,
        order_side=order_side,
        requested_contracts=request.contracts,
        filled_contracts=filled,
        avg_fill_price=fill_price,
        reference_mid=mid,
        levels=consumed,
        notional_settle=notional_settle,
        notional_usd=notional_usd,
        fee_bps=fee_bps,
        fee_settle=fee_settle,
        fee_usd=fee_usd,
        realized_pnl_settle=realized_settle,
        realized_pnl_usd=realized_usd,
        slippage_cost_usd=slippage_cost_usd,
        margin_reserved_usd=margin_reserved,
        margin_released_usd=margin_released,
        cash_delta_usd=cash_delta,
        deficit_delta_usd=deficit_delta,
        pnl_fx=pnl_fx,
        fee_fx=fee_fx,
        notional_fx=notional_fx,
        position_before=position,
        position_after=position_after,
        account_before=account,
        account_after=account_after,
        liquidation_price_after=liquidation_price_after,
        maintenance_margin_after_usd=maintenance_after,
        audit=_s(audit),
    )


# Funding --------------------------------------------------------------------


def due_funding_times(
    since: datetime,
    now: datetime,
    *,
    interval_hours: int = 8,
) -> list[datetime]:
    """UTC-aligned funding times strictly after ``since`` and <= ``now``.

    With the default 8 h interval these are 00:00, 08:00 and 16:00 UTC.
    """
    _require_aware(since, code="invalid_clock", name="since")
    _require_aware(now, code="invalid_clock", name="now")
    if not isinstance(interval_hours, int) or not 1 <= interval_hours <= 24 or 24 % interval_hours:
        raise FuturesExecutionError(
            "invalid_funding_interval", "Funding interval must divide 24 hours",
        )
    step = timedelta(hours=interval_hours)
    anchor = since.astimezone(timezone.utc)
    end = now.astimezone(timezone.utc)
    day = anchor.replace(hour=0, minute=0, second=0, microsecond=0)
    current = day + timedelta(hours=(anchor.hour // interval_hours) * interval_hours)
    while current <= anchor:
        current += step
    times: list[datetime] = []
    while current <= end:
        times.append(current)
        current += step
    return times


def funding_payment(
    position: FuturesPositionState,
    account: FuturesAccountState,
    terms: FuturesContractTerms,
    *,
    funding_time: datetime,
    funding_rate: Decimal,
    mark: Decimal,
    mark_observed_at: datetime,
    fx: FxQuote,
    now: datetime,
    fx_max_age_seconds: Decimal,
    mark_max_distance_seconds: Decimal = DEFAULT_FUNDING_MARK_MAX_DISTANCE_SECONDS,
) -> FundingPayment:
    """One funding period for one position (positive rate: LONG pays).

    ``amount_settle = −r × mark × base`` for LONG and ``+r × mark × base``
    for SHORT. Paid funding leaves the isolated margin (cash and reserved
    fall together); anything beyond the margin is deficit. Received funding
    is added to the margin (cash and reserved rise together).
    """
    _require_aware(now, code="invalid_clock", name="now")
    _require_aware(funding_time, code="invalid_clock", name="funding_time")
    if terms.funding_model == "none":
        raise FuturesExecutionError(
            "funding_not_applicable", "Instrument is verified to have no funding",
        )
    if terms.funding_model != "periodic":
        raise FuturesExecutionError("funding_model_unknown", "Funding model is not verified")
    if position.instrument_id != terms.instrument_id or position.symbol != terms.internal_symbol:
        raise FuturesExecutionError("position_instrument_mismatch", "Position is for another instrument")
    if position.agent_id != account.agent_id:
        raise FuturesExecutionError("agent_mismatch", "Position and account belong to different agents")
    if position.contracts <= ZERO:
        raise FuturesExecutionError("no_open_position", "Funding needs an open position")
    if position.last_funding_at is not None and funding_time <= position.last_funding_at:
        raise FuturesExecutionError(
            "funding_already_applied",
            f"Funding time {funding_time.isoformat()} is not after "
            f"{position.last_funding_at.isoformat()}",
        )
    if funding_time > now:
        raise FuturesExecutionError("funding_time_in_future", "Funding time is after now")
    if not isinstance(funding_rate, Decimal) or not funding_rate.is_finite():
        raise FuturesExecutionError("invalid_funding_rate", "Funding rate must be a finite Decimal")
    _finite_positive(mark, code="invalid_quote", name="mark")
    _require_aware(mark_observed_at, code="market_data_missing", name="mark_observed_at")
    if _age_seconds(now, mark_observed_at) < -MAX_CLOCK_SKEW_SECONDS:
        raise FuturesExecutionError("market_data_from_future", "Funding mark is from the future")
    distance = abs(_age_seconds(funding_time, mark_observed_at))
    if distance > mark_max_distance_seconds:
        raise FuturesExecutionError(
            "funding_mark_not_at_funding_time",
            f"Mark observed {distance}s from the funding time (max {mark_max_distance_seconds}s)",
        )

    notional_settle = mark * base_quantity(terms, position.contracts)
    amount_settle = _q(
        -_sign(position.side) * funding_rate * notional_settle,
        SETTLE_QUANTUM,
        ROUND_FLOOR,
    )
    amount_usd, conversion = fx_to_usd(
        amount_settle,
        fx,
        settle_currency=terms.settle_currency,
        now=now,
        max_age_seconds=fx_max_age_seconds,
    )
    margin_before = position.margin_usd
    if amount_usd >= ZERO:
        moved = amount_usd
        deficit_delta = ZERO
    else:
        paid = -amount_usd
        taken = min(paid, margin_before)
        moved = -taken
        deficit_delta = paid - taken
    margin_after = margin_before + moved
    position_after = replace(
        position,
        margin_usd=margin_after,
        funding_net_usd=position.funding_net_usd + amount_usd,
        last_funding_at=funding_time,
    )
    account_after = FuturesAccountState(
        agent_id=account.agent_id,
        cash_usd=account.cash_usd + moved,
        reserved_margin_usd=account.reserved_margin_usd + moved,
        deficit_usd=account.deficit_usd + deficit_delta,
    )
    if account_after.reserved_margin_usd < ZERO or account_after.cash_usd < ZERO:
        raise FuturesExecutionError("account_state_invalid", "Funding would make cash or reserve negative")
    return FundingPayment(
        funding_time=funding_time,
        funding_rate=funding_rate,
        contracts=position.contracts,
        mark_price=mark,
        notional_settle=notional_settle,
        amount_settle=amount_settle,
        amount_usd=amount_usd,
        fx=conversion,
        margin_before_usd=margin_before,
        margin_after_usd=margin_after,
        deficit_delta_usd=deficit_delta,
        position_after=position_after,
        account_after=account_after,
    )


# Liquidation ----------------------------------------------------------------


def simulate_liquidation(
    position: FuturesPositionState,
    account: FuturesAccountState,
    terms: FuturesContractTerms,
    quote: FuturesQuote,
    fx: FxQuote,
    *,
    now: datetime,
    fx_max_age_seconds: Decimal,
    mark_max_age_seconds: Decimal,
    quote_max_age_seconds: Decimal,
    max_book_participation: Decimal = Decimal("1"),
) -> FuturesFillResult | None:
    """PAPER liquidation step (model v1), or None when not liquidatable.

    The trigger (equity <= maintenance) is evaluated on a fresh mark; a
    stale mark raises instead of liquidating. A position already marked
    ``liquidation_pending`` continues without re-checking the trigger. The
    whole position is closed with a taker IOC against the stored book; a
    thin book closes part of it and leaves ``liquidation_pending`` true.
    """
    health: MarginHealth | None = None
    if not position.liquidation_pending:
        health = margin_health(
            position,
            terms,
            quote,
            fx,
            now=now,
            fx_max_age_seconds=fx_max_age_seconds,
            mark_max_age_seconds=mark_max_age_seconds,
        )
        if not health.liquidatable:
            return None
    request = FuturesOrderRequest(
        agent_id=position.agent_id,
        symbol=position.symbol,
        side=position.side,
        effect=PositionEffect.CLOSE,
        contracts=position.contracts,
        leverage=position.leverage,
        max_book_participation=max_book_participation,
        extra_slippage_bps=ZERO,
        liquidity=LIQUIDITY_TAKER,
        liquidation=True,
    )
    result = simulate_futures_order(
        position,
        account,
        request,
        terms,
        quote,
        fx,
        now=now,
        fx_max_age_seconds=fx_max_age_seconds,
        quote_max_age_seconds=quote_max_age_seconds,
    )
    audit = dict(result.audit)
    audit["liquidation"] = _s({
        "model_version": LIQUIDATION_MODEL_VERSION,
        "continued_pending": position.liquidation_pending,
        "trigger_mark": health.mark_price if health else None,
        "trigger_equity_usd": health.equity_usd if health else None,
        "trigger_maintenance_usd": health.maintenance_margin_usd if health else None,
        "trigger_unrealized_usd": health.unrealized_pnl_usd if health else None,
        "estimated_liquidation_price": health.liquidation_price if health else None,
    })
    return replace(result, audit=audit)


__all__ = [
    "DEFAULT_FUNDING_MARK_MAX_DISTANCE_SECONDS",
    "FUNDING_MODEL_VERSION",
    "LIQUIDITY_MAKER",
    "LIQUIDITY_TAKER",
    "MAX_CLOCK_SKEW_SECONDS",
    "REDUCE_TOLERATED_BLOCKERS",
    "SETTLE_QUANTUM",
    "USD_QUANTUM",
    "base_quantity",
    "build_contract_terms",
    "due_funding_times",
    "estimated_liquidation_price",
    "fee_settle_for",
    "funding_payment",
    "fx_debit_to_usd",
    "fx_to_usd",
    "maintenance_margin_usd",
    "margin_health",
    "simulate_book_fill",
    "simulate_futures_order",
    "simulate_liquidation",
    "tier_for",
    "validate_contracts",
]
