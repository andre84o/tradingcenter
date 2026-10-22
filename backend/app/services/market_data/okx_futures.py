"""OKX EEA FUTURES (X-Perps) market data and read-only account access.

No order submission and no LIVE authority. The only signed requests are GET
requests to a fixed allow-list of account endpoints.

* Internal futures symbols (``BTC/USD:XPERP``) are separate from spot symbols
  (``BTC/USD`` on Kraken, ``BTC/USDC`` on OKX spot) and resolve to an OKX
  instrument id dynamically from OKX's own instrument list. Contract size,
  tick/lot size, leverage and expiry are read from OKX, never hard-coded.
* Prices stay in the instrument's own price currency. Conversion into the
  USD PAPER ledger is a separate, fail-closed step (phase C).
* Funding is reported as OKX publishes it. An instrument without a published
  funding rate is *not* treated as funding-free unless the operator has
  verified the contract terms (``OKX_FUTURES_FUNDING_MODEL``).

docs/okx-futures-long-short.md, "OKX futures adapter".
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import ROUND_CEILING, ROUND_DOWN, ROUND_FLOOR, Decimal, InvalidOperation
from enum import StrEnum
from typing import Any, Awaitable, Callable, Mapping
from urllib.parse import urlencode

import httpx

from app.domain.trading import PositionSide

ADAPTER_VERSION = "okx-futures-adapter-v1"
DEFAULT_OKX_USER_AGENT = "TradingCenter-ConnectivityCheck/1.0"
REQUEST_TIMEOUT_SECONDS = 10.0
MAX_RATE_LIMIT_RETRIES = 3
RATE_LIMIT_BACKOFF_SECONDS = 0.5
ZERO = Decimal("0")
ONE = Decimal("1")

# Internal futures symbol -> (base asset, OKX ruleType). The OKX instrument
# id is resolved from the live instrument list, not stored here.
FUTURES_SYMBOLS: dict[str, tuple[str, str]] = {
    "BTC/USD:XPERP": ("BTC", "xperp"),
    "ETH/USD:XPERP": ("ETH", "xperp"),
}

PUBLIC_PATHS = frozenset({
    "/api/v5/public/time",
    "/api/v5/public/instruments",
    "/api/v5/public/mark-price",
    "/api/v5/public/funding-rate",
    "/api/v5/public/position-tiers",
    "/api/v5/public/price-limit",
    "/api/v5/market/ticker",
    "/api/v5/market/index-tickers",
    "/api/v5/market/books",
})
ACCOUNT_READ_PATHS = frozenset({
    "/api/v5/account/config",
    "/api/v5/account/instruments",
    "/api/v5/account/trade-fee",
    "/api/v5/account/leverage-info",
    "/api/v5/account/positions",
})


class OKXFuturesError(RuntimeError):
    """Every adapter failure. Messages never contain credentials."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


# Parsing helpers -------------------------------------------------------------


def _decimal(
    value: Any,
    *,
    name: str,
    positive: bool = False,
    allow_empty: bool = False,
) -> Decimal | None:
    if allow_empty and (value is None or str(value).strip() == ""):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise OKXFuturesError(
            "invalid_numeric", f"Invalid OKX numeric value: {name}",
        ) from exc
    if not parsed.is_finite() or (positive and parsed <= ZERO):
        raise OKXFuturesError(
            "invalid_numeric", f"Invalid OKX numeric value: {name}",
        )
    return parsed


def _required(value: Any, *, name: str, positive: bool = False) -> Decimal:
    parsed = _decimal(value, name=name, positive=positive)
    assert parsed is not None
    return parsed


def _time(value: Any, *, name: str, allow_empty: bool = False) -> datetime | None:
    if allow_empty and (value is None or str(value).strip() == ""):
        return None
    try:
        return datetime.fromtimestamp(int(str(value)) / 1000, tz=timezone.utc)
    except (TypeError, ValueError, OverflowError) as exc:
        raise OKXFuturesError(
            "invalid_timestamp", f"Invalid OKX timestamp: {name}",
        ) from exc


def _rows(payload: Any, *, allow_empty: bool = False) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        raise OKXFuturesError("invalid_payload", "OKX returned an invalid payload")
    if str(payload.get("code")) != "0":
        raise OKXFuturesError(
            f"okx_code_{payload.get('code')}",
            f"OKX request failed: code={payload.get('code')} "
            f"msg={str(payload.get('msg', ''))[:160]}",
        )
    data = payload.get("data")
    if not isinstance(data, list) or (not data and not allow_empty):
        raise OKXFuturesError("empty_data", "OKX returned no data")
    return [row for row in data if isinstance(row, dict)]


# Symbols and instrument metadata --------------------------------------------


def futures_symbol_spec(symbol: str) -> tuple[str, str]:
    try:
        return FUTURES_SYMBOLS[str(symbol).strip().upper()]
    except KeyError as exc:
        raise OKXFuturesError(
            "unsupported_futures_symbol",
            f"Unsupported OKX futures symbol: {symbol}",
        ) from exc


