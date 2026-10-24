"""Pure model of the futures PAPER execution engine (phase C).

docs/okx-futures-long-short.md, "Futures PAPER execution (phase C)".

Everything here is deterministic: no I/O, no database, no settings import at
module level and no clock reads (``now`` is always a parameter). The engine
locks the agent's state, calls ``build_execution_plan`` with that locked
state and the market inputs, and hands the resulting ``ExecutionPlan`` to the
repository, which applies it in the same transaction.

Model rules (summary; the documentation is the contract):

* Prices stay in the instrument's price currency; PnL, fees, funding and
  margin are computed in the settle currency and converted to the USD PAPER
  ledger with explicit, timestamped ``FxQuote``s. Identity only for the same
  currency code (USD is not USDC). A signed amount converts conservatively:
  a gain at the bid, a cost at the ask.
* Fills walk the order book (asks for a BUY, bids for a SELL) without
  assuming liquidity beyond its depth; each level is one slice, adjusted
  against the trader by the slippage and rounded to the tick against the
  trader; slices are floored to lot multiples. A risk-reducing order may
  fall back to the mark price with its own slippage when the book and the
  quote are stale. No price is ever invented.
* Every USD amount is quantized to 8 decimals against the trader: cash
  effects round down (a gain smaller, a loss larger), reserved margin rounds
  up, released margin rounds down and never exceeds what the position owns.
* Fees are required for every fill, risk-reducing ones included: the model
  never invents a fee rate (``FEES_UNVERIFIED``).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_CEILING, ROUND_DOWN, ROUND_FLOOR, Decimal
from typing import Any, Iterable, Mapping, NamedTuple, Sequence

from app.domain.trading import (
    ADDING_EFFECTS,
    MarketType,
    OrderIntent,
    OrderSide,
    PositionEffect,
    PositionSide,
    PositionState,
    TradingModelError,
    order_side_for,
    validate_intent,
)
from app.services.futures_paper_types import (
    ExecutionPlan,
    FeeSchedule,
    FillSlice,
    FuturesAccountState,
    FuturesExecutionError,
    FuturesMarketInputs,
    FuturesOrderRequest,
    FuturesPositionState,
    FxQuote,
    LedgerEntryPlan,
    LedgerEntryType,
    LiquidityRole,
    OrderOrigin,
    OrderType,
    PositionAfter,
    RejectCode,
)
from app.services.market_data.okx_futures import (
    FundingModel,
    FuturesInstrumentSpec,
    OKXFuturesError,
    PositionTier,
    assess_market_quality,
    base_quantity_for_contracts,
    maintenance_margin_rate_for,
    round_price_to_tick,
)
from app.services.market_data.paper_usdc_fx import USDCUSDQuote
from app.services.trading_permissions import FUTURES_LEVERAGE_HARD_CAP

MODEL_VERSION = "futures-paper-model-v1"
ZERO = Decimal("0")
ONE = Decimal("1")
BPS = Decimal("10000")
USD_QUANTUM = Decimal("0.00000001")
NATIVE_QUANTUM = Decimal("0.000000000001")
MAX_CLOCK_SKEW_SECONDS = Decimal("5")
USD = "USD"


# Parameters ----------------------------------------------------------------


@dataclass(frozen=True)
class FuturesExecutionParams:
    slippage_bps: Decimal = Decimal("5")
    reduce_fallback_slippage_bps: Decimal = Decimal("25")
    reduce_fallback_max_age_seconds: Decimal = Decimal("120")
    fx_max_age_seconds: Decimal = Decimal("30")
    funding_mark_max_gap_seconds: Decimal = Decimal("300")
    liquidation_fee_rate: Decimal = ZERO
    allow_top_of_book_fill: bool = True
    max_market_age_seconds: Decimal = Decimal("10")
    verified_settle_currencies: frozenset[str] = frozenset()

    @classmethod
    def from_settings(cls, settings: Any) -> "FuturesExecutionParams":
        defaults = cls()

        def dec(name: str, default: Decimal) -> Decimal:
            value = getattr(settings, name, None)
            return default if value is None else Decimal(str(value))

        allow = getattr(settings, "paper_futures_allow_top_of_book_fill", None)
        currencies = getattr(
            settings, "okx_futures_verified_settle_currency_set", None,
        )
        return cls(
            slippage_bps=dec("paper_futures_slippage_bps", defaults.slippage_bps),
            reduce_fallback_slippage_bps=dec(
                "paper_futures_reduce_fallback_slippage_bps",
                defaults.reduce_fallback_slippage_bps,
            ),
            reduce_fallback_max_age_seconds=dec(
                "paper_futures_reduce_fallback_max_age_seconds",
                defaults.reduce_fallback_max_age_seconds,
            ),
            fx_max_age_seconds=dec(
                "paper_futures_fx_max_age_seconds", defaults.fx_max_age_seconds,
            ),
            funding_mark_max_gap_seconds=dec(
                "paper_futures_funding_mark_max_gap_seconds",
                defaults.funding_mark_max_gap_seconds,
            ),
            liquidation_fee_rate=dec(
                "paper_futures_liquidation_fee_rate",
                defaults.liquidation_fee_rate,
            ),
            allow_top_of_book_fill=(
                defaults.allow_top_of_book_fill if allow is None else bool(allow)
            ),
            max_market_age_seconds=dec(
                "okx_futures_max_market_age_seconds",
                defaults.max_market_age_seconds,
            ),
            verified_settle_currencies=frozenset(
                str(item).strip().upper() for item in (currencies or ())
            ),
        )


def fees_from_settings(settings: Any) -> FeeSchedule | None:
    """Operator-verified fee rates, or None (unverified) when either is unset."""
    maker = getattr(settings, "paper_futures_maker_fee_rate", None)
    taker = getattr(settings, "paper_futures_taker_fee_rate", None)
    if maker is None or taker is None:
        return None
    return FeeSchedule(
        maker_rate=Decimal(str(maker)),
        taker_rate=Decimal(str(taker)),
        source="settings:paper_futures_fee_rates",
    )


# Small helpers -------------------------------------------------------------


def _fail(code: RejectCode, message: str = "") -> FuturesExecutionError:
    return FuturesExecutionError(code.value, message or code.value)


def _ccy(value: str | None) -> str:
    return str(value or "").strip().upper()


def _age(now: datetime, at: datetime | None) -> Decimal | None:
    if at is None:
        return None
    return Decimal(str((now - at).total_seconds()))


def _fresh(now: datetime, at: datetime | None, max_age: Decimal) -> bool:
    age = _age(now, at)
    return age is not None and -MAX_CLOCK_SKEW_SECONDS <= age <= max_age


def _cash(value: Decimal) -> Decimal:
    """A signed cash effect in USD, rounded against the trader."""
    return value.quantize(USD_QUANTUM, rounding=ROUND_FLOOR)


def _cost(value: Decimal) -> Decimal:
    """A non-negative USD cost/requirement, rounded up."""
    return value.quantize(USD_QUANTUM, rounding=ROUND_CEILING)


def _native(value: Decimal) -> Decimal:
    return value.quantize(NATIVE_QUANTUM, rounding=ROUND_FLOOR)


def _s(value: Any) -> Any:
    """JSON-safe audit value."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _side(value: Any) -> PositionSide:
    return PositionSide(value)


# FX ------------------------------------------------------------------------


