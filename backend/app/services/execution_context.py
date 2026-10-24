"""Venue execution context: the price identity a SPOT PAPER order is bound to.

P1 of the multi-venue plan (``docs/multi-venue-masterplan.md`` section 2,
``docs/multi-venue-inventory.md`` "ExecutionContext"). An ``ExecutionContext``
is built from the *same* market reference that the decision and Risk Guard
used (colony: ``_latest_market_reference``; realtime execution: the ticker)
and travels with the approved decision to the execution venue. Before any
SPOT PAPER fill, ``assert_execution_matches_context`` checks that venue,
market type, symbol, the venue of the price source and the execution price
all agree. Anything missing or inconsistent is a refusal (``NO_EXECUTION``),
never a default and never a fallback to another exchange.

The context is an in-memory contract plus a JSON snapshot stored inside the
decision's existing ``agent_decisions.market_snapshot`` (key
``execution_context``); P1 adds no schema. Venue identity columns are P2.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from types import MappingProxyType
from typing import Any, Mapping

from app.domain.models import TradeAction
from app.domain.trading import MarketType
from app.services.market_data.kraken import KRAKEN_PAIRS
from app.services.market_data.okx import INSTRUMENTS as OKX_SPOT_INSTRUMENTS

EXECUTION_CONTEXT_VERSION = "venue-execution-context-v1"

KRAKEN = "kraken"
OKX = "okx"
SUPPORTED_VENUES = frozenset({KRAKEN, OKX})

# Exact ``source`` strings the code produces for a price observation, mapped
# to the venue and market type that observation belongs to. Unknown sources
# have no venue and are refused at execution.
#
# - ``kraken_ws_v2``: Kraken WebSocket v2 ticker (``kraken_websocket.py``),
#   persisted in ``realtime_market_observations``.
# - ``kraken`` / ``okx``: the REST snapshot fallback; ``market_snapshots`` has
#   no ``source`` column, so ``get_latest_market_reference`` reports the
#   exchange key itself as the source (``postgres_repositories.py``,
#   ``colony_repository.py``, colony's ``get_latest_market_price`` branch).
# - ``okx_ws_v5_tickers``: OKX EEA spot ticker WebSocket
#   (``okx_ticker_websocket.py``), the OKX realtime-execution stream.
# - ``okx_ws_v5_bbo_books5``: OKX EEA spot best bid/offer stream
#   (``okx_websocket.py``).
# - ``okx_rest_public``: OKX futures public REST snapshots
#   (``okx_futures.py``). FUTURES, so it can never price a SPOT order.
PRICE_SOURCE_IDENTITY: Mapping[str, tuple[str, MarketType]] = MappingProxyType(
    {
        "kraken_ws_v2": (KRAKEN, MarketType.SPOT),
        "kraken": (KRAKEN, MarketType.SPOT),
        "okx_ws_v5_tickers": (OKX, MarketType.SPOT),
        "okx_ws_v5_bbo_books5": (OKX, MarketType.SPOT),
        "okx": (OKX, MarketType.SPOT),
        "okx_rest_public": (OKX, MarketType.FUTURES),
    }
)

# SPOT symbol rules per venue, explicit and table-driven.
#
# OKX spot: only the explicit USDC instruments the OKX adapter maps
# (``market_data/okx.py`` ``INSTRUMENTS``: BTC/USDC, ETH/USDC).
# Kraken spot: any ``BASE/QUOTE`` symbol except the quote currencies listed
# here. In this release a USDC-quoted SPOT symbol means OKX: the PAPER ledger
# has one global market-data provider and the OKX cutover is defined as
# exactly BTC/USDC,ETH/USDC. A Kraken USDC book would carry the same symbol
# string as the OKX one and could not be told apart in ``paper_positions``
# (no venue column before P2), so it is refused rather than guessed.
OKX_SPOT_SYMBOLS = frozenset(OKX_SPOT_INSTRUMENTS)
KRAKEN_SPOT_RESERVED_QUOTES = frozenset({"USDC"})

FX_KEYS = (
    "native_last_price_usdc",
    "native_bid_price_usdc",
    "native_ask_price_usdc",
    "fx_usdcusd_bid",
    "fx_usdcusd_ask",
    "fx_source",
    "fx_observed_at",
    "quote_conversion_version",
    # fx_observations.id of the stored quote (migration 109), when stored.
    "fx_observation_id",
)


class VenueIntegrityError(RuntimeError):
    """An execution refused because its price identity does not match."""

    CODES = frozenset(
        {
            "venue_mismatch",
            "symbol_mismatch",
            "market_type_mismatch",
            "price_source_venue_mismatch",
            "symbol_not_tradable_on_venue",
            "execution_context_missing",
            "execution_context_version_unknown",
            "execution_price_mismatch",
            "fx_reference_missing",
        }
    )

    def __init__(self, code: str, message: str) -> None:
        if code not in self.CODES:
            raise ValueError(f"Unknown venue integrity code: {code}")
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def _normalize_venue(value: Any) -> str:
    return str(value or "").strip().lower()


def _optional_decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return number if number.is_finite() else None


def _optional_datetime(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _quote_currency(symbol: str) -> str:
    _, _, quote = symbol.partition("/")
    return quote.partition(":")[0].strip().upper()


def venue_for_source(source: Any) -> str | None:
    """The venue a price source belongs to; unknown sources have none."""
    identity = PRICE_SOURCE_IDENTITY.get(str(source or "").strip().lower())
    return identity[0] if identity else None


def market_type_for_source(source: Any) -> MarketType | None:
    identity = PRICE_SOURCE_IDENTITY.get(str(source or "").strip().lower())
    return identity[1] if identity else None


def spot_symbol_venue_compatible(venue: Any, symbol: Any) -> bool:
    """Whether ``symbol`` is a SPOT instrument of ``venue`` in this release."""
    venue_key = _normalize_venue(venue)
    normalized = str(symbol or "").strip().upper()
    if not normalized or ":" in normalized:
        # Futures identities (``BTC/USD:XPERP``) are never SPOT.
        return False
    base, separator, quote = normalized.partition("/")
    if not separator or not base or not quote or "/" in quote:
        return False
    if venue_key == OKX:
        return normalized in OKX_SPOT_SYMBOLS
    if venue_key == KRAKEN:
        return quote not in KRAKEN_SPOT_RESERVED_QUOTES
    return False


@dataclass(frozen=True)
class ExecutionContext:
    venue: str
    market_type: MarketType
    symbol: str
    price_source: str
    market_observation_id: int | None
    observed_at: datetime | None
    bid: Decimal | None
    ask: Decimal | None
    last: Decimal | None
    quote_currency: str
    account_currency: str
    # Only for OKX USDC -> USD PAPER normalisation: the native OKX prices and
    # the FX quote used. ``bid``/``ask``/``last`` are the USD reference prices
    # the decision, Risk Guard and fill use. Empty for Kraken.
    fx: Mapping[str, str] = field(default_factory=dict)
    protocol_version: str = EXECUTION_CONTEXT_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "fx", MappingProxyType(dict(self.fx or {}))
        )

    def to_snapshot(self) -> dict[str, Any]:
        def text(value: Any) -> str | None:
            return None if value is None else str(value)

        return {
            "protocol_version": self.protocol_version,
            "venue": self.venue,
            "market_type": self.market_type.value,
            "symbol": self.symbol,
            "price_source": self.price_source,
            "market_observation_id": self.market_observation_id,
            "observed_at": (
                self.observed_at.isoformat()
                if self.observed_at is not None
                else None
            ),
            "bid": text(self.bid),
            "ask": text(self.ask),
            "last": text(self.last),
            "quote_currency": self.quote_currency,
            "account_currency": self.account_currency,
            "fx": dict(self.fx),
        }

    @classmethod
    def from_snapshot(cls, snapshot: Any) -> "ExecutionContext":
        if not isinstance(snapshot, Mapping) or not snapshot:
            raise VenueIntegrityError(
                "execution_context_missing",
                "No execution context accompanies the decision",
            )
        version = str(snapshot.get("protocol_version") or "")
        if version != EXECUTION_CONTEXT_VERSION:
            raise VenueIntegrityError(
                "execution_context_version_unknown",
                f"Unknown execution context version {version or '<empty>'}",
            )
        try:
            market_type = MarketType(str(snapshot.get("market_type") or ""))
        except ValueError as exc:
            raise VenueIntegrityError(
                "market_type_mismatch",
                "Execution context has no valid market type",
            ) from exc
        raw_observation_id = snapshot.get("market_observation_id")
        fx = snapshot.get("fx") or {}
        return cls(
            venue=_normalize_venue(snapshot.get("venue")),
            market_type=market_type,
            symbol=str(snapshot.get("symbol") or ""),
            price_source=str(snapshot.get("price_source") or ""),
            market_observation_id=(
                int(raw_observation_id)
                if raw_observation_id is not None
                else None
            ),
            observed_at=_optional_datetime(snapshot.get("observed_at")),
            bid=_optional_decimal(snapshot.get("bid")),
            ask=_optional_decimal(snapshot.get("ask")),
            last=_optional_decimal(snapshot.get("last")),
            quote_currency=str(snapshot.get("quote_currency") or ""),
            account_currency=str(snapshot.get("account_currency") or ""),
            fx={str(k): str(v) for k, v in dict(fx).items()},
            protocol_version=version,
        )


def venue_instrument_id(venue: Any, symbol: Any) -> str | None:
    """The venue's own SPOT instrument id (``XBTUSD``, ``BTC-USDC``) or None."""
    normalized = _normalize_venue(venue)
    key = str(symbol or "").strip().upper()
    if normalized == "kraken":
        return KRAKEN_PAIRS.get(key)
    if normalized == "okx":
        return OKX_SPOT_INSTRUMENTS.get(key)
    return None