@dataclass(frozen=True)
class FuturesInstrumentSpec:
    internal_symbol: str
    instrument_id: str
    instrument_family: str
    rule_type: str
    state: str
    contract_type: str
    contract_value: Decimal
    contract_value_currency: str
    contract_multiplier: Decimal
    settle_currency: str
    tick_size: Decimal
    lot_size: Decimal
    min_size: Decimal
    max_leverage: Decimal | None
    listed_at: datetime | None
    expires_at: datetime | None
    raw: Mapping[str, Any] = field(compare=False, repr=False)
    # OKX fee group (``groupId``); only the account instrument view has it.
    fee_group_id: str | None = None

    @property
    def base_asset(self) -> str:
        return futures_symbol_spec(self.internal_symbol)[0]

    @property
    def price_currency(self) -> str:
        """Currency the instrument is priced in (``BTC-USD_…`` -> ``USD``).

        Taken from the instrument family; the settlement currency is a
        separate fact (``settle_currency``) and the two are never assumed
        equal.
        """
        family = self.instrument_family or self.instrument_id
        pair = family.split("_", 1)[0]
        parts = pair.split("-")
        return parts[1] if len(parts) >= 2 else ""

    @property
    def metadata_fingerprint(self) -> str:
        """Hash of every field that changes contract math or eligibility."""
        payload = {
            "adapter_version": ADAPTER_VERSION,
            "instrument_id": self.instrument_id,
            "instrument_family": self.instrument_family,
            "rule_type": self.rule_type,
            "state": self.state,
            "contract_type": self.contract_type,
            "contract_value": str(self.contract_value),
            "contract_value_currency": self.contract_value_currency,
            "contract_multiplier": str(self.contract_multiplier),
            "settle_currency": self.settle_currency,
            "tick_size": str(self.tick_size),
            "lot_size": str(self.lot_size),
            "min_size": str(self.min_size),
            "max_leverage": (
                str(self.max_leverage) if self.max_leverage is not None else None
            ),
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "fee_group_id": self.fee_group_id,
        }
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True).encode("utf-8")
        ).hexdigest()

    def snapshot_row(self, *, observed_at: datetime) -> dict[str, Any]:
        return {
            "venue": "okx",
            "internal_symbol": self.internal_symbol,
            "instrument_id": self.instrument_id,
            "instrument_family": self.instrument_family or None,
            "rule_type": self.rule_type,
            "state": self.state,
            "contract_type": self.contract_type,
            "contract_value": self.contract_value,
            "contract_value_currency": self.contract_value_currency,
            "contract_multiplier": self.contract_multiplier,
            "settle_currency": self.settle_currency,
            "tick_size": self.tick_size,
            "lot_size": self.lot_size,
            "min_size": self.min_size,
            "max_leverage": self.max_leverage,
            "listed_at": self.listed_at,
            "expires_at": self.expires_at,
            "metadata_fingerprint": self.metadata_fingerprint,
            "raw": dict(self.raw),
            "observed_at": observed_at,
        }


def parse_instrument(internal_symbol: str, row: Mapping[str, Any]) -> FuturesInstrumentSpec:
    futures_symbol_spec(internal_symbol)
    if str(row.get("instType", "")).upper() != "FUTURES":
        raise OKXFuturesError("not_futures", "OKX instrument is not FUTURES")
    contract_type = str(row.get("ctType", "")).strip().lower()
    if contract_type not in {"linear", "inverse"}:
        raise OKXFuturesError(
            "unknown_contract_type",
            f"Unknown OKX contract type: {contract_type or '<empty>'}",
        )
    instrument_id = str(row.get("instId", "")).strip()
    settle = str(row.get("settleCcy", "")).strip().upper()
    value_ccy = str(row.get("ctValCcy", "")).strip().upper()
    if not instrument_id or not settle or not value_ccy:
        raise OKXFuturesError(
            "incomplete_instrument",
            "OKX instrument lacks instId, settleCcy or ctValCcy",
        )
    lever = _decimal(row.get("lever"), name="lever", allow_empty=True)
    return FuturesInstrumentSpec(
        internal_symbol=internal_symbol,
        instrument_id=instrument_id,
        instrument_family=str(row.get("instFamily") or row.get("uly") or ""),
        rule_type=str(row.get("ruleType", "")).strip().lower(),
        state=str(row.get("state", "")).strip().lower(),
        contract_type=contract_type,
        contract_value=_required(row.get("ctVal"), name="ctVal", positive=True),
        contract_value_currency=value_ccy,
        contract_multiplier=(
            _decimal(row.get("ctMult"), name="ctMult", positive=True, allow_empty=True)
            or ONE
        ),
        settle_currency=settle,
        tick_size=_required(row.get("tickSz"), name="tickSz", positive=True),
        lot_size=_required(row.get("lotSz"), name="lotSz", positive=True),
        min_size=_required(row.get("minSz"), name="minSz", positive=True),
        max_leverage=lever if lever is not None and lever >= ONE else None,
        listed_at=_time(row.get("listTime"), name="listTime", allow_empty=True),
        expires_at=_time(row.get("expTime"), name="expTime", allow_empty=True),
        raw=dict(row),
        fee_group_id=str(row.get("groupId") or "").strip() or None,
    )