def identity_fx(currency: str, at: datetime) -> FxQuote:
    """The only identity quote: the same currency code on both sides."""
    code = _ccy(currency)
    if not code:
        raise _fail(RejectCode.FX_MISSING, "identity FX needs a currency")
    return FxQuote(code, code, ONE, ONE, at, "identity")


def fx_quotes_from_usdc_usd(
    quote: USDCUSDQuote,
) -> dict[tuple[str, str], FxQuote]:
    """USDC->USD (bid/ask) and the inverse USD->USDC (1/ask, 1/bid)."""
    return {
        ("USDC", USD): FxQuote(
            "USDC", USD, quote.bid, quote.ask, quote.observed_at, quote.source,
        ),
        (USD, "USDC"): FxQuote(
            USD, "USDC", ONE / quote.ask, ONE / quote.bid,
            quote.observed_at, quote.source,
        ),
    }


def _fx_record(
    quote: FxQuote | None,
    *,
    base: str,
    quote_ccy: str,
    direction: str,
    rate: Decimal,
) -> dict[str, Any]:
    if quote is None:
        return {
            "base": base, "quote": quote_ccy, "direction": direction,
            "rate": str(rate), "bid": "1", "ask": "1",
            "observed_at": None, "source": "identity",
        }
    return {
        "base": quote.base_currency,
        "quote": quote.quote_currency,
        "direction": direction,
        "rate": str(rate),
        "bid": str(quote.bid),
        "ask": str(quote.ask),
        "observed_at": quote.observed_at.isoformat(),
        "source": quote.source,
    }


def _lookup_fx(
    fx_map: Mapping[tuple[str, str], FxQuote],
    base: str,
    quote_ccy: str,
    *,
    now: datetime,
    max_age_seconds: Decimal,
) -> FxQuote | None:
    quote = fx_map.get((base, quote_ccy))
    if quote is None:
        return None
    if (
        _ccy(quote.base_currency) != base
        or _ccy(quote.quote_currency) != quote_ccy
        or quote.bid <= ZERO
        or quote.ask < quote.bid
    ):
        raise _fail(
            RejectCode.FX_MISSING, f"invalid FX quote {base}/{quote_ccy}",
        )
    if not _fresh(now, quote.observed_at, Decimal(max_age_seconds)):
        raise _fail(
            RejectCode.FX_STALE,
            f"FX {base}/{quote_ccy} older than {max_age_seconds}s",
        )
    return quote


def convert_amount(
    amount: Decimal,
    from_currency: str,
    to_currency: str,
    fx_map: Mapping[tuple[str, str], FxQuote],
    *,
    now: datetime,
    max_age_seconds: Decimal,
) -> tuple[Decimal, dict[str, Any]]:
    """Convert a signed amount, conservatively (gain at bid, cost at ask).

    Direct pair ``(from, to)``: amount >= 0 -> amount*bid, < 0 -> amount*ask.
    Reverse pair ``(to, from)``: amount >= 0 -> amount/ask, < 0 -> amount/bid.
    Identity only for the same currency code.
    """
    src, dst = _ccy(from_currency), _ccy(to_currency)
    if not src or not dst:
        raise _fail(RejectCode.FX_MISSING, "currency missing")
    if src == dst:
        return amount, _fx_record(
            None, base=src, quote_ccy=dst, direction="identity", rate=ONE,
        )
    direct = _lookup_fx(
        fx_map, src, dst, now=now, max_age_seconds=max_age_seconds,
    )
    if direct is not None:
        rate = direct.bid if amount >= ZERO else direct.ask
        return amount * rate, _fx_record(
            direct, base=src, quote_ccy=dst, direction="direct", rate=rate,
        )
    reverse = _lookup_fx(
        fx_map, dst, src, now=now, max_age_seconds=max_age_seconds,
    )
    if reverse is not None:
        rate = reverse.ask if amount >= ZERO else reverse.bid
        return amount / rate, _fx_record(
            reverse, base=dst, quote_ccy=src, direction="reverse", rate=rate,
        )
    raise _fail(RejectCode.FX_MISSING, f"no FX quote for {src}->{dst}")


def convert_price(
    price: Decimal,
    from_currency: str,
    to_currency: str,
    fx_map: Mapping[tuple[str, str], FxQuote],
    *,
    now: datetime,
    max_age_seconds: Decimal,
) -> tuple[Decimal, dict[str, Any]]:
    """Convert a price (informational valuation) at the FX mid."""
    src, dst = _ccy(from_currency), _ccy(to_currency)
    if not src or not dst:
        raise _fail(RejectCode.FX_MISSING, "currency missing")
    if src == dst:
        return price, _fx_record(
            None, base=src, quote_ccy=dst, direction="identity", rate=ONE,
        )
    direct = _lookup_fx(
        fx_map, src, dst, now=now, max_age_seconds=max_age_seconds,
    )
    if direct is not None:
        mid = (direct.bid + direct.ask) / 2
        return price * mid, _fx_record(
            direct, base=src, quote_ccy=dst, direction="direct_mid", rate=mid,
        )
    reverse = _lookup_fx(
        fx_map, dst, src, now=now, max_age_seconds=max_age_seconds,
    )
    if reverse is not None:
        mid = (reverse.bid + reverse.ask) / 2
        return price / mid, _fx_record(
            reverse, base=dst, quote_ccy=src, direction="reverse_mid", rate=mid,
        )
    raise _fail(RejectCode.FX_MISSING, f"no FX quote for {src}->{dst}")


class _Converter:
    """price currency -> settle currency -> USD, sign-aware, with audit."""

    def __init__(
        self,
        *,
        price_currency: str,
        settle_currency: str,
        fx_map: Mapping[tuple[str, str], FxQuote],
        now: datetime,
        max_age_seconds: Decimal,
    ) -> None:
        self.price_currency = _ccy(price_currency)
        self.settle_currency = _ccy(settle_currency)
        self.fx_map = fx_map
        self.now = now
        self.max_age = Decimal(max_age_seconds)
        self.records: dict[str, dict[str, Any]] = {}

    def _remember(self, key: str, record: dict[str, Any]) -> dict[str, Any]:
        self.records.setdefault(f"{key}:{record['direction']}", record)
        return record

    def price_to_settle(self, amount: Decimal) -> tuple[Decimal, dict[str, Any]]:
        value, record = convert_amount(
            amount, self.price_currency, self.settle_currency, self.fx_map,
            now=self.now, max_age_seconds=self.max_age,
        )
        return value, self._remember("price_to_settle", record)

    def settle_to_usd(self, amount: Decimal) -> tuple[Decimal, dict[str, Any]]:
        value, record = convert_amount(
            amount, self.settle_currency, USD, self.fx_map,
            now=self.now, max_age_seconds=self.max_age,
        )
        return value, self._remember("settle_to_usd", record)

    def cash(self, amount_price: Decimal) -> tuple[Decimal, Decimal, dict[str, Any]]:
        """Signed cash effect: (settle, usd, fx) with usd rounded down."""
        settle, first = self.price_to_settle(amount_price)
        usd, second = self.settle_to_usd(settle)
        return settle, _cash(usd), {"price_to_settle": first, "settle_to_usd": second}

    def cost(self, amount_price: Decimal) -> tuple[Decimal, Decimal, dict[str, Any]]:
        """A non-negative cost/requirement converted at the ask, rounded up."""
        settle, usd, fx = self.cash(-amount_price)
        return -settle, _cost(-usd), fx

    def usd_to_price(self, amount_usd: Decimal) -> Decimal:
        """A positive USD cushion back into the price currency (conservative)."""
        settle, _ = convert_amount(
            amount_usd, USD, self.settle_currency, self.fx_map,
            now=self.now, max_age_seconds=self.max_age,
        )
        price, _ = convert_amount(
            settle, self.settle_currency, self.price_currency, self.fx_map,
            now=self.now, max_age_seconds=self.max_age,
        )
        return price

    def usd_to_settle(
        self, amount_usd: Decimal,
    ) -> tuple[Decimal, dict[str, Any]]:
        settle, record = convert_amount(
            amount_usd, USD, self.settle_currency, self.fx_map,
            now=self.now, max_age_seconds=self.max_age,
        )
        return settle, {"usd_to_settle": self._remember("usd_to_settle", record)}

    def price_usd(self, price: Decimal, *, buys: bool) -> Decimal:
        """A fill price in USD: a buy at the FX ask, a sell at the FX bid."""
        if self.price_currency == USD:
            return price
        signed = -price if buys else price
        try:
            value, _ = convert_amount(
                signed, self.price_currency, USD, self.fx_map,
                now=self.now, max_age_seconds=self.max_age,
            )
        except FuturesExecutionError as exc:
            if exc.code != RejectCode.FX_MISSING.value:
                raise
            settle, _ = self.price_to_settle(signed)
            value, _ = self.settle_to_usd(settle)
        return _native(abs(value))