def decision_venue_columns(market_snapshot: Any) -> dict[str, Any]:
    """Venue identity columns of a decision (migration 109).

    Read from the ExecutionContext recorded in the decision's market
    snapshot. A missing or unreadable context gives all-NULL columns (the
    decision is then refused at execution, P1); a venue is never inferred.
    """
    empty = {
        "venue": None,
        "market_type": None,
        "instrument_id": None,
        "execution_protocol_version": None,
    }
    if not isinstance(market_snapshot, Mapping):
        return empty
    try:
        context = ExecutionContext.from_snapshot(
            market_snapshot.get("execution_context")
        )
    except (VenueIntegrityError, ValueError, TypeError, KeyError):
        return empty
    if context.venue not in {"kraken", "okx"}:
        return empty
    return {
        "venue": context.venue,
        "market_type": context.market_type.value,
        "instrument_id": venue_instrument_id(context.venue, context.symbol),
        "execution_protocol_version": context.protocol_version,
    }


def build_spot_execution_context(
    *,
    venue: str,
    symbol: str,
    reference: Mapping[str, Any],
) -> ExecutionContext:
    """Record the SPOT price identity of ``reference`` without judging it.

    ``reference`` is the dict the colony or the realtime worker already uses
    (``last_price``/``bid_price``/``ask_price``/``observed_at``/``source``/
    ``market_observation_id``; for OKX also the USDC/USD fields). Nothing is
    re-read and no field is defaulted from another exchange: a missing source
    stays empty and is refused by ``assert_execution_matches_context``.
    """
    venue_key = _normalize_venue(venue)
    raw_observation_id = reference.get("market_observation_id")
    fx = (
        {
            key: str(reference[key])
            for key in FX_KEYS
            if reference.get(key) is not None
        }
        if venue_key == OKX
        else {}
    )
    return ExecutionContext(
        venue=venue_key,
        market_type=MarketType.SPOT,
        symbol=str(symbol),
        price_source=str(reference.get("source") or "").strip(),
        market_observation_id=(
            int(raw_observation_id)
            if raw_observation_id is not None
            else None
        ),
        observed_at=_optional_datetime(reference.get("observed_at")),
        bid=_optional_decimal(reference.get("bid_price")),
        ask=_optional_decimal(reference.get("ask_price")),
        last=_optional_decimal(reference.get("last_price")),
        quote_currency=str(
            reference.get("quote_currency") or _quote_currency(str(symbol))
        ).upper(),
        account_currency=str(
            reference.get("account_currency") or "USD"
        ).upper(),
        fx=fx,
    )