def resolve_instrument(
    internal_symbol: str,
    rows: list[Mapping[str, Any]],
    *,
    pinned_instrument_id: str | None = None,
) -> FuturesInstrumentSpec:
    """Pick the one live instrument for an internal symbol.

    Matches OKX's ``ruleType`` and the base asset in ``instFamily``/``instId``.
    Zero or several live matches fail closed; a pin must itself be one of the
    live matches.
    """
    base, rule_type = futures_symbol_spec(internal_symbol)
    prefix = f"{base}-"
    matches = []
    for row in rows:
        if str(row.get("ruleType", "")).lower() != rule_type:
            continue
        if str(row.get("state", "")).lower() != "live":
            continue
        family = str(row.get("instFamily") or row.get("uly") or "")
        inst_id = str(row.get("instId", ""))
        if family.startswith(prefix) or inst_id.startswith(prefix):
            matches.append(row)
    if pinned_instrument_id:
        matches = [
            row for row in matches if row.get("instId") == pinned_instrument_id
        ]
        if not matches:
            raise OKXFuturesError(
                "pinned_instrument_not_live",
                f"Pinned OKX instrument is not a live {rule_type} instrument: "
                f"{pinned_instrument_id}",
            )
    if not matches:
        raise OKXFuturesError(
            "no_live_instrument",
            f"No live OKX {rule_type} instrument for {internal_symbol}",
        )
    if len(matches) > 1:
        raise OKXFuturesError(
            "ambiguous_instrument",
            f"{len(matches)} live OKX {rule_type} instruments for "
            f"{internal_symbol}; pin one explicitly",
        )
    return parse_instrument(internal_symbol, matches[0])


def contract_model_blockers(
    spec: FuturesInstrumentSpec,
    *,
    verified_settle_currencies: frozenset[str],
    now: datetime,
    min_days_to_expiry: int = 30,
) -> list[str]:
    """Reasons this instrument cannot be priced by the v1 PAPER model.

    v1 supports one model only: a linear contract whose value is denominated
    in the base asset, settled in a currency the operator has verified for
    the USD PAPER ledger. Anything else fails closed until the model is
    extended explicitly.
    """
    blockers: list[str] = []
    if spec.state != "live":
        blockers.append("instrument_not_live")
    if spec.contract_type != "linear":
        blockers.append("contract_type_not_supported")
    if spec.contract_value_currency != spec.base_asset:
        blockers.append("contract_value_currency_not_base")
    if spec.settle_currency not in verified_settle_currencies:
        blockers.append("settle_currency_not_verified")
    if spec.expires_at is not None:
        remaining = (spec.expires_at - now).total_seconds() / 86400
        if remaining < min_days_to_expiry:
            blockers.append("instrument_near_expiry")
    return blockers


def reconcile_account_instrument(
    public: FuturesInstrumentSpec,
    account: FuturesInstrumentSpec | None,
) -> dict[str, Any]:
    """Settlement currency and fee group as they apply to *this* account.

    OKX's public instrument list and the signed account view can disagree:
    verified 2026-10-22, the public list reports ``settleCcy=USD`` for the
    X-Perps while the account view reports ``USDC``. The account view is what
    this account settles in, so it is authoritative; without it settlement is
    unverified. The contract terms that drive the math must agree in both
    views, otherwise the instrument is blocked.
    """
    result: dict[str, Any] = {
        "public_settle_currency": public.settle_currency,
        "account_settle_currency": account.settle_currency if account else None,
        "settle_currency": None,
        "fee_group_id": None,
        "blockers": [],
    }
    if account is None:
        result["blockers"].append("account_instrument_view_missing")
        return result
    if account.instrument_id != public.instrument_id:
        raise OKXFuturesError(
            "instrument_mismatch",
            "Account instrument differs from the public instrument",
        )
    for name in (
        "contract_type",
        "contract_value",
        "contract_value_currency",
        "contract_multiplier",
    ):
        if getattr(public, name) != getattr(account, name):
            result["blockers"].append(f"contract_terms_disagree:{name}")
    result["settle_currency"] = account.settle_currency
    result["fee_group_id"] = account.fee_group_id
    if account.fee_group_id is None:
        result["blockers"].append("fee_group_missing")
    return result


def fee_bps_for_group(
    trade_fee_rows: list[Mapping[str, Any]],
    group_id: str | None,
) -> dict[str, Decimal]:
    """Maker/taker fee in bps for an OKX fee group.

    OKX reports a fee paid as a negative rate (``-0.0005`` = 5 bps paid) and a
    rebate as a positive one; this returns the cost in bps (a rebate becomes a
    negative cost). A missing group or rate raises: an unknown fee blocks
    PAPER futures execution rather than being guessed.
    """
    if not group_id:
        raise OKXFuturesError("fee_group_missing", "Instrument has no OKX fee group")
    for row in trade_fee_rows:
        for group in row.get("feeGroup") or []:
            if not isinstance(group, Mapping):
                continue
            if str(group.get("groupId")) != str(group_id):
                continue
            maker = _decimal(group.get("maker"), name="maker", allow_empty=True)
            taker = _decimal(group.get("taker"), name="taker", allow_empty=True)
            if maker is None or taker is None:
                raise OKXFuturesError(
                    "fee_rate_missing", "OKX fee group has no maker/taker rate",
                )
            return {
                "maker_fee_bps": -maker * Decimal("10000"),
                "taker_fee_bps": -taker * Decimal("10000"),
            }
    raise OKXFuturesError(
        "fee_group_not_found", f"OKX fee group {group_id} not in trade-fee response",
    )