# Contract sizing ----------------------------------------------------------


def _is_lot_multiple(spec: FuturesInstrumentSpec, contracts: Decimal) -> bool:
    ratio = contracts / spec.lot_size
    return ratio == ratio.to_integral_value()


def _floor_lot(spec: FuturesInstrumentSpec, contracts: Decimal) -> Decimal:
    if contracts <= ZERO:
        return ZERO
    lots = (contracts / spec.lot_size).to_integral_value(rounding=ROUND_DOWN)
    return lots * spec.lot_size


def validate_contracts(
    spec: FuturesInstrumentSpec,
    contracts: Decimal,
    effect: PositionEffect,
    position_contracts: Decimal,
    *,
    side: PositionSide | None = None,
    position_side: PositionSide | None = None,
) -> Decimal:
    """Validate an order size; return the resulting position contracts.

    Positive lot multiple (``LOT_SIZE``); adds at least ``minSz``
    (``BELOW_MIN_SIZE``); a reduce may leave any lot multiple. With ``side``
    the side/effect rules of ``app.domain.trading.validate_intent`` apply too
    (no implicit reversal, no reduce above the position, CLOSE is full);
    a violation is ``INVALID_INTENT`` naming the domain code.
    """
    effect = PositionEffect(effect)
    if contracts is None or not Decimal(contracts).is_finite() or contracts <= ZERO:
        raise _fail(RejectCode.INVALID_INTENT, "non_positive_quantity")
    if not _is_lot_multiple(spec, contracts):
        raise _fail(
            RejectCode.LOT_SIZE,
            f"{contracts} contracts is not a multiple of lotSz {spec.lot_size}",
        )
    if effect in ADDING_EFFECTS and contracts < spec.min_size:
        raise _fail(
            RejectCode.BELOW_MIN_SIZE,
            f"{contracts} contracts is below minSz {spec.min_size}",
        )
    if side is None:
        if effect in ADDING_EFFECTS:
            return position_contracts + contracts
        if contracts > position_contracts:
            raise _fail(RejectCode.INVALID_INTENT, "reduce_exceeds_position")
        return position_contracts - contracts
    try:
        result = validate_intent(
            PositionState(
                MarketType.FUTURES,
                position_side if position_contracts > ZERO else None,
                position_contracts,
            ),
            OrderIntent(MarketType.FUTURES, _side(side), effect, contracts),
        )
    except TradingModelError as exc:
        raise _fail(RejectCode.INVALID_INTENT, f"{exc.code}: {exc}") from exc
    return result.quantity


# Fill simulation ----------------------------------------------------------


class RawFill(NamedTuple):
    contracts: Decimal
    price_native: Decimal
    reference_price_native: Decimal
    liquidity_role: LiquidityRole
    source: str  # "order_book" | "top_of_book" | "mark_fallback"


def _adjust(
    spec: FuturesInstrumentSpec,
    price: Decimal,
    *,
    buys: bool,
    bps: Decimal,
    limit_price: Decimal | None,
) -> Decimal:
    factor = ONE + bps / BPS if buys else ONE - bps / BPS
    adjusted = round_price_to_tick(
        spec,
        price * factor,
        conservative_for=PositionSide.LONG,
        adds_exposure=buys,  # buys -> rounds up, sells -> rounds down
    )
    if limit_price is not None:
        # A limit IOC never fills worse than its limit.
        adjusted = min(adjusted, limit_price) if buys else max(adjusted, limit_price)
    if adjusted <= ZERO:
        raise _fail(RejectCode.NO_LIQUIDITY, "non-positive fill price")
    return adjusted


def _marketable(price: Decimal, limit_price: Decimal | None, *, buys: bool) -> bool:
    if limit_price is None:
        return True
    return price <= limit_price if buys else price >= limit_price


def _book_fills(
    spec: FuturesInstrumentSpec,
    levels: Iterable[Any],
    *,
    buys: bool,
    contracts: Decimal,
    limit_price: Decimal | None,
    bps: Decimal,
) -> tuple[RawFill, ...]:
    ordered = sorted(
        (level for level in levels if level.price > ZERO and level.contracts > ZERO),
        key=lambda level: level.price,
        reverse=not buys,
    )
    if not ordered:
        raise _fail(RejectCode.NO_LIQUIDITY, "order book side is empty")
    if not _marketable(ordered[0].price, limit_price, buys=buys):
        raise _fail(
            RejectCode.LIMIT_NOT_MARKETABLE,
            "limit price is not marketable against the book",
        )
    remaining = contracts
    fills: list[RawFill] = []
    for level in ordered:
        if remaining <= ZERO:
            break
        if not _marketable(level.price, limit_price, buys=buys):
            break
        take = _floor_lot(spec, min(remaining, level.contracts))
        if take <= ZERO:
            continue
        fills.append(
            RawFill(
                take,
                _adjust(spec, level.price, buys=buys, bps=bps, limit_price=limit_price),
                level.price,
                LiquidityRole.TAKER,
                "order_book",
            )
        )
        remaining -= take
    if not fills:
        raise _fail(RejectCode.NO_LIQUIDITY, "no lot-sized liquidity in the book")
    return tuple(fills)


def _single_fill(
    spec: FuturesInstrumentSpec,
    reference: Decimal,
    *,
    buys: bool,
    contracts: Decimal,
    limit_price: Decimal | None,
    bps: Decimal,
    source: str,
) -> tuple[RawFill, ...]:
    if not _marketable(reference, limit_price, buys=buys):
        raise _fail(
            RejectCode.LIMIT_NOT_MARKETABLE,
            f"limit price is not marketable against the {source} price",
        )
    return (
        RawFill(
            contracts,
            _adjust(spec, reference, buys=buys, bps=bps, limit_price=limit_price),
            reference,
            LiquidityRole.TAKER,
            source,
        ),
    )