def expected_execution_price(
    context: ExecutionContext,
    action: TradeAction,
) -> Decimal | None:
    """The executable reference side of the context for ``action``.

    Mirrors colony's ``_execution_reference_price`` and the realtime exit:
    BUY uses ask, SELL/CLOSE use bid, each falling back to ``last`` only when
    that side is absent from the *same* observation.
    """
    if action == TradeAction.BUY:
        side = context.ask
    elif action in {TradeAction.SELL, TradeAction.CLOSE}:
        side = context.bid
    else:
        return None
    if side is not None and side > 0:
        return side
    return context.last


def assert_execution_matches_context(
    context: ExecutionContext | None,
    *,
    venue: str,
    symbol: str,
    market_type: MarketType,
    action: TradeAction | None = None,
    execution_price: Decimal | None = None,
) -> ExecutionContext:
    """The mandatory check between an approved decision and its order."""
    if context is None:
        raise VenueIntegrityError(
            "execution_context_missing",
            "No execution context accompanies the order",
        )
    if not isinstance(context, ExecutionContext):
        raise VenueIntegrityError(
            "execution_context_missing",
            f"Not an execution context: {type(context).__name__}",
        )
    if context.protocol_version != EXECUTION_CONTEXT_VERSION:
        raise VenueIntegrityError(
            "execution_context_version_unknown",
            f"Unknown execution context version {context.protocol_version}",
        )
    order_venue = _normalize_venue(venue)
    if not order_venue or context.venue != order_venue:
        raise VenueIntegrityError(
            "venue_mismatch",
            f"Price from {context.venue or '<none>'} cannot execute on "
            f"{order_venue or '<none>'}",
        )
    if context.market_type != market_type:
        raise VenueIntegrityError(
            "market_type_mismatch",
            f"{context.market_type.value} context for a "
            f"{market_type.value} order",
        )
    if context.symbol != symbol:
        raise VenueIntegrityError(
            "symbol_mismatch",
            f"Context priced {context.symbol}, order is {symbol}",
        )
    source_identity = PRICE_SOURCE_IDENTITY.get(
        context.price_source.strip().lower()
    )
    if source_identity is None or source_identity[0] != context.venue:
        raise VenueIntegrityError(
            "price_source_venue_mismatch",
            f"Price source {context.price_source or '<empty>'} is not a "
            f"{context.venue} source",
        )
    if source_identity[1] != context.market_type:
        raise VenueIntegrityError(
            "market_type_mismatch",
            f"Price source {context.price_source} is "
            f"{source_identity[1].value}, order is "
            f"{context.market_type.value}",
        )
    if market_type == MarketType.SPOT and not spot_symbol_venue_compatible(
        context.venue, symbol
    ):
        raise VenueIntegrityError(
            "symbol_not_tradable_on_venue",
            f"{symbol} is not a SPOT instrument of {context.venue}",
        )
    if (
        context.quote_currency
        and context.account_currency
        and context.quote_currency != context.account_currency
        and not context.fx
    ):
        raise VenueIntegrityError(
            "fx_reference_missing",
            f"{context.quote_currency} prices without a recorded FX "
            f"reference cannot enter the {context.account_currency} ledger",
        )
    if action is not None or execution_price is not None:
        expected = (
            expected_execution_price(context, action)
            if action is not None
            else None
        )
        if (
            expected is None
            or execution_price is None
            or Decimal(str(execution_price)) != expected
        ):
            raise VenueIntegrityError(
                "execution_price_mismatch",
                f"Execution price {execution_price} is not the context's "
                f"executable price {expected}",
            )
    return context


