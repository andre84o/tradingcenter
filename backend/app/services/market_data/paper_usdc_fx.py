"""Conservative USDC/USD valuation for *simulated* USD-denominated PAPER.

OKX BTC/USDC prices stay natively denominated in USDC in market history.
Only PAPER risk/positions/fills receive converted USD reference prices.
A public Kraken USDC/USD quote is an independent FX reference, not an
execution venue. If it is stale, illiquid, wide, or depegged, fail closed.
No real-money trade or currency transfer is implemented here.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx


class QuoteConversionError(RuntimeError):
    pass


MIN_USDC_USD = Decimal("0.985")
MAX_USDC_USD = Decimal("1.015")
MAX_SPREAD_BPS = Decimal("30")
MIN_24H_BASE_VOLUME = Decimal("1000")
MAX_CACHE_SECONDS = 8.0
ZERO = Decimal("0")


def _price(value: Any) -> Decimal:
    try:
        number = Decimal(str(value))
    except (TypeError, ValueError, InvalidOperation) as exc:
        raise QuoteConversionError("Invalid USDC/USD FX or market price") from exc
    if not number.is_finite() or number <= ZERO:
        raise QuoteConversionError("Invalid USDC/USD FX or market price")
    return number


@dataclass(frozen=True)
class USDCUSDQuote:
    bid: Decimal
    ask: Decimal
    observed_at: datetime
    source: str = "kraken_public_USDCUSD"

    def __post_init__(self) -> None:
        bid, ask = _price(self.bid), _price(self.ask)
        if not MIN_USDC_USD <= bid <= ask <= MAX_USDC_USD:
            raise QuoteConversionError("USDC/USD depeg or crossed FX quote")
        mid = (bid + ask) / 2
        if (ask - bid) / mid * Decimal("10000") > MAX_SPREAD_BPS:
            raise QuoteConversionError("USDC/USD spread exceeds safety cap")
        if (
            self.observed_at.tzinfo is None
            or self.observed_at > datetime.now(timezone.utc)
        ):
            raise QuoteConversionError("Invalid FX quote timestamp")


def parse_kraken_usdcusd_ticker(payload: Any) -> USDCUSDQuote:
    if not isinstance(payload, dict) or payload.get("error"):
        raise QuoteConversionError("USDC/USD oracle returned an error")
    data = payload.get("result")
    if not isinstance(data, dict) or not data:
        raise QuoteConversionError("USDC/USD oracle is empty")
    # Kraken's result key can be normalized by its API. Never pick a
    # different market if multiple results are returned.
    if len(data) != 1:
        raise QuoteConversionError("Unexpected USDC/USD oracle instruments")
    item = next(iter(data.values()))
    if not isinstance(item, dict):
        raise QuoteConversionError("Invalid USDC/USD oracle ticker")
    try:
        bid = _price(item["b"][0])
        ask = _price(item["a"][0])
        volume_24h = _price(item["v"][1])
    except (KeyError, IndexError, TypeError) as exc:
        raise QuoteConversionError("Incomplete USDC/USD oracle ticker") from exc
    if volume_24h < MIN_24H_BASE_VOLUME:
        raise QuoteConversionError("Insufficient USDC/USD oracle volume")
    return USDCUSDQuote(
        bid=bid, ask=ask, observed_at=datetime.now(timezone.utc)
    )


class USDCUSDOracle:
    def __init__(
        self, *, api_url: str = "https://api.kraken.com/0",
    ) -> None:
        self.api_url = api_url.rstrip("/")
        self._cached: USDCUSDQuote | None = None
        self._cached_at = 0.0
        self._lock = asyncio.Lock()

    async def get_quote(self) -> USDCUSDQuote:
        async with self._lock:
            if (
                self._cached is not None
                and time.monotonic() - self._cached_at <= MAX_CACHE_SECONDS
            ):
                return self._cached
            try:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    response = await client.get(
                        f"{self.api_url}/public/Ticker",
                        params={"pair": "USDCUSD"},
                        headers={"Accept": "application/json"},
                    )
                    response.raise_for_status()
                    payload = response.json()
            except (httpx.HTTPError, ValueError) as exc:
                # Never silently reuse a cached exchange rate after expiry.
                raise QuoteConversionError(
                    "USDC/USD oracle unavailable"
                ) from exc
            quote = parse_kraken_usdcusd_ticker(payload)
            self._cached = quote
            self._cached_at = time.monotonic()
            return quote


class PaperUSDQuoteConverter:
    """Converts native OKX USDC quotes at the PAPER accounting boundary."""

    def __init__(self, oracle: USDCUSDOracle) -> None:
        self.oracle = oracle

    async def normalize_market_reference(
        self,
        *,
        exchange: str,
        symbol: str,
        reference: dict[str, Any],
    ) -> dict[str, Any]:
        if exchange.lower() != "okx":
            return reference
        if symbol not in {"BTC/USDC", "ETH/USDC"}:
            raise QuoteConversionError(
                "Unexpected OKX quote currency or PAPER symbol"
            )
        quote = await self.oracle.get_quote()
        raw_time = reference.get("observed_at")
        if raw_time is None:
            raise QuoteConversionError("OKX price timestamp missing")
        try:
            market_time = (
                raw_time if isinstance(raw_time, datetime)
                else datetime.fromisoformat(str(raw_time).replace("Z", "+00:00"))
            )
        except (TypeError, ValueError) as exc:
            raise QuoteConversionError("Invalid OKX price timestamp") from exc
        now = datetime.now(timezone.utc)
        if market_time.tzinfo is None:
            raise QuoteConversionError("OKX timestamp missing timezone")
        age = (now - market_time).total_seconds()
        if age < -2 or age > 120:
            raise QuoteConversionError("Stale or future OKX PAPER price")
        if (now - quote.observed_at).total_seconds() > 15:
            raise QuoteConversionError("Stale USDC/USD FX reference")
        native_last = _price(reference["last_price"])
        native_bid = _price(reference["bid_price"])
        native_ask = _price(reference["ask_price"])
        if native_ask < native_bid:
            raise QuoteConversionError("Crossed native OKX market prices")

        converted = dict(reference)
        converted.update({
            # Buy at pessimistic FX ask, sell/mark using FX bid.
            "last_price": native_last * quote.bid,
            "bid_price": native_bid * quote.bid,
            "ask_price": native_ask * quote.ask,
            "quote_currency": "USDC",
            "account_currency": "USD",
            "native_last_price_usdc": str(native_last),
            "native_bid_price_usdc": str(native_bid),
            "native_ask_price_usdc": str(native_ask),
            "fx_usdcusd_bid": str(quote.bid),
            "fx_usdcusd_ask": str(quote.ask),
            "fx_source": quote.source,
            "fx_observed_at": quote.observed_at.isoformat(),
            "quote_conversion_version": "okx-usdc-usd-risk-v1",
        })
        return converted
