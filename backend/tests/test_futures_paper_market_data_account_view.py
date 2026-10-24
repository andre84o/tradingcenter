"""Settlement currency and fee group come from the OKX account view.

Verified 2026-10-22 from the VPS: OKX's public instrument list reports the
X-Perps as settled in USD, the account view (this account) in USDC, fee
group 7 (maker 2 bps, taker 5 bps). docs/okx-futures-long-short.md,
"Verified contract terms".
"""
import asyncio
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

from app.services.futures_paper_market_data import OKXFuturesMarketDataProvider
from app.services.market_data.okx_futures import OKXFuturesError, parse_instrument

NOW = datetime(2026, 10, 24, 12, 0, tzinfo=timezone.utc)
BTC = "BTC/USD:XPERP"
PUBLIC = {
    "instType": "FUTURES", "instId": "BTC-USD_UM_XPERP-310404",
    "instFamily": "BTC-USD_UM_XPERP", "ruleType": "xperp", "state": "live",
    "ctType": "linear", "ctVal": "0.0001", "ctValCcy": "BTC", "ctMult": "1",
    "settleCcy": "USD", "tickSz": "0.1", "lotSz": "1", "minSz": "1",
    "lever": "50", "expTime": "1933056000000",
}
ACCOUNT = {**PUBLIC, "settleCcy": "USDC", "groupId": "7"}
FEE_ROWS = [{
    "instType": "FUTURES", "level": "Lv1",
    "feeGroup": [{"groupId": "7", "maker": "-0.0002", "taker": "-0.0005"}],
}]


class PublicClient:
    async def resolve(self, symbol, *, pinned_instrument_id=None):
        return parse_instrument(symbol, PUBLIC)

    async def fetch_market_snapshot(self, spec, **_):
        raise OKXFuturesError("offline", "not needed here")

    async def fetch_order_book(self, spec, *, levels):
        raise OKXFuturesError("offline", "not needed here")

    async def fetch_position_tiers(self, spec, **_):
        raise OKXFuturesError("offline", "not needed here")


class AccountClient:
    def __init__(self, row=ACCOUNT, fee_rows=FEE_ROWS, fail=None):
        self.row, self.fee_rows, self.fail = row, fee_rows, fail

    async def fetch_account_instrument(self, spec):
        if self.fail == "instrument":
            raise OKXFuturesError("http_401", "denied")
        return parse_instrument(spec.internal_symbol, self.row)

    async def fetch_trade_fee_rows(self, spec):
        if self.fail == "fees":
            raise OKXFuturesError("timeout", "slow")
        return self.fee_rows


def settings(**overrides):
    values = dict(
        okx_futures_market_data_enabled=True,
        okx_futures_instrument_pin_map={},
        okx_futures_verified_settle_currency_set=frozenset({"USDC"}),
        okx_futures_funding_model="periodic",
        okx_futures_max_market_age_seconds=Decimal("10"),
        paper_futures_maker_fee_rate=Decimal("0.0002"),
        paper_futures_taker_fee_rate=Decimal("0.0005"),
    )
    values.update(overrides)
    return SimpleNamespace(**values)


def inputs(account_client=None, **overrides):
    provider = OKXFuturesMarketDataProvider(
        settings=settings(**overrides),
        client=PublicClient(),
        account_client=account_client,
    )
    return asyncio.run(provider.market_inputs(BTC, now=NOW))


def test_account_view_settles_in_usdc_and_unblocks_adds():
    result = inputs(AccountClient())
    assert result.instrument.settle_currency == "USDC"
    assert result.instrument.fee_group_id == "7"
    assert result.contract_blockers == ()


def test_public_usd_alone_is_never_treated_as_verified_settlement():
    result = inputs(None)
    assert result.instrument.settle_currency == "USD"
    assert "account_instrument_view_missing" in result.contract_blockers
    # USD from the public list is not the verified settlement either.
    assert "settle_currency_not_verified" in result.contract_blockers


def test_unreachable_account_view_blocks_adds():
    result = inputs(AccountClient(fail="instrument"))
    assert "account_instrument_unavailable:http_401" in result.contract_blockers
    assert result.instrument.settle_currency == "USD"  # public view, blocked


def test_disagreeing_contract_terms_block_adds():
    result = inputs(AccountClient(row={**ACCOUNT, "ctVal": "0.001"}))
    assert "contract_terms_disagree:contract_value" in result.contract_blockers


def test_fee_rates_must_match_the_account_fee_group():
    assert inputs(AccountClient()).contract_blockers == ()
    wrong = inputs(AccountClient(), paper_futures_taker_fee_rate=Decimal("0.0004"))
    assert "fee_rates_differ_from_account" in wrong.contract_blockers
    unavailable = inputs(AccountClient(fail="fees"))
    assert "account_fee_unavailable:timeout" in unavailable.contract_blockers
    missing_group = inputs(AccountClient(row={**ACCOUNT, "groupId": ""}))
    assert "fee_group_missing" in missing_group.contract_blockers


def test_unverified_fees_are_left_to_the_model_not_guessed():
    result = inputs(
        AccountClient(),
        paper_futures_maker_fee_rate=None,
        paper_futures_taker_fee_rate=None,
    )
    assert result.fees is None