def _quality_code(blockers: Sequence[str]) -> RejectCode:
    if any(str(item).endswith("_missing") for item in blockers):
        return RejectCode.MARKET_MISSING
    return RejectCode.MARKET_STALE


def simulate_fills(
    *,
    spec: FuturesInstrumentSpec,
    inputs: FuturesMarketInputs,
    order_side: OrderSide,
    contracts: Decimal,
    order_type: OrderType,
    limit_price: Decimal | None,
    reduces: bool,
    params: FuturesExecutionParams,
    now: datetime,
) -> tuple[RawFill, ...]:
    """Simulated taker fills for one order; never invents a price.

    Adds need a usable market (``assess_market_quality``) and a fresh book
    (or, when allowed and no book exists, the fresh top of book). Reduces use
    the fresh book, else the fresh top of book, else the mark price within
    ``reduce_fallback_max_age_seconds`` with the reduce fallback slippage,
    else ``REDUCE_PRICE_UNAVAILABLE``. Liquidity beyond the book depth is
    not assumed (partial fill).
    """
    buys = OrderSide(order_side) is OrderSide.BUY
    order_type = OrderType(order_type)
    if order_type is OrderType.LIMIT_IOC:
        if limit_price is None or limit_price <= ZERO:
            raise _fail(RejectCode.INVALID_INTENT, "limit_ioc needs a positive limit price")
    else:
        limit_price = None
    market = inputs.market
    book = inputs.order_book
    max_age = Decimal(params.max_market_age_seconds)
    bps = Decimal(params.slippage_bps)

    def top_price() -> Decimal | None:
        if market is None:
            return None
        return market.ask_price if buys else market.bid_price

    if not reduces:
        if market is None:
            raise _fail(RejectCode.MARKET_MISSING, "no market snapshot")
        quality = assess_market_quality(
            market, now=now, max_age_seconds=max_age,
        )
        if not quality["usable"]:
            raise _fail(
                _quality_code(quality["blockers"]),
                ",".join(quality["blockers"]),
            )
        if book is not None:
            if not _fresh(now, book.observed_at, max_age):
                raise _fail(RejectCode.MARKET_STALE, "order book stale")
            return _book_fills(
                spec, book.asks if buys else book.bids, buys=buys,
                contracts=contracts, limit_price=limit_price, bps=bps,
            )
        # P4 (owner's decision 2026-10-24): an add needs real book depth;
        # the top-of-book fallback is only for reducing a position.
        raise _fail(RejectCode.NO_LIQUIDITY, "order book required for an add")

    # Risk-reducing: never trap a position, never invent a price.
    if book is not None and _fresh(now, book.observed_at, max_age):
        levels = book.asks if buys else book.bids
        if any(level.contracts > ZERO for level in levels):
            return _book_fills(
                spec, levels, buys=buys, contracts=contracts,
                limit_price=limit_price, bps=bps,
            )
    price = top_price()
    if (
        params.allow_top_of_book_fill
        and market is not None
        and price is not None
        and _fresh(now, market.quote_observed_at, max_age)
    ):
        return _single_fill(
            spec, price, buys=buys, contracts=contracts,
            limit_price=limit_price, bps=bps, source="top_of_book",
        )
    if market is not None and _fresh(
        now, market.mark_observed_at, Decimal(params.reduce_fallback_max_age_seconds),
    ):
        return _single_fill(
            spec, market.mark_price, buys=buys, contracts=contracts,
            limit_price=limit_price,
            bps=Decimal(params.reduce_fallback_slippage_bps),
            source="mark_fallback",
        )
    raise _fail(
        RejectCode.REDUCE_PRICE_UNAVAILABLE,
        "no fresh book, quote or mark price for the reduce",
    )


# Money math ---------------------------------------------------------------


def fee_amount(notional: Decimal, rate: Decimal) -> Decimal:
    """Fee on a notional: > 0 cost, < 0 rebate (negative maker rate)."""
    return notional * rate


def fee_rate_for(fees: FeeSchedule, role: LiquidityRole) -> Decimal:
    return fees.maker_rate if LiquidityRole(role) is LiquidityRole.MAKER else fees.taker_rate


def pnl_for(
    side: PositionSide,
    base_quantity: Decimal,
    entry_price: Decimal,
    price: Decimal,
) -> Decimal:
    """Realized (at a fill price) or unrealized (at mark) PnL, price ccy."""
    if _side(side) is PositionSide.LONG:
        return base_quantity * (price - entry_price)
    return base_quantity * (entry_price - price)


def weighted_average_entry(
    old_contracts: Decimal,
    old_average: Decimal,
    fills: Iterable[tuple[Decimal, Decimal]],
) -> Decimal:
    """Contract-weighted average of the old entry and (contracts, price) fills."""
    total_contracts = old_contracts
    total_value = old_contracts * old_average
    for contracts, price in fills:
        total_contracts += contracts
        total_value += contracts * price
    if total_contracts <= ZERO:
        raise _fail(RejectCode.INVALID_INTENT, "no contracts to average")
    return (total_value / total_contracts).quantize(NATIVE_QUANTUM)


def initial_margin(notional: Decimal, leverage: Decimal) -> Decimal:
    if leverage < ONE:
        raise _fail(RejectCode.INVALID_INTENT, "leverage below 1")
    return notional / leverage


def tier_for(tiers: Sequence[PositionTier], contracts: Decimal) -> PositionTier:
    """The published tier containing ``contracts`` (same rule as
    ``okx_futures.maintenance_margin_rate_for``)."""
    if not tiers:
        raise _fail(RejectCode.TIERS_MISSING, "no position tiers published")
    for tier in sorted(tiers, key=lambda item: item.min_size):
        if tier.min_size <= contracts <= tier.max_size:
            return tier
    raise _fail(RejectCode.TIERS_MISSING, "size_outside_position_tiers")


def maintenance_margin(
    base_quantity: Decimal,
    mark_price: Decimal,
    tiers: Sequence[PositionTier],
    contracts: Decimal,
) -> tuple[Decimal, PositionTier]:
    """Maintenance margin in the price currency and the tier used."""
    tier = tier_for(tiers, contracts)
    try:
        rate = maintenance_margin_rate_for(list(tiers), contracts)
    except OKXFuturesError as exc:  # pragma: no cover - same rule as tier_for
        raise _fail(RejectCode.TIERS_MISSING, exc.code) from exc
    return base_quantity * mark_price * rate, tier


def liquidation_price(
    side: PositionSide,
    base_quantity: Decimal,
    entry_price: Decimal,
    margin_price_ccy: Decimal,
    maintenance_rate: Decimal,
) -> Decimal | None:
    """Isolated liquidation price (informational); None when not positive.

    LONG  P = (q*E - M) / (q*(1 - mmr))
    SHORT P = (M + q*E) / (q*(1 + mmr))
    """
    if base_quantity <= ZERO:
        return None
    q, e, m = base_quantity, entry_price, margin_price_ccy
    if _side(side) is PositionSide.LONG:
        denominator = q * (ONE - maintenance_rate)
        if denominator <= ZERO:
            return None
        price = (q * e - m) / denominator
    else:
        price = (m + q * e) / (q * (ONE + maintenance_rate))
    if price <= ZERO:
        return None
    return price.quantize(NATIVE_QUANTUM)