# Contract math (linear, base-denominated contract value) --------------------


def base_quantity_for_contracts(
    spec: FuturesInstrumentSpec,
    contracts: Decimal,
) -> Decimal:
    if spec.contract_type != "linear":
        raise OKXFuturesError(
            "contract_type_not_supported",
            "Contract math is implemented for linear contracts only",
        )
    if contracts < ZERO:
        raise OKXFuturesError("negative_contracts", "Contracts cannot be negative")
    return contracts * spec.contract_value * spec.contract_multiplier


def contracts_for_base_quantity(
    spec: FuturesInstrumentSpec,
    base_quantity: Decimal,
) -> Decimal:
    """Largest whole multiple of ``lotSz`` not above ``base_quantity``.

    Returns 0 when that is below ``minSz``: rounding up would exceed the
    requested (risk-approved) size.
    """
    per_contract = base_quantity_for_contracts(spec, ONE)
    if base_quantity <= ZERO:
        return ZERO
    raw = base_quantity / per_contract
    lots = (raw / spec.lot_size).to_integral_value(rounding=ROUND_DOWN)
    contracts = lots * spec.lot_size
    if contracts < spec.min_size:
        return ZERO
    return contracts


def notional_for_contracts(
    spec: FuturesInstrumentSpec,
    contracts: Decimal,
    price: Decimal,
) -> Decimal:
    if price <= ZERO:
        raise OKXFuturesError("invalid_price", "Price must be positive")
    return base_quantity_for_contracts(spec, contracts) * price


def round_price_to_tick(
    spec: FuturesInstrumentSpec,
    price: Decimal,
    *,
    conservative_for: PositionSide,
    adds_exposure: bool,
) -> Decimal:
    """Round a fill price to the tick, against the trader.

    Buying (LONG adds, SHORT reduces) rounds up; selling rounds down.
    """
    buys = (conservative_for is PositionSide.LONG) == adds_exposure
    ticks = (price / spec.tick_size).to_integral_value(
        rounding=ROUND_CEILING if buys else ROUND_FLOOR
    )
    return ticks * spec.tick_size


# Market observations -------------------------------------------------------


class FundingStatus(StrEnum):
    RATE_PUBLISHED = "rate_published"
    NO_RATE_PUBLISHED = "no_rate_published"
    REQUEST_FAILED = "request_failed"


class FundingModel(StrEnum):
    """What the PAPER model may assume about funding (decision 2)."""

    NONE_VERIFIED = "none_verified"
    PERIODIC_VERIFIED = "periodic_verified"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class FundingObservation:
    status: FundingStatus
    rate: Decimal | None = None
    next_funding_at: datetime | None = None
    detail: str = ""


def parse_funding(instrument_id: str, payload: Any) -> FundingObservation:
    """A missing rate is ``NO_RATE_PUBLISHED``, never "no funding"."""
    if not isinstance(payload, dict):
        return FundingObservation(FundingStatus.REQUEST_FAILED, detail="invalid_payload")
    if str(payload.get("code")) != "0":
        return FundingObservation(
            FundingStatus.NO_RATE_PUBLISHED,
            detail=f"okx_code_{payload.get('code')}",
        )
    rows = [row for row in payload.get("data") or [] if isinstance(row, dict)]
    if not rows:
        return FundingObservation(FundingStatus.NO_RATE_PUBLISHED, detail="empty_data")
    row = rows[0]
    if row.get("instId") != instrument_id:
        raise OKXFuturesError("instrument_mismatch", "OKX funding instrument mismatch")
    rate = _decimal(row.get("fundingRate"), name="fundingRate", allow_empty=True)
    if rate is None:
        return FundingObservation(FundingStatus.NO_RATE_PUBLISHED, detail="empty_rate")
    return FundingObservation(
        FundingStatus.RATE_PUBLISHED,
        rate=rate,
        next_funding_at=_time(
            row.get("fundingTime") or row.get("nextFundingTime"),
            name="fundingTime",
            allow_empty=True,
        ),
    )


def resolve_funding_model(
    observation: FundingObservation,
    *,
    operator_verified_model: str,
) -> FundingModel:
    """Combine OKX's response with the operator's verified contract terms.

    Only a verified model that agrees with what OKX publishes is usable; a
    disagreement or a missing verification is ``UNKNOWN``, which blocks
    PAPER futures execution (decision 2).
    """
    verified = str(operator_verified_model or "").strip().lower()
    if verified == "none":
        if observation.status is FundingStatus.NO_RATE_PUBLISHED:
            return FundingModel.NONE_VERIFIED
        return FundingModel.UNKNOWN
    if verified == "periodic":
        if observation.status is FundingStatus.RATE_PUBLISHED:
            return FundingModel.PERIODIC_VERIFIED
        return FundingModel.UNKNOWN
    return FundingModel.UNKNOWN