async def assert_spot_venue_preflight(repository: Any, venue: str) -> None:
    """Start-up guard for colony and realtime execution, both directions.

    Refuses to start when an open SPOT position cannot be priced by the
    active venue (USDC symbols while Kraken is active, anything but
    BTC/USDC/ETH/USDC while OKX is active). The OKX direction also keeps the
    existing cutover guard (FX converter, unsettled SPOT orders).
    """
    venue_key = _normalize_venue(venue)
    if venue_key not in SUPPORTED_VENUES:
        raise VenueIntegrityError(
            "venue_mismatch",
            f"Unsupported SPOT PAPER venue {venue_key or '<empty>'}",
        )
    if venue_key == OKX:
        await repository.assert_okx_paper_cutover_ready()
    await repository.assert_spot_positions_venue_compatible(venue=venue_key)


__all__ = [
    "EXECUTION_CONTEXT_VERSION",
    "decision_venue_columns",
    "venue_instrument_id",
    "ExecutionContext",
    "KRAKEN",
    "KRAKEN_SPOT_RESERVED_QUOTES",
    "OKX",
    "OKX_SPOT_SYMBOLS",
    "PRICE_SOURCE_IDENTITY",
    "SUPPORTED_VENUES",
    "VenueIntegrityError",
    "assert_execution_matches_context",
    "assert_spot_venue_preflight",
    "build_spot_execution_context",
    "expected_execution_price",
    "market_type_for_source",
    "spot_symbol_venue_compatible",
    "venue_for_source",
]