def effective_leverage_cap(
    permission_max: Decimal | None,
    spec: FuturesInstrumentSpec,
    tiers: Sequence[PositionTier],
    contracts: Decimal,
) -> Decimal:
    """min(hard cap 3, permission, instrument max, tier max when published)."""
    caps = [FUTURES_LEVERAGE_HARD_CAP]
    if permission_max is not None:
        caps.append(Decimal(permission_max))
    if spec.max_leverage is not None:
        caps.append(spec.max_leverage)
    if tiers:
        tier = tier_for(tiers, contracts)
        if tier.max_leverage is not None:
            caps.append(tier.max_leverage)
    return min(caps)


# Position health ----------------------------------------------------------


def _health_unknown(code: RejectCode, reason: str) -> dict[str, Any]:
    return {
        "status": "unknown",
        "code": code.value,
        "reason": reason,
        "liquidatable": False,
        "equity_usd": None,
        "maintenance_usd": None,
        "unrealized_pnl_usd": None,
        "close_fee_usd": None,
        "margin_ratio": None,
    }


def position_health(
    position: FuturesPositionState,
    inputs: FuturesMarketInputs,
    params: FuturesExecutionParams,
    now: datetime,
) -> dict[str, Any]:
    """Isolated position health at the current mark.

    equity = initial margin + unrealized PnL (USD); liquidatable when equity
    <= maintenance margin + the estimated taker fee to close. The mark must
    be within ``reduce_fallback_max_age_seconds`` (what a liquidation could
    execute at); missing mark, metadata, tiers, fees or FX -> ``unknown``.
    """
    market = inputs.market
    spec = inputs.instrument
    if spec is None:
        return _health_unknown(RejectCode.METADATA_MISSING, "instrument_metadata_missing")
    if spec.instrument_id != position.instrument_id:
        return _health_unknown(RejectCode.METADATA_MISSING, "instrument_mismatch")
    if market is None or market.instrument_id != position.instrument_id:
        return _health_unknown(RejectCode.MARKET_MISSING, "mark_price_missing")
    if not _fresh(
        now, market.mark_observed_at, Decimal(params.reduce_fallback_max_age_seconds),
    ):
        return _health_unknown(RejectCode.MARKET_STALE, "mark_price_stale")
    if inputs.fees is None:
        return _health_unknown(RejectCode.FEES_UNVERIFIED, "fee_schedule_unverified")
    mark = market.mark_price
    q = position.base_quantity
    try:
        maintenance_price, tier = maintenance_margin(
            q, mark, inputs.tiers, position.contracts,
        )
        converter = _Converter(
            price_currency=position.price_currency,
            settle_currency=position.settle_currency,
            fx_map=inputs.fx,
            now=now,
            max_age_seconds=Decimal(params.reduce_fallback_max_age_seconds),
        )
        _, upnl_usd, _ = converter.cash(
            pnl_for(position.side, q, position.average_entry_price_native, mark)
        )
        _, maintenance_usd, _ = converter.cost(maintenance_price)
        _, close_fee_usd, _ = converter.cost(
            max(ZERO, fee_amount(q * mark, inputs.fees.taker_rate))
        )
    except FuturesExecutionError as exc:
        return _health_unknown(RejectCode(exc.code), str(exc))
    equity = position.initial_margin_usd + upnl_usd
    liquidatable = equity <= maintenance_usd + close_fee_usd
    return {
        "status": "liquidatable" if liquidatable else "healthy",
        "code": None,
        "reason": None,
        "liquidatable": liquidatable,
        "equity_usd": equity,
        "maintenance_usd": maintenance_usd,
        "unrealized_pnl_usd": upnl_usd,
        "close_fee_usd": close_fee_usd,
        "margin_ratio": (
            (equity / maintenance_usd).quantize(Decimal("0.0001"))
            if maintenance_usd > ZERO
            else None
        ),
        "mark_price_native": mark,
        "mark_observed_at": market.mark_observed_at,
        "maintenance_margin_rate": tier.maintenance_margin_rate,
        "tier": tier.tier,
    }


def plan_liquidation(
    *,
    position: FuturesPositionState,
    inputs: FuturesMarketInputs,
    params: FuturesExecutionParams,
    now: datetime,
) -> tuple[str, Decimal] | None:
    """('full'|'partial', contracts to liquidate), or None when healthy.

    FULL by default. PARTIAL only when the position is above the lowest
    tier and cutting it down (lot-floored) into a lower tier leaves a
    remainder whose equity share exceeds its maintenance margin plus the
    close fee at the lower tier's rate. Raises when the health is unknown.
    """
    health = position_health(position, inputs, params, now)
    if health["status"] == "unknown":
        raise FuturesExecutionError(
            health["code"], f"position health unknown: {health['reason']}",
        )
    if not health["liquidatable"]:
        return None
    spec = inputs.instrument
    assert spec is not None and inputs.market is not None and inputs.fees is not None
    contracts = position.contracts
    current = tier_for(inputs.tiers, contracts)
    lower = sorted(
        (
            tier for tier in inputs.tiers
            if tier is not current and tier.max_size <= current.min_size
        ),
        key=lambda tier: tier.max_size,
        reverse=True,
    )
    mark = inputs.market.mark_price
    converter = _Converter(
        price_currency=position.price_currency,
        settle_currency=position.settle_currency,
        fx_map=inputs.fx,
        now=now,
        max_age_seconds=Decimal(params.reduce_fallback_max_age_seconds),
    )
    equity = health["equity_usd"]
    for tier in lower:
        remaining = _floor_lot(spec, min(tier.max_size, contracts - spec.lot_size))
        if remaining <= ZERO or remaining >= contracts:
            continue
        if not tier.min_size <= remaining <= tier.max_size:
            continue
        q_rem = base_quantity_for_contracts(spec, remaining)
        _, maint_usd, _ = converter.cost(q_rem * mark * tier.maintenance_margin_rate)
        _, fee_usd, _ = converter.cost(
            max(ZERO, fee_amount(q_rem * mark, inputs.fees.taker_rate))
        )
        equity_rem = equity * remaining / contracts
        if equity_rem > maint_usd + fee_usd:
            return ("partial", contracts - remaining)
    return ("full", contracts)


# Funding ------------------------------------------------------------------


def funding_payment(
    *,
    side: PositionSide,
    base_quantity: Decimal,
    mark_price_native: Decimal,
    funding_rate: Decimal,
    price_currency: str,
    settle_currency: str,
    fx_map: Mapping[tuple[str, str], FxQuote],
    now: datetime,
    params: FuturesExecutionParams,
) -> tuple[Decimal, Decimal, dict[str, Any]]:
    """Signed cash effect of one funding settlement: (settle, usd, fx).

    amount = -sign * q * mark * rate, sign +1 LONG / -1 SHORT: a positive
    rate makes a LONG pay and a SHORT receive.
    """
    if base_quantity < ZERO or mark_price_native <= ZERO:
        raise _fail(RejectCode.INVALID_INTENT, "invalid funding inputs")
    sign = ONE if _side(side) is PositionSide.LONG else -ONE
    amount_price = -sign * base_quantity * mark_price_native * funding_rate
    converter = _Converter(
        price_currency=price_currency,
        settle_currency=settle_currency,
        fx_map=fx_map,
        now=now,
        max_age_seconds=Decimal(params.fx_max_age_seconds),
    )
    settle, usd, fx = converter.cash(amount_price)
    return _native(settle), usd, fx