@dataclass(frozen=True)
class PositionTier:
    tier: int
    min_size: Decimal
    max_size: Decimal
    maintenance_margin_rate: Decimal
    initial_margin_rate: Decimal | None
    max_leverage: Decimal | None


def parse_position_tiers(payload: Any) -> list[PositionTier]:
    tiers = []
    for row in _rows(payload):
        tiers.append(
            PositionTier(
                tier=int(str(row.get("tier", "0")) or 0),
                min_size=_required(row.get("minSz"), name="minSz"),
                max_size=_required(row.get("maxSz"), name="maxSz", positive=True),
                maintenance_margin_rate=_required(
                    row.get("mmr"), name="mmr", positive=True,
                ),
                initial_margin_rate=_decimal(
                    row.get("imr"), name="imr", positive=True, allow_empty=True,
                ),
                max_leverage=_decimal(
                    row.get("maxLever"), name="maxLever", positive=True,
                    allow_empty=True,
                ),
            )
        )
    tiers.sort(key=lambda tier: tier.min_size)
    for previous, current in zip(tiers, tiers[1:]):
        if current.min_size < previous.max_size and current.min_size != previous.max_size:
            raise OKXFuturesError("overlapping_tiers", "OKX position tiers overlap")
    return tiers


def maintenance_margin_rate_for(
    tiers: list[PositionTier],
    contracts: Decimal,
) -> Decimal:
    for tier in tiers:
        if tier.min_size <= contracts <= tier.max_size:
            return tier.maintenance_margin_rate
    raise OKXFuturesError(
        "size_outside_position_tiers",
        "Position size is outside the published OKX position tiers",
    )


@dataclass(frozen=True)
class FuturesMarketSnapshot:
    internal_symbol: str
    instrument_id: str
    price_currency: str
    mark_price: Decimal
    mark_observed_at: datetime
    index_price: Decimal | None
    index_observed_at: datetime | None
    last_price: Decimal | None
    bid_price: Decimal | None
    ask_price: Decimal | None
    quote_observed_at: datetime | None
    funding: FundingObservation
    observed_at: datetime
    source: str = "okx_rest_public"

    def snapshot_row(self, *, quality: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "venue": "okx",
            "internal_symbol": self.internal_symbol,
            "instrument_id": self.instrument_id,
            "price_currency": self.price_currency,
            "mark_price": self.mark_price,
            "mark_observed_at": self.mark_observed_at,
            "index_price": self.index_price,
            "index_observed_at": self.index_observed_at,
            "last_price": self.last_price,
            "bid_price": self.bid_price,
            "ask_price": self.ask_price,
            "quote_observed_at": self.quote_observed_at,
            "funding_status": self.funding.status.value,
            "funding_rate": self.funding.rate,
            "next_funding_at": self.funding.next_funding_at,
            "source": self.source,
            "quality": dict(quality),
            "observed_at": self.observed_at,
        }


def parse_mark_price(instrument_id: str, payload: Any) -> tuple[Decimal, datetime]:
    row = _rows(payload)[0]
    if row.get("instId") != instrument_id:
        raise OKXFuturesError("instrument_mismatch", "OKX mark price instrument mismatch")
    return (
        _required(row.get("markPx"), name="markPx", positive=True),
        _time(row.get("ts"), name="ts"),
    )


def parse_index_ticker(index_id: str, payload: Any) -> tuple[Decimal, datetime]:
    row = _rows(payload)[0]
    if row.get("instId") != index_id:
        raise OKXFuturesError("instrument_mismatch", "OKX index instrument mismatch")
    return (
        _required(row.get("idxPx"), name="idxPx", positive=True),
        _time(row.get("ts"), name="ts"),
    )


def parse_futures_ticker(
    instrument_id: str,
    payload: Any,
) -> tuple[Decimal, Decimal, Decimal, datetime]:
    row = _rows(payload)[0]
    if row.get("instId") != instrument_id:
        raise OKXFuturesError("instrument_mismatch", "OKX ticker instrument mismatch")
    last = _required(row.get("last"), name="last", positive=True)
    bid = _required(row.get("bidPx"), name="bidPx", positive=True)
    ask = _required(row.get("askPx"), name="askPx", positive=True)
    if ask < bid:
        raise OKXFuturesError("crossed_book", "OKX ticker bid is above ask")
    return last, bid, ask, _time(row.get("ts"), name="ts")


