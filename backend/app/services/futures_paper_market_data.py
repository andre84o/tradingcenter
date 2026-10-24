"""Market inputs for futures PAPER execution: live OKX or test fixtures.

docs/okx-futures-long-short.md, "Futures PAPER execution (phase C)".

Both providers return ``FuturesMarketInputs``. A missing input stays
``None`` (or empty) and is never replaced by a default: the model and the
futures Risk Guard decide what a missing input blocks. The live provider
reads public OKX endpoints through the phase B read-only client and, when
``OKX_FUTURES_ACCOUNT_READ_ENABLED``, the signed read-only account view
(GET only). It never calls a write endpoint.

Settlement currency and fee group come from the account view: OKX's public
list reports X-Perps as settled in USD while this account settles in USDC
(verified 2026-10-22). Without the account view, or when it disagrees with
the public contract terms or with the configured fee rates, the instrument
gets a contract blocker, which refuses OPEN/INCREASE and never a reduce.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Mapping

from app.services.futures_paper_model import (
    fees_from_settings,
    fx_quotes_from_usdc_usd,
)
from app.services.futures_paper_types import (
    BookLevel,
    FeeSchedule,
    FuturesExecutionError,
    FuturesMarketInputs,
    FxQuote,
    OrderBook,
    RejectCode,
)
from app.services.market_data.okx_futures import (
    FundingModel,
    OKXFuturesError,
    OKXFuturesPublicClient,
    OKXReadOnlyAccountClient,
    assess_market_quality,
    contract_model_blockers,
    fee_bps_for_group,
    reconcile_account_instrument,
    resolve_funding_model,
)
from app.services.market_data.paper_usdc_fx import (
    QuoteConversionError,
    USDCUSDOracle,
)

LEDGER_CURRENCY = "USD"
USDC = "USDC"
BPS = Decimal("10000")


def order_book_from_okx(book: Mapping[str, Any]) -> OrderBook:
    """``parse_futures_order_book`` output -> ``OrderBook``."""
    return OrderBook(
        bids=tuple(
            BookLevel(price=level["price"], contracts=level["contracts"])
            for level in book["bids"]
        ),
        asks=tuple(
            BookLevel(price=level["price"], contracts=level["contracts"])
            for level in book["asks"]
        ),
        observed_at=book["observed_at"],
    )


def usdc_fx_resolver(oracle: USDCUSDOracle):
    """``(base, quote) -> FxQuote | None`` for futures valuation.

    Only USDC/USD and USD/USDC exist (the independent Kraken oracle used by
    the spot PAPER cutover); any other pair, or an unavailable or
    out-of-band rate, is ``None`` and the caller fails closed.
    """

    async def resolve(base: str, quote: str) -> FxQuote | None:
        pair = (base.upper(), quote.upper())
        if pair not in {(USDC, LEDGER_CURRENCY), (LEDGER_CURRENCY, USDC)}:
            return None
        try:
            quotes = fx_quotes_from_usdc_usd(await oracle.get_quote())
        except QuoteConversionError:
            return None
        return quotes.get(pair)

    return resolve


class FixtureFuturesMarketDataProvider:
    """Deterministic inputs for tests and for runs with live data off."""

    def __init__(self, inputs: Mapping[str, FuturesMarketInputs]) -> None:
        self._inputs = dict(inputs)

    def set(self, inputs: FuturesMarketInputs) -> None:
        self._inputs[inputs.symbol] = inputs

    async def market_inputs(
        self, symbol: str, *, now: datetime
    ) -> FuturesMarketInputs:
        try:
            return self._inputs[symbol]
        except KeyError as exc:
            raise FuturesExecutionError(
                RejectCode.MARKET_MISSING,
                f"No market fixture for {symbol}",
            ) from exc


class OKXFuturesMarketDataProvider:
    """Live public OKX inputs, persisted as phase B snapshots when given.

    Requires ``OKX_FUTURES_MARKET_DATA_ENABLED``. The USDC/USD rate comes
    from the existing independent oracle (``paper_usdc_fx``); an
    unavailable or out-of-band rate leaves the FX map without it, which
    blocks every operation that needs it.
    """

    def __init__(
        self,
        *,
        settings: Any,
        client: OKXFuturesPublicClient,
        fx_oracle: USDCUSDOracle | None = None,
        snapshot_repository: Any | None = None,
        book_levels: int = 5,
        account_client: OKXReadOnlyAccountClient | None = None,
    ) -> None:
        if not settings.okx_futures_market_data_enabled:
            raise FuturesExecutionError(
                RejectCode.MARKET_MISSING,
                "OKX_FUTURES_MARKET_DATA_ENABLED is false",
            )
        self.settings = settings
        self.client = client
        self.fx_oracle = fx_oracle
        self.snapshot_repository = snapshot_repository
        self.book_levels = book_levels
        self.account_client = account_client

    async def _account_view(
        self, public: Any, fees: FeeSchedule | None
    ) -> tuple[Any, list[str]]:
        """The account's own instrument view and its blockers.

        Returns the instrument to price with (the account view when it is
        consistent, else the public one) and the reasons adds are blocked.
        """
        if self.account_client is None:
            return public, ["account_instrument_view_missing"]
        try:
            account = await self.account_client.fetch_account_instrument(
                public
            )
        except OKXFuturesError as exc:
            return public, [f"account_instrument_unavailable:{exc.code}"]
        try:
            reconciled = reconcile_account_instrument(public, account)
        except OKXFuturesError as exc:
            return public, [exc.code]
        blockers = list(reconciled["blockers"])
        if fees is not None and account.fee_group_id is not None:
            try:
                rows = await self.account_client.fetch_trade_fee_rows(public)
                group = fee_bps_for_group(rows, account.fee_group_id)
            except OKXFuturesError as exc:
                blockers.append(f"account_fee_unavailable:{exc.code}")
            else:
                if (
                    fees.maker_rate * BPS != group["maker_fee_bps"]
                    or fees.taker_rate * BPS != group["taker_fee_bps"]
                ):
                    blockers.append("fee_rates_differ_from_account")
        return account, blockers

    async def _fx(
        self, currencies: set[str]
    ) -> dict[tuple[str, str], FxQuote]:
        if not currencies - {LEDGER_CURRENCY}:
            return {}
        if self.fx_oracle is None or currencies - {LEDGER_CURRENCY, USDC}:
            # Only USDC/USD has a verified independent source today.
            return {}
        try:
            quote = await self.fx_oracle.get_quote()
        except QuoteConversionError:
            return {}
        return dict(fx_quotes_from_usdc_usd(quote))

    async def market_inputs(
        self, symbol: str, *, now: datetime
    ) -> FuturesMarketInputs:
        settings = self.settings
        pin = settings.okx_futures_instrument_pin_map.get(symbol)
        try:
            spec = await self.client.resolve(
                symbol, pinned_instrument_id=pin
            )
        except OKXFuturesError as exc:
            raise FuturesExecutionError(
                RejectCode.METADATA_MISSING, exc.code
            ) from exc
        fees = fees_from_settings(settings)
        spec, account_blockers = await self._account_view(spec, fees)
        blockers = tuple(
            contract_model_blockers(
                spec,
                verified_settle_currencies=(
                    settings.okx_futures_verified_settle_currency_set
                ),
                now=now,
            )
        ) + tuple(account_blockers)
        market = None
        funding_model = FundingModel.UNKNOWN
        try:
            market = await self.client.fetch_market_snapshot(spec)
            funding_model = resolve_funding_model(
                market.funding,
                operator_verified_model=settings.okx_futures_funding_model,
            )
        except OKXFuturesError:
            market = None
        book = None
        try:
            book = order_book_from_okx(
                await self.client.fetch_order_book(
                    spec, levels=self.book_levels
                )
            )
        except OKXFuturesError:
            book = None
        try:
            tiers = tuple(await self.client.fetch_position_tiers(spec))
        except OKXFuturesError:
            tiers = ()

        market_snapshot_id = None
        if self.snapshot_repository is not None:
            await self.snapshot_repository.save_futures_instrument_snapshot(
                spec.snapshot_row(observed_at=now)
            )
            if market is not None:
                market_snapshot_id = await self.snapshot_repository.save_futures_market_snapshot(
                    market.snapshot_row(
                        quality=assess_market_quality(
                            market,
                            now=now,
                            max_age_seconds=(
                                settings.okx_futures_max_market_age_seconds
                            ),
                        )
                    )
                )

        return FuturesMarketInputs(
            symbol=symbol,
            instrument=spec,
            market=market,
            order_book=book,
            tiers=tiers,
            fees=fees,
            funding_model=funding_model,
            fx=await self._fx({spec.price_currency, spec.settle_currency}),
            contract_blockers=blockers,
            as_of=now,
            market_snapshot_id=market_snapshot_id,
        )


__all__ = [
    "FixtureFuturesMarketDataProvider",
    "OKXFuturesMarketDataProvider",
    "order_book_from_okx",
    "usdc_fx_resolver",
]