# Execution plan -----------------------------------------------------------


def _validate_position_identity(
    request: FuturesOrderRequest,
    position: FuturesPositionState,
    spec: FuturesInstrumentSpec,
) -> None:
    adds = request.effect in ADDING_EFFECTS
    code = RejectCode.CONTRACT_BLOCKED if adds else RejectCode.METADATA_MISSING
    if position.instrument_id != spec.instrument_id:
        raise _fail(code, "position instrument differs from the current instrument")
    if (
        _ccy(position.price_currency) != _ccy(spec.price_currency)
        or _ccy(position.settle_currency) != _ccy(spec.settle_currency)
    ):
        raise _fail(code, "position currencies differ from the instrument")
    if position.contract_size != base_quantity_for_contracts(spec, ONE):
        raise _fail(code, "contract size changed since the position was opened")
    if adds and position.instrument_metadata_fingerprint != spec.metadata_fingerprint:
        raise _fail(code, "instrument metadata changed since the position was opened")


def build_execution_plan(
    *,
    request: FuturesOrderRequest,
    account: FuturesAccountState,
    position: FuturesPositionState | None,
    inputs: FuturesMarketInputs,
    params: FuturesExecutionParams,
    now: datetime,
    unrealized_pnl_usd_other: Decimal = ZERO,
) -> ExecutionPlan:
    """The complete, not yet persisted execution of one futures request.

    Raises ``FuturesExecutionError`` with a ``RejectCode`` when the request
    cannot be executed. Computed from the locked state passed in.
    """
    effect = PositionEffect(request.effect)
    side = _side(request.side)
    adds = effect in ADDING_EFFECTS
    reduces = not adds
    origin = OrderOrigin(request.origin)
    order_type = OrderType(request.order_type)

    # Identity and intent -------------------------------------------------
    if request.agent_id != account.agent_id or request.symbol != inputs.symbol:
        raise _fail(RejectCode.INVALID_INTENT, "request does not match account/inputs")
    if position is not None and (
        position.agent_id != request.agent_id or position.symbol != request.symbol
    ):
        raise _fail(RejectCode.INVALID_INTENT, "position does not match the request")
    if origin is OrderOrigin.LIQUIDATION and adds:
        raise _fail(RejectCode.INVALID_INTENT, "a liquidation can only reduce")
    if order_type is OrderType.MARKET and request.limit_price_native is not None:
        raise _fail(RejectCode.INVALID_INTENT, "market order with a limit price")

    spec = inputs.instrument
    if spec is None:
        raise _fail(RejectCode.METADATA_MISSING, "no instrument metadata")
    if adds and inputs.contract_blockers:
        raise _fail(RejectCode.CONTRACT_BLOCKED, ",".join(inputs.contract_blockers))
    if spec.contract_type != "linear":
        raise _fail(RejectCode.CONTRACT_BLOCKED, "contract_type_not_supported")
    if order_type is OrderType.LIMIT_IOC:
        limit = request.limit_price_native
        if limit is None or limit <= ZERO or not (
            (limit / spec.tick_size) == (limit / spec.tick_size).to_integral_value()
        ):
            raise _fail(
                RejectCode.INVALID_INTENT,
                "limit_ioc needs a positive limit price on the tick",
            )

    position_contracts = position.contracts if position is not None else ZERO
    resulting_contracts = validate_contracts(
        spec, request.contracts, effect, position_contracts,
        side=side, position_side=position.side if position is not None else None,
    )
    if position is not None:
        _validate_position_identity(request, position, spec)

    fees = inputs.fees
    if fees is None:
        raise _fail(RejectCode.FEES_UNVERIFIED, "fee schedule not verified")
    if adds and inputs.funding_model is FundingModel.UNKNOWN:
        raise _fail(RejectCode.FUNDING_UNKNOWN, "funding model unknown")
    if adds and not inputs.tiers:
        raise _fail(RejectCode.TIERS_MISSING, "no position tiers published")
    market = inputs.market
    if market is not None and (
        market.instrument_id != spec.instrument_id
        or _ccy(market.price_currency) != _ccy(spec.price_currency)
    ):
        raise _fail(RejectCode.MARKET_MISSING, "market snapshot is for another instrument")

    # Leverage ------------------------------------------------------------
    if effect is PositionEffect.OPEN:
        if request.leverage is None or request.leverage < ONE:
            raise _fail(RejectCode.INVALID_INTENT, "OPEN needs leverage >= 1")
        leverage = Decimal(request.leverage)
    elif effect is PositionEffect.INCREASE:
        assert position is not None
        if request.leverage is not None and request.leverage != position.leverage:
            raise _fail(
                RejectCode.INVALID_INTENT,
                "INCREASE keeps the position's leverage",
            )
        leverage = position.leverage
    else:
        assert position is not None
        leverage = position.leverage
    leverage_cap: Decimal | None = None
    if adds:
        if leverage > FUTURES_LEVERAGE_HARD_CAP:
            raise _fail(
                RejectCode.LEVERAGE_ABOVE_CAP,
                f"leverage {leverage} above hard cap {FUTURES_LEVERAGE_HARD_CAP}",
            )
        leverage_cap = effective_leverage_cap(
            None, spec, inputs.tiers, resulting_contracts,
        )
        if leverage > leverage_cap:
            raise _fail(
                RejectCode.LEVERAGE_ABOVE_CAP,
                f"leverage {leverage} above effective cap {leverage_cap}",
            )

    # Fills ---------------------------------------------------------------
    order_side = order_side_for(side, effect)
    buys = order_side is OrderSide.BUY
    raw_fills = simulate_fills(
        spec=spec, inputs=inputs, order_side=order_side,
        contracts=request.contracts, order_type=order_type,
        limit_price=request.limit_price_native, reduces=reduces,
        params=params, now=now,
    )
    filled = sum((fill.contracts for fill in raw_fills), ZERO)
    if filled <= ZERO:
        raise _fail(RejectCode.NO_LIQUIDITY, "nothing filled")
    if filled > request.contracts:  # defensive, cannot happen
        raise _fail(RejectCode.INVALID_INTENT, "overfill")

    converter = _Converter(
        price_currency=spec.price_currency,
        settle_currency=spec.settle_currency,
        fx_map=inputs.fx,
        now=now,
        max_age_seconds=Decimal(
            params.fx_max_age_seconds if adds else params.reduce_fallback_max_age_seconds
        ),
    )
    coid = request.client_order_id
    entry_price = position.average_entry_price_native if position is not None else ZERO

    slices: list[FillSlice] = []
    ledger: list[LedgerEntryPlan] = []
    cash_delta = ZERO
    fee_cash_total = ZERO
    notional_price_total = ZERO
    notional_usd_total = ZERO
    for index, raw in enumerate(raw_fills):
        q = base_quantity_for_contracts(spec, raw.contracts)
        notional_price = q * raw.price_native
        notional_price_total += notional_price
        _, notional_usd, _ = converter.cost(notional_price)
        notional_usd_total += notional_usd
        rate = fee_rate_for(fees, raw.liquidity_role)
        fee_cash_settle, fee_cash_usd, fee_fx = converter.cash(
            -fee_amount(notional_price, rate)
        )
        _, slippage_usd, _ = converter.cost(
            abs(raw.price_native - raw.reference_price_native) * q
        )
        pnl_settle = ZERO
        pnl_usd = ZERO
        pnl_fx: dict[str, Any] = {}
        if reduces:
            pnl_settle, pnl_usd, pnl_fx = converter.cash(
                pnl_for(side, q, entry_price, raw.price_native)
            )
        slices.append(
            FillSlice(
                contracts=raw.contracts,
                base_quantity=q,
                price_native=raw.price_native,
                reference_price_native=raw.reference_price_native,
                liquidity_role=raw.liquidity_role,
                fee_settle=_native(-fee_cash_settle),
                fee_usd=-fee_cash_usd,
                slippage_cost_usd=slippage_usd,
                realized_pnl_settle=_native(pnl_settle),
                realized_pnl_usd=pnl_usd,
                price_usd=converter.price_usd(raw.price_native, buys=buys),
            )
        )
        detail = {
            "slice": index,
            "slice_index": index,
            "contracts": str(raw.contracts),
            "price_native": str(raw.price_native),
            "reference_price_native": str(raw.reference_price_native),
            "liquidity_role": raw.liquidity_role.value,
            "fill_source": raw.source,
            "fee_rate": str(rate),
        }
        ledger.append(
            LedgerEntryPlan(
                entry_type=LedgerEntryType.TRADING_FEE,
                amount_usd=fee_cash_usd,
                amount_native=_native(fee_cash_settle),
                currency=_ccy(spec.settle_currency),
                event_key=f"{coid}:{index}:{LedgerEntryType.TRADING_FEE.value}",
                fx=fee_fx,
                details=detail,
            )
        )
        cash_delta += fee_cash_usd
        fee_cash_total += fee_cash_usd
        if reduces:
            ledger.append(
                LedgerEntryPlan(
                    entry_type=LedgerEntryType.REALIZED_PNL,
                    amount_usd=pnl_usd,
                    amount_native=_native(pnl_settle),
                    currency=_ccy(spec.settle_currency),
                    event_key=f"{coid}:{index}:{LedgerEntryType.REALIZED_PNL.value}",
                    fx=pnl_fx,
                    details={**detail, "average_entry_price_native": str(entry_price)},
                )
            )
            cash_delta += pnl_usd

    contracts_after = (
        position_contracts + filled if adds else position_contracts - filled
    )
    base_after = base_quantity_for_contracts(spec, contracts_after)
    reserved_delta = ZERO
    reserve_usd = ZERO
    release_usd = ZERO
    own_upnl_usd = ZERO
    available_usd: Decimal | None = None
    required_usd: Decimal | None = None

    if adds:
        margin_settle, reserve_usd, margin_fx = converter.cost(
            initial_margin(notional_price_total, leverage)
        )
        if reserve_usd <= ZERO:
            raise _fail(RejectCode.INVALID_INTENT, "zero margin")
        ledger.append(
            LedgerEntryPlan(
                entry_type=LedgerEntryType.MARGIN_RESERVE,
                amount_usd=reserve_usd,
                amount_native=_native(margin_settle),
                currency=_ccy(spec.settle_currency),
                event_key=f"{coid}:order:{LedgerEntryType.MARGIN_RESERVE.value}",
                fx=margin_fx,
                details={
                    "leverage": str(leverage),
                    "notional_native": str(notional_price_total),
                    "filled_contracts": str(filled),
                },
            )
        )
        reserved_delta = reserve_usd
        if position is not None:
            assert market is not None
            _, own_upnl_usd, _ = converter.cash(
                pnl_for(side, position.base_quantity, entry_price, market.mark_price)
            )
        available_usd = account.free_cash_usd + min(
            ZERO, Decimal(unrealized_pnl_usd_other) + own_upnl_usd,
        )
        required_usd = reserve_usd - fee_cash_total
        if required_usd > available_usd:
            raise _fail(
                RejectCode.INSUFFICIENT_MARGIN,
                f"required {required_usd} USD > available {available_usd} USD",
            )
        average_after = weighted_average_entry(
            position_contracts, entry_price,
            ((raw.contracts, raw.price_native) for raw in raw_fills),
        )
        initial_after = (
            position.initial_margin_usd if position is not None else ZERO
        ) + reserve_usd
    else:
        assert position is not None
        if contracts_after == ZERO:
            release_usd = position.initial_margin_usd
        else:
            release_usd = (
                position.initial_margin_usd * filled / position.contracts
            ).quantize(USD_QUANTUM, rounding=ROUND_DOWN)
        if release_usd > ZERO:
            release_settle, release_fx = converter.usd_to_settle(release_usd)
            ledger.append(
                LedgerEntryPlan(
                    entry_type=LedgerEntryType.MARGIN_RELEASE,
                    amount_usd=-release_usd,
                    amount_native=-_native(release_settle),
                    currency=_ccy(spec.settle_currency),
                    event_key=f"{coid}:order:{LedgerEntryType.MARGIN_RELEASE.value}",
                    fx=release_fx,
                    details={
                        "released_contracts": str(filled),
                        "contracts_before": str(position.contracts),
                        "initial_margin_before_usd": str(position.initial_margin_usd),
                    },
                )
            )
        reserved_delta = -release_usd
        average_after = entry_price
        initial_after = position.initial_margin_usd - release_usd
        if origin is OrderOrigin.LIQUIDATION and params.liquidation_fee_rate > ZERO:
            liq_settle, liq_usd, liq_fx = converter.cash(
                -fee_amount(notional_price_total, Decimal(params.liquidation_fee_rate))
            )
            ledger.append(
                LedgerEntryPlan(
                    entry_type=LedgerEntryType.LIQUIDATION_FEE,
                    amount_usd=liq_usd,
                    amount_native=_native(liq_settle),
                    currency=_ccy(spec.settle_currency),
                    event_key=f"{coid}:order:{LedgerEntryType.LIQUIDATION_FEE.value}",
                    fx=liq_fx,
                    details={"rate": str(params.liquidation_fee_rate)},
                )
            )
            cash_delta += liq_usd

    # Insolvency: other positions' margin is never consumed ------------------
    deficit_usd = ZERO
    new_cash = account.cash_balance_usd + cash_delta
    new_reserved = account.reserved_margin_usd + reserved_delta
    if new_cash < new_reserved:
        if adds:
            raise _fail(RejectCode.INSUFFICIENT_MARGIN, "cash below reserved margin")
        deficit_usd = new_reserved - new_cash
        deficit_settle, deficit_fx = converter.usd_to_settle(deficit_usd)
        ledger.append(
            LedgerEntryPlan(
                entry_type=LedgerEntryType.INSOLVENCY_DEFICIT,
                amount_usd=deficit_usd,
                amount_native=_native(deficit_settle),
                currency=_ccy(spec.settle_currency),
                event_key=f"{coid}:order:{LedgerEntryType.INSOLVENCY_DEFICIT.value}",
                fx=deficit_fx,
                details={
                    "cash_before_usd": str(account.cash_balance_usd),
                    "cash_effect_usd": str(cash_delta),
                    "reserved_after_usd": str(new_reserved),
                },
            )
        )
        # The uncovered part is not paid from cash: cash moves by
        # cash_delta_usd + insolvency_deficit_delta_usd and ends exactly at
        # the reserved margin that remains (other positions' margin is
        # untouched). cash_delta_usd stays the full loss (the sum of the
        # cash ledger entries), so the loss is never hidden.

    # Position after ------------------------------------------------------
    tier_record: dict[str, Any] | None = None
    if contracts_after > ZERO:
        maintenance_after, liquidation_after, tier_record = _maintenance_and_liquidation(
            spec=spec, inputs=inputs, converter=converter, side=side,
            contracts=contracts_after, base_quantity=base_after,
            entry_price=average_after, initial_margin_usd=initial_after,
            position=position, adds=adds,
        )
        # P5: an add sets the levels it carries (OPEN) or keeps the
        # position's when it carries none (INCREASE); a reduce keeps them.
        stop_loss_after = position.stop_loss_price_native if position else None
        take_profit_after = (
            position.take_profit_price_native if position else None
        )
        if adds and (
            request.stop_loss_price_native is not None
            or request.take_profit_price_native is not None
        ):
            stop_loss_after = request.stop_loss_price_native
            take_profit_after = request.take_profit_price_native
        position_after = PositionAfter(
            side=side,
            contracts=contracts_after,
            base_quantity=base_after,
            average_entry_price_native=average_after,
            leverage=leverage,
            initial_margin_usd=initial_after,
            maintenance_margin_usd=maintenance_after,
            liquidation_price_native=liquidation_after,
            stop_loss_price_native=stop_loss_after,
            take_profit_price_native=take_profit_after,
        )
    else:
        position_after = PositionAfter(
            side=None,
            contracts=ZERO,
            base_quantity=ZERO,
            average_entry_price_native=average_after,
            leverage=leverage,
            initial_margin_usd=ZERO,
            maintenance_margin_usd=ZERO,
            liquidation_price_native=None,
        )

    market_snapshot: dict[str, Any] = {
        "model_version": MODEL_VERSION,
        "symbol": request.symbol,
        "instrument_id": spec.instrument_id,
        "metadata_fingerprint": spec.metadata_fingerprint,
        "price_currency": _ccy(spec.price_currency),
        "settle_currency": _ccy(spec.settle_currency),
        "fill_source": raw_fills[0].source,
        "futures_market_snapshot_id": inputs.market_snapshot_id,
        "fees": {
            "maker_rate": str(fees.maker_rate),
            "taker_rate": str(fees.taker_rate),
            "source": fees.source,
            "verified_at": _s(fees.verified_at),
        },
        "funding_model": FundingModel(inputs.funding_model).value,
        "tier": tier_record,
        "fx": converter.records,
        "order_book_observed_at": (
            _s(inputs.order_book.observed_at) if inputs.order_book else None
        ),
        "book_levels_used": len(raw_fills) if raw_fills[0].source == "order_book" else 0,
        "params": {
            "slippage_bps": str(params.slippage_bps),
            "reduce_fallback_slippage_bps": str(params.reduce_fallback_slippage_bps),
            "max_market_age_seconds": str(params.max_market_age_seconds),
        },
    }
    if market is not None:
        market_snapshot.update({
            "mark_price": str(market.mark_price),
            "mark_observed_at": _s(market.mark_observed_at),
            "bid_price": _s(market.bid_price),
            "ask_price": _s(market.ask_price),
            "quote_observed_at": _s(market.quote_observed_at),
            "funding_rate": _s(market.funding.rate),
            "next_funding_at": _s(market.funding.next_funding_at),
        })
    risk_snapshot: dict[str, Any] = {
        "model_version": MODEL_VERSION,
        "effect": effect.value,
        "leverage": str(leverage),
        "effective_leverage_cap_without_permission": _s(leverage_cap),
        "requested_contracts": str(request.contracts),
        "filled_contracts": str(filled),
        "notional_usd": str(notional_usd_total),
        "initial_margin_reserved_usd": str(reserve_usd),
        "initial_margin_released_usd": str(release_usd),
        "free_cash_usd": str(account.free_cash_usd),
        "unrealized_pnl_usd_other": str(unrealized_pnl_usd_other),
        "own_unrealized_pnl_usd": str(own_upnl_usd),
        "available_usd": _s(available_usd),
        "required_usd": _s(required_usd),
        "insolvency_deficit_usd": str(deficit_usd),
    }

    return ExecutionPlan(
        request=request,
        order_side=order_side,
        reduce_only=reduces,
        instrument_id=spec.instrument_id,
        metadata_fingerprint=spec.metadata_fingerprint,
        price_currency=_ccy(spec.price_currency),
        settle_currency=_ccy(spec.settle_currency),
        requested_contracts=request.contracts,
        filled_contracts=filled,
        fills=tuple(slices),
        ledger=tuple(ledger),
        position_before=position,
        position_after=position_after,
        cash_delta_usd=cash_delta,
        reserved_margin_delta_usd=reserved_delta,
        insolvency_deficit_delta_usd=deficit_usd,
        risk_snapshot=risk_snapshot,
        market_snapshot=market_snapshot,
        planned_at=now,
    )