def parse_futures_order_book(
    instrument_id: str,
    payload: Any,
    *,
    levels: int,
) -> dict[str, Any]:
    row = _rows(payload)[0]

    def side(raw: Any) -> list[dict[str, Decimal]]:
        if not isinstance(raw, list):
            raise OKXFuturesError("invalid_book", "OKX order book side is invalid")
        parsed = []
        for level in raw[:levels]:
            if not isinstance(level, list) or len(level) < 2:
                raise OKXFuturesError("invalid_book", "OKX order book level is invalid")
            parsed.append({
                "price": _required(level[0], name="book_price", positive=True),
                # Size in contracts, as OKX publishes it for derivatives.
                "contracts": _required(level[1], name="book_size", positive=True),
            })
        return parsed

    bids = side(row.get("bids"))
    asks = side(row.get("asks"))
    if not bids or not asks:
        raise OKXFuturesError("empty_book", "OKX order book is empty")
    if bids[0]["price"] > asks[0]["price"]:
        raise OKXFuturesError("crossed_book", "OKX order book is crossed")
    return {
        "instrument_id": instrument_id,
        "bids": bids,
        "asks": asks,
        "observed_at": _time(row.get("ts"), name="ts"),
    }


def index_id_for(spec: FuturesInstrumentSpec) -> str:
    """``BTC-USD_UM`` -> ``BTC-USD``: the index the contract tracks."""
    family = spec.instrument_family or spec.instrument_id
    return family.split("_", 1)[0]


def assess_market_quality(
    snapshot: FuturesMarketSnapshot,
    *,
    now: datetime,
    max_age_seconds: Decimal,
    max_mark_mid_divergence_bps: Decimal = Decimal("100"),
    max_clock_skew_seconds: Decimal = Decimal("5"),
) -> dict[str, Any]:
    """Freshness and consistency checks. ``usable`` false blocks entries."""
    blockers: list[str] = []

    def age(at: datetime | None) -> Decimal | None:
        if at is None:
            return None
        return Decimal(str((now - at).total_seconds()))

    mark_age = age(snapshot.mark_observed_at)
    quote_age = age(snapshot.quote_observed_at)
    if mark_age is None:
        blockers.append("mark_price_missing")
    elif mark_age < -max_clock_skew_seconds:
        blockers.append("mark_price_from_future")
    elif mark_age > max_age_seconds:
        blockers.append("mark_price_stale")
    if snapshot.bid_price is None or snapshot.ask_price is None or quote_age is None:
        blockers.append("bid_ask_missing")
    elif quote_age < -max_clock_skew_seconds:
        blockers.append("bid_ask_from_future")
    elif quote_age > max_age_seconds:
        blockers.append("bid_ask_stale")
    divergence_bps = None
    if snapshot.bid_price is not None and snapshot.ask_price is not None:
        mid = (snapshot.bid_price + snapshot.ask_price) / 2
        divergence_bps = abs(snapshot.mark_price - mid) / mid * Decimal("10000")
        if divergence_bps > max_mark_mid_divergence_bps:
            blockers.append("mark_mid_divergence")
    if snapshot.funding.status is FundingStatus.REQUEST_FAILED:
        blockers.append("funding_request_failed")
    return {
        "version": ADAPTER_VERSION,
        "usable": not blockers,
        "blockers": blockers,
        "mark_age_seconds": str(mark_age) if mark_age is not None else None,
        "quote_age_seconds": str(quote_age) if quote_age is not None else None,
        "mark_mid_divergence_bps": (
            str(divergence_bps.quantize(Decimal("0.01")))
            if divergence_bps is not None
            else None
        ),
        "max_age_seconds": str(max_age_seconds),
    }


# HTTP clients --------------------------------------------------------------

Sleep = Callable[[float], Awaitable[None]]


class _OKXHttp:
    def __init__(
        self,
        *,
        base_url: str,
        user_agent: str,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Sleep = asyncio.sleep,
        timeout_seconds: float = REQUEST_TIMEOUT_SECONDS,
    ) -> None:
        if not base_url.startswith("https://"):
            raise OKXFuturesError("insecure_base_url", "OKX base URL must use https")
        if not user_agent.strip():
            raise OKXFuturesError("missing_user_agent", "OKX User-Agent is required")
        self.base_url = base_url.rstrip("/")
        self.user_agent = user_agent.strip()
        self._transport = transport
        self._sleep = sleep
        self._timeout = timeout_seconds

    async def _request(
        self,
        path: str,
        params: Mapping[str, str] | None,
        *,
        allowed: frozenset[str],
        signer: Callable[[str], dict[str, str]] | None = None,
    ) -> Any:
        if path not in allowed:
            raise OKXFuturesError("path_not_allowed", f"OKX path not allow-listed: {path}")
        query = urlencode(dict(params or {}))
        request_path = f"{path}?{query}" if query else path
        attempt = 0
        while True:
            headers = {
                "Accept": "application/json",
                "User-Agent": self.user_agent,
            }
            if signer is not None:
                headers.update(signer(request_path))
            try:
                async with httpx.AsyncClient(
                    timeout=self._timeout, transport=self._transport,
                ) as client:
                    response = await client.get(
                        f"{self.base_url}{request_path}", headers=headers,
                    )
            except httpx.TimeoutException as exc:
                raise OKXFuturesError("timeout", f"OKX request timed out: {path}") from exc
            except httpx.HTTPError as exc:
                raise OKXFuturesError(
                    "transport_error", f"OKX request failed: {path}",
                ) from exc
            try:
                payload = response.json()
            except ValueError:
                payload = None
            code = str(payload.get("code")) if isinstance(payload, dict) else None
            if response.status_code == 429 or code == "50011":
                if attempt >= MAX_RATE_LIMIT_RETRIES:
                    raise OKXFuturesError("rate_limited", f"OKX rate limit: {path}")
                attempt += 1
                await self._sleep(RATE_LIMIT_BACKOFF_SECONDS * (2 ** attempt))
                continue
            if response.status_code != 200 or payload is None:
                raise OKXFuturesError(
                    f"http_{response.status_code}",
                    f"OKX request failed: {path} http={response.status_code}",
                )
            return payload


class OKXFuturesPublicClient(_OKXHttp):
    async def fetch_instruments(self) -> list[dict[str, Any]]:
        payload = await self._request(
            "/api/v5/public/instruments", {"instType": "FUTURES"},
            allowed=PUBLIC_PATHS,
        )
        return _rows(payload)

    async def resolve(
        self,
        internal_symbol: str,
        *,
        pinned_instrument_id: str | None = None,
    ) -> FuturesInstrumentSpec:
        return resolve_instrument(
            internal_symbol,
            await self.fetch_instruments(),
            pinned_instrument_id=pinned_instrument_id,
        )

    async def fetch_position_tiers(
        self,
        spec: FuturesInstrumentSpec,
        *,
        margin_mode: str = "isolated",
    ) -> list[PositionTier]:
        if margin_mode not in {"isolated", "cross"}:
            raise OKXFuturesError("invalid_margin_mode", "margin mode must be isolated or cross")
        params = {"instType": "FUTURES", "tdMode": margin_mode}
        if spec.instrument_family:
            params["instFamily"] = spec.instrument_family
        payload = await self._request(
            "/api/v5/public/position-tiers", params, allowed=PUBLIC_PATHS,
        )
        return parse_position_tiers(payload)

    async def fetch_order_book(
        self,
        spec: FuturesInstrumentSpec,
        *,
        levels: int = 5,
    ) -> dict[str, Any]:
        if not 1 <= levels <= 400:
            raise OKXFuturesError("invalid_depth", "order book depth must be 1..400")
        payload = await self._request(
            "/api/v5/market/books",
            {"instId": spec.instrument_id, "sz": str(levels)},
            allowed=PUBLIC_PATHS,
        )
        return parse_futures_order_book(spec.instrument_id, payload, levels=levels)

    async def fetch_market_snapshot(
        self,
        spec: FuturesInstrumentSpec,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> FuturesMarketSnapshot:
        mark, mark_at = parse_mark_price(
            spec.instrument_id,
            await self._request(
                "/api/v5/public/mark-price",
                {"instType": "FUTURES", "instId": spec.instrument_id},
                allowed=PUBLIC_PATHS,
            ),
        )
        last, bid, ask, quote_at = parse_futures_ticker(
            spec.instrument_id,
            await self._request(
                "/api/v5/market/ticker",
                {"instId": spec.instrument_id},
                allowed=PUBLIC_PATHS,
            ),
        )
        index_price: Decimal | None = None
        index_at: datetime | None = None
        index_id = index_id_for(spec)
        try:
            index_price, index_at = parse_index_ticker(
                index_id,
                await self._request(
                    "/api/v5/market/index-tickers",
                    {"instId": index_id},
                    allowed=PUBLIC_PATHS,
                ),
            )
        except OKXFuturesError:
            # The index is context, not a pricing input; its absence is
            # recorded as a null, not as a guessed price.
            index_price, index_at = None, None
        try:
            funding_payload = await self._request(
                "/api/v5/public/funding-rate",
                {"instId": spec.instrument_id},
                allowed=PUBLIC_PATHS,
            )
            funding = parse_funding(spec.instrument_id, funding_payload)
        except OKXFuturesError as exc:
            funding = FundingObservation(FundingStatus.REQUEST_FAILED, detail=exc.code)
        return FuturesMarketSnapshot(
            internal_symbol=spec.internal_symbol,
            instrument_id=spec.instrument_id,
            price_currency=spec.price_currency,
            mark_price=mark,
            mark_observed_at=mark_at,
            index_price=index_price,
            index_observed_at=index_at,
            last_price=last,
            bid_price=bid,
            ask_price=ask,
            quote_observed_at=quote_at,
            funding=funding,
            observed_at=now(),
        )


@dataclass(frozen=True)
class OKXReadOnlyCredentials:
    api_key: str = field(repr=False)
    secret: str = field(repr=False)
    passphrase: str = field(repr=False)

    def __post_init__(self) -> None:
        if not (self.api_key and self.secret and self.passphrase):
            raise OKXFuturesError(
                "missing_credentials",
                "OKX read-only credentials are incomplete",
            )

    def __repr__(self) -> str:
        return "OKXReadOnlyCredentials(<redacted>)"

    def redact(self, text: str) -> str:
        for value in (self.secret, self.passphrase, self.api_key):
            if value:
                text = text.replace(value, "[REDACTED]")
        return text


def okx_signature(
    *,
    secret: str,
    timestamp: str,
    method: str,
    request_path: str,
    body: str = "",
) -> str:
    message = f"{timestamp}{method.upper()}{request_path}{body}"
    return base64.b64encode(
        hmac.new(secret.encode(), message.encode(), hashlib.sha256).digest()
    ).decode("ascii")


def _okx_timestamp(now: datetime) -> str:
    return now.astimezone(timezone.utc).isoformat(
        timespec="milliseconds"
    ).replace("+00:00", "Z")


class OKXReadOnlyAccountClient(_OKXHttp):
    """Signed GET requests to read-only account endpoints only.

    There is no method for any other HTTP verb or path. Errors are re-raised
    with credential values scrubbed.
    """

    def __init__(
        self,
        *,
        credentials: OKXReadOnlyCredentials,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._credentials = credentials
        self._clock = clock

    def _signer(self, request_path: str) -> dict[str, str]:
        timestamp = _okx_timestamp(self._clock())
        return {
            "OK-ACCESS-KEY": self._credentials.api_key,
            "OK-ACCESS-SIGN": okx_signature(
                secret=self._credentials.secret,
                timestamp=timestamp,
                method="GET",
                request_path=request_path,
            ),
            "OK-ACCESS-TIMESTAMP": timestamp,
            "OK-ACCESS-PASSPHRASE": self._credentials.passphrase,
        }

    async def _get_rows(
        self,
        path: str,
        params: Mapping[str, str] | None = None,
        *,
        allow_empty: bool = False,
    ) -> list[dict[str, Any]]:
        try:
            payload = await self._request(
                path, params, allowed=ACCOUNT_READ_PATHS, signer=self._signer,
            )
            return _rows(payload, allow_empty=allow_empty)
        except OKXFuturesError as exc:
            raise OKXFuturesError(
                exc.code, self._credentials.redact(str(exc)),
            ) from None

    async def fetch_account_mode(self) -> dict[str, str]:
        row = (await self._get_rows("/api/v5/account/config"))[0]
        # Mode fields only; uid, label and IP are dropped.
        return {
            key: str(row.get(key))
            for key in ("acctLv", "posMode", "perm")
            if key in row
        }

    async def fetch_account_instrument(
        self,
        spec: FuturesInstrumentSpec,
    ) -> FuturesInstrumentSpec:
        rows = await self._get_rows(
            "/api/v5/account/instruments",
            {"instType": "FUTURES", "instId": spec.instrument_id},
        )
        return parse_instrument(spec.internal_symbol, rows[0])

    async def fetch_trade_fee_rows(
        self,
        spec: FuturesInstrumentSpec,
    ) -> list[dict[str, Any]]:
        """Trade-fee rows (fee level, groups, rates) for the instrument family.

        Use ``fee_bps_for_group`` with the account instrument's fee group;
        the top-level maker/taker fields can be empty for X-Perps.
        """
        params = {"instType": "FUTURES"}
        if spec.instrument_family:
            params["instFamily"] = spec.instrument_family
        rows = await self._get_rows("/api/v5/account/trade-fee", params)
        keep = (
            "level", "category", "ruleType", "feeGroup", "maker", "taker",
            "makerU", "takerU", "makerUSDC", "takerUSDC", "delivery", "ts",
        )
        return [{key: row.get(key) for key in keep if key in row} for row in rows]

    async def count_open_futures_positions(self) -> int:
        rows = await self._get_rows(
            "/api/v5/account/positions",
            {"instType": "FUTURES"},
            allow_empty=True,
        )
        return len(rows)


def read_only_credentials_from_settings(settings: Any) -> OKXReadOnlyCredentials:
    def secret_value(value: Any) -> str:
        getter = getattr(value, "get_secret_value", None)
        return str(getter() if callable(getter) else value or "")

    return OKXReadOnlyCredentials(
        api_key=secret_value(settings.okx_readonly_api_key),
        secret=secret_value(settings.okx_readonly_api_secret),
        passphrase=secret_value(settings.okx_readonly_api_passphrase),
    )


__all__ = [
    "ACCOUNT_READ_PATHS",
    "ADAPTER_VERSION",
    "DEFAULT_OKX_USER_AGENT",
    "FUTURES_SYMBOLS",
    "FundingModel",
    "FundingObservation",
    "FundingStatus",
    "FuturesInstrumentSpec",
    "FuturesMarketSnapshot",
    "OKXFuturesError",
    "OKXFuturesPublicClient",
    "OKXReadOnlyAccountClient",
    "OKXReadOnlyCredentials",
    "PUBLIC_PATHS",
    "PositionTier",
    "assess_market_quality",
    "base_quantity_for_contracts",
    "contract_model_blockers",
    "fee_bps_for_group",
    "reconcile_account_instrument",
    "contracts_for_base_quantity",
    "futures_symbol_spec",
    "index_id_for",
    "maintenance_margin_rate_for",
    "notional_for_contracts",
    "okx_signature",
    "parse_funding",
    "parse_futures_order_book",
    "parse_futures_ticker",
    "parse_index_ticker",
    "parse_instrument",
    "parse_mark_price",
    "parse_position_tiers",
    "read_only_credentials_from_settings",
    "resolve_funding_model",
    "resolve_instrument",
    "round_price_to_tick",
]