def _maintenance_and_liquidation(
    *,
    spec: FuturesInstrumentSpec,
    inputs: FuturesMarketInputs,
    converter: _Converter,
    side: PositionSide,
    contracts: Decimal,
    base_quantity: Decimal,
    entry_price: Decimal,
    initial_margin_usd: Decimal,
    position: FuturesPositionState | None,
    adds: bool,
) -> tuple[Decimal, Decimal | None, dict[str, Any] | None]:
    """Maintenance margin (USD) and liquidation price of the remaining position.

    A reduce with no published tiers keeps the previous maintenance margin
    scaled to the remaining contracts and stores no liquidation price; the
    liquidation monitor reports such a position as ``health_unknown``.
    """
    market = inputs.market
    try:
        if market is None:
            raise _fail(RejectCode.MARKET_MISSING, "no mark price")
        maintenance_price, tier = maintenance_margin(
            base_quantity, market.mark_price, inputs.tiers, contracts,
        )
    except FuturesExecutionError:
        if adds or position is None:
            raise
        scaled = (
            position.maintenance_margin_usd * contracts / position.contracts
        ).quantize(USD_QUANTUM, rounding=ROUND_CEILING)
        return scaled, None, {"estimate": "scaled_previous_maintenance"}
    _, maintenance_usd, _ = converter.cost(maintenance_price)
    margin_price = converter.usd_to_price(initial_margin_usd)
    liquidation = liquidation_price(
        side, base_quantity, entry_price, margin_price, tier.maintenance_margin_rate,
    )
    return maintenance_usd, liquidation, {
        "tier": tier.tier,
        "min_size": str(tier.min_size),
        "max_size": str(tier.max_size),
        "maintenance_margin_rate": str(tier.maintenance_margin_rate),
        "max_leverage": _s(tier.max_leverage),
    }


__all__ = [
    "FuturesExecutionParams",
    "MODEL_VERSION",
    "RawFill",
    "build_execution_plan",
    "convert_amount",
    "convert_price",
    "effective_leverage_cap",
    "fee_amount",
    "fee_rate_for",
    "fees_from_settings",
    "funding_payment",
    "fx_quotes_from_usdc_usd",
    "identity_fx",
    "initial_margin",
    "liquidation_price",
    "maintenance_margin",
    "plan_liquidation",
    "pnl_for",
    "position_health",
    "simulate_fills",
    "tier_for",
    "validate_contracts",
    "weighted_average_entry",
]
