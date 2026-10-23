import asyncio
import base64
import hashlib
import hmac
import json
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest

from app.domain.trading import PositionSide
from app.services.market_data.okx_futures import (
    ACCOUNT_READ_PATHS,
    PUBLIC_PATHS,
    FundingModel,
    FundingObservation,
    FundingStatus,
    FuturesMarketSnapshot,
    OKXFuturesError,
    OKXFuturesPublicClient,
    OKXReadOnlyAccountClient,
    OKXReadOnlyCredentials,
    assess_market_quality,
    base_quantity_for_contracts,
    contract_model_blockers,
    fee_bps_for_group,
    reconcile_account_instrument,
    contracts_for_base_quantity,
    index_id_for,
    maintenance_margin_rate_for,
    notional_for_contracts,
    okx_signature,
    parse_funding,
    parse_futures_order_book,
    parse_instrument,
    parse_position_tiers,
    resolve_funding_model,
    resolve_instrument,
    round_price_to_tick,
)
from app.services.market_data.okx import parse_ticker as spot_parse_ticker

NOW = datetime(2026, 10, 22, 12, 0, tzinfo=timezone.utc)
NOW_MS = str(int(NOW.timestamp() * 1000))
BTC_ID = "BTC-USD_UM_XPERP-310404"
BTC_ROW = {
    "instType": "FUTURES",
    "instId": BTC_ID,
    "instFamily": "BTC-USD_UM",
    "ruleType": "xperp",
    "state": "live",
    "ctType": "linear",
    "ctVal": "0.001",
    "ctValCcy": "BTC",
    "ctMult": "1",
    "settleCcy": "USDC",
    "tickSz": "0.5",
    "lotSz": "1",
    "minSz": "1",
    "lever": "20",
    "listTime": "1767225600000",
    "expTime": "1933027200000",
}
ETH_ROW = {**BTC_ROW, "instId": "ETH-USD_UM_XPERP-310404", "instFamily": "ETH-USD_UM", "ctValCcy": "ETH", "ctVal": "0.01"}
CREDS = OKXReadOnlyCredentials(api_key="KEY-abcdef", secret="SECRET-123456", passphrase="PASS-xyz")


# Shapes as OKX EEA returned them to the VPS on 2026-10-22.
VERIFIED_TRADE_FEE_ROW = {
    "category": "1", "delivery": "0.0003", "exercise": "",
    "feeGroup": [{"elpMaker": "-0.0002", "groupId": "7", "maker": "-0.0002",
                  "rpiMaker": "-0.0002", "taker": "-0.0005"}],
    "fiat": [], "instType": "FUTURES", "level": "Lv1", "maker": "", "makerU": "",
    "makerUSDC": "-0.0002", "ruleType": "normal", "settle": "", "taker": "",
    "takerU": "", "takerUSDC": "-0.0005", "ts": "1792674122221",
}
VERIFIED_PUBLIC_BTC = {
    "instType": "FUTURES", "instId": "BTC-USD_UM_XPERP-310404",
    "instFamily": "BTC-USD_UM_XPERP", "ruleType": "xperp", "state": "live",
    "ctType": "linear", "ctVal": "0.0001", "ctValCcy": "BTC", "ctMult": "1",
    "settleCcy": "USD", "tickSz": "0.1", "lotSz": "1", "minSz": "1",
    "lever": "50", "expTime": "1933056000000",
}
VERIFIED_ACCOUNT_BTC = {**VERIFIED_PUBLIC_BTC, "settleCcy": "USDC", "groupId": "7"}


def ok(data):
    return {"code": "0", "msg": "", "data": data}


def btc_spec():
    return parse_instrument("BTC/USD:XPERP", BTC_ROW)


# Metadata and symbol mapping ------------------------------------------------


def test_instrument_metadata_comes_from_okx_fields():
    spec = btc_spec()
    assert spec.instrument_id == BTC_ID
    assert spec.contract_value == Decimal("0.001")
    assert spec.tick_size == Decimal("0.5")
    assert spec.max_leverage == Decimal("20")
    assert spec.settle_currency == "USDC"
    assert spec.price_currency == "USD"
    assert spec.base_asset == "BTC"
    assert index_id_for(spec) == "BTC-USD"
    assert len(spec.metadata_fingerprint) == 64
    changed = parse_instrument("BTC/USD:XPERP", {**BTC_ROW, "ctVal": "0.01"})
    assert changed.metadata_fingerprint != spec.metadata_fingerprint


def test_futures_symbols_never_resolve_spot_identities():
    with pytest.raises(OKXFuturesError):
        parse_instrument("BTC/USD", BTC_ROW)
    with pytest.raises(OKXFuturesError):
        parse_instrument("BTC/USD:XPERP", {**BTC_ROW, "instType": "SPOT"})
    # The spot parser still refuses a futures identity, and vice versa.
    with pytest.raises(Exception):
        spot_parse_ticker("BTC/USD:XPERP", ok([{"instId": BTC_ID}]))


def test_resolution_requires_exactly_one_live_xperp():
    rows = [BTC_ROW, ETH_ROW, {**BTC_ROW, "instId": "BTC-USD-261225", "ruleType": "normal"}]
    assert resolve_instrument("BTC/USD:XPERP", rows).instrument_id == BTC_ID
    assert resolve_instrument("ETH/USD:XPERP", rows).contract_value_currency == "ETH"
    second = {**BTC_ROW, "instId": "BTC-USD_UM_XPERP-320101"}
    with pytest.raises(OKXFuturesError) as ambiguous:
        resolve_instrument("BTC/USD:XPERP", rows + [second])
    assert ambiguous.value.code == "ambiguous_instrument"
    pinned = resolve_instrument("BTC/USD:XPERP", rows + [second], pinned_instrument_id=BTC_ID)
    assert pinned.instrument_id == BTC_ID
    with pytest.raises(OKXFuturesError) as stale_pin:
        resolve_instrument("BTC/USD:XPERP", [{**BTC_ROW, "state": "suspend"}], pinned_instrument_id=BTC_ID)
    assert stale_pin.value.code == "pinned_instrument_not_live"
    with pytest.raises(OKXFuturesError) as missing:
        resolve_instrument("BTC/USD:XPERP", [ETH_ROW])
    assert missing.value.code == "no_live_instrument"


@pytest.mark.parametrize(
    ("row_change", "settle", "blocker"),
    [
        ({"ctType": "inverse"}, {"USDC"}, "contract_type_not_supported"),
        ({}, set(), "settle_currency_not_verified"),
        ({"ctValCcy": "USD"}, {"USDC"}, "contract_value_currency_not_base"),
        ({"state": "suspend"}, {"USDC"}, "instrument_not_live"),
        ({"expTime": str(int((NOW + timedelta(days=5)).timestamp() * 1000))}, {"USDC"}, "instrument_near_expiry"),
    ],
)
def test_unsupported_contract_models_fail_closed(row_change, settle, blocker):
    spec = parse_instrument("BTC/USD:XPERP", {**BTC_ROW, **row_change})
    assert blocker in contract_model_blockers(
        spec, verified_settle_currencies=frozenset(settle), now=NOW,
    )


def test_supported_model_has_no_blockers():
    assert contract_model_blockers(
        btc_spec(), verified_settle_currencies=frozenset({"USDC"}), now=NOW,
    ) == []


def test_invalid_metadata_is_rejected():
    for change in ({"ctVal": "0"}, {"tickSz": "-1"}, {"ctType": "quanto"}, {"settleCcy": ""}, {"lotSz": "abc"}):
        with pytest.raises(OKXFuturesError):
            parse_instrument("BTC/USD:XPERP", {**BTC_ROW, **change})


# Contract math --------------------------------------------------------------


def test_contract_size_is_used_for_quantity_and_notional():
    spec = btc_spec()
    assert base_quantity_for_contracts(spec, Decimal("25")) == Decimal("0.025")
    assert notional_for_contracts(spec, Decimal("25"), Decimal("100000")) == Decimal("2500")
    # 0.0259 BTC rounds down to 25 whole contracts, never up.
    assert contracts_for_base_quantity(spec, Decimal("0.0259")) == Decimal("25")
    # Below minSz gives zero rather than a larger, unapproved order.
    assert contracts_for_base_quantity(spec, Decimal("0.0009")) == Decimal("0")
    lot_spec = parse_instrument("BTC/USD:XPERP", {**BTC_ROW, "lotSz": "5", "minSz": "5"})
    assert contracts_for_base_quantity(lot_spec, Decimal("0.0129")) == Decimal("10")


def test_inverse_contract_math_is_refused():
    spec = parse_instrument("BTC/USD:XPERP", {**BTC_ROW, "ctType": "inverse"})
    with pytest.raises(OKXFuturesError):
        base_quantity_for_contracts(spec, Decimal("1"))


def test_tick_rounding_is_conservative_per_order_side():
    spec = btc_spec()
    price = Decimal("100000.3")
    # LONG open buys -> round up; SHORT open sells -> round down.
    assert round_price_to_tick(spec, price, conservative_for=PositionSide.LONG, adds_exposure=True) == Decimal("100000.5")
    assert round_price_to_tick(spec, price, conservative_for=PositionSide.SHORT, adds_exposure=True) == Decimal("100000.0")
    # SHORT close buys -> round up.
    assert round_price_to_tick(spec, price, conservative_for=PositionSide.SHORT, adds_exposure=False) == Decimal("100000.5")


# Funding, tiers, order book ------------------------------------------------


def test_missing_funding_is_not_treated_as_no_funding():
    missing = parse_funding(BTC_ID, {"code": "51001", "msg": "Instrument ID does not exist", "data": []})
    assert missing.status is FundingStatus.NO_RATE_PUBLISHED
    assert resolve_funding_model(missing, operator_verified_model="unverified") is FundingModel.UNKNOWN
    assert resolve_funding_model(missing, operator_verified_model="none") is FundingModel.NONE_VERIFIED
    # Operator says "none" but OKX publishes a rate: conflict -> unknown.
    published = parse_funding(BTC_ID, ok([{"instId": BTC_ID, "fundingRate": "0.0001", "fundingTime": NOW_MS}]))
    assert published.status is FundingStatus.RATE_PUBLISHED
    assert published.rate == Decimal("0.0001")
    assert resolve_funding_model(published, operator_verified_model="none") is FundingModel.UNKNOWN
    assert resolve_funding_model(published, operator_verified_model="periodic") is FundingModel.PERIODIC_VERIFIED
    assert resolve_funding_model(missing, operator_verified_model="periodic") is FundingModel.UNKNOWN
    failed = FundingObservation(FundingStatus.REQUEST_FAILED)
    assert resolve_funding_model(failed, operator_verified_model="none") is FundingModel.UNKNOWN


def test_position_tiers_give_maintenance_margin_rate():
    tiers = parse_position_tiers(ok([
        {"tier": "2", "minSz": "500", "maxSz": "1000", "mmr": "0.01", "imr": "0.02", "maxLever": "50"},
        {"tier": "1", "minSz": "0", "maxSz": "500", "mmr": "0.004", "imr": "0.01", "maxLever": "100"},
    ]))
    assert [tier.tier for tier in tiers] == [1, 2]
    assert maintenance_margin_rate_for(tiers, Decimal("10")) == Decimal("0.004")
    assert maintenance_margin_rate_for(tiers, Decimal("800")) == Decimal("0.01")
    with pytest.raises(OKXFuturesError):
        maintenance_margin_rate_for(tiers, Decimal("5000"))
    with pytest.raises(OKXFuturesError):
        parse_position_tiers(ok([
            {"tier": "1", "minSz": "0", "maxSz": "500", "mmr": "0.004"},
            {"tier": "2", "minSz": "400", "maxSz": "1000", "mmr": "0.01"},
        ]))


def test_order_book_is_in_contracts_and_crossed_books_fail():
    book = parse_futures_order_book(
        BTC_ID,
        ok([{"bids": [["99", "3", "0", "1"]], "asks": [["101", "4", "0", "1"]], "ts": NOW_MS}]),
        levels=5,
    )
    assert book["bids"][0] == {"price": Decimal("99"), "contracts": Decimal("3")}
    with pytest.raises(OKXFuturesError):
        parse_futures_order_book(
            BTC_ID, ok([{"bids": [["102", "1"]], "asks": [["101", "1"]], "ts": NOW_MS}]), levels=5,
        )


def snapshot(**changes):
    values = dict(
        internal_symbol="BTC/USD:XPERP",
        instrument_id=BTC_ID,
        price_currency="USD",
        mark_price=Decimal("100000"),
        mark_observed_at=NOW - timedelta(seconds=2),
        index_price=Decimal("100001"),
        index_observed_at=NOW - timedelta(seconds=2),
        last_price=Decimal("100000"),
        bid_price=Decimal("99995"),
        ask_price=Decimal("100005"),
        quote_observed_at=NOW - timedelta(seconds=1),
        funding=FundingObservation(FundingStatus.NO_RATE_PUBLISHED),
        observed_at=NOW,
    )
    values.update(changes)
    return FuturesMarketSnapshot(**values)


def test_fresh_consistent_data_is_usable():
    quality = assess_market_quality(snapshot(), now=NOW, max_age_seconds=Decimal("10"))
    assert quality["usable"] is True
    assert quality["blockers"] == []


@pytest.mark.parametrize(
    ("changes", "blocker"),
    [
        ({"mark_observed_at": NOW - timedelta(seconds=30)}, "mark_price_stale"),
        ({"quote_observed_at": NOW - timedelta(seconds=30)}, "bid_ask_stale"),
        ({"bid_price": None}, "bid_ask_missing"),
        ({"mark_observed_at": NOW + timedelta(seconds=60)}, "mark_price_from_future"),
        ({"mark_price": Decimal("103000")}, "mark_mid_divergence"),
        ({"funding": FundingObservation(FundingStatus.REQUEST_FAILED)}, "funding_request_failed"),
    ],
)
def test_stale_or_inconsistent_data_blocks(changes, blocker):
    quality = assess_market_quality(snapshot(**changes), now=NOW, max_age_seconds=Decimal("10"))
    assert quality["usable"] is False
    assert blocker in quality["blockers"]


# HTTP clients ---------------------------------------------------------------


class Recorder:
    def __init__(self, routes, *, rate_limit_first=False, timeout=False):
        self.routes = routes
        self.requests = []
        self.rate_limit_first = rate_limit_first
        self.timeout = timeout

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.timeout:
            raise httpx.ReadTimeout("slow", request=request)
        if self.rate_limit_first and len(self.requests) == 1:
            return httpx.Response(429, json={"code": "50011", "msg": "Too Many Requests"})
        handler = self.routes.get(request.url.path)
        if handler is None:
            return httpx.Response(404, json={"code": "404", "msg": "nope"})
        return httpx.Response(200, json=handler(request))


async def no_sleep(_seconds):
    return None


def public_client(recorder, **kwargs):
    return OKXFuturesPublicClient(
        base_url="https://eea.okx.com",
        user_agent="TradingCenter-ConnectivityCheck/1.0",
        transport=httpx.MockTransport(recorder),
        sleep=no_sleep,
        **kwargs,
    )


PUBLIC_ROUTES = {
    "/api/v5/public/instruments": lambda r: ok([BTC_ROW, ETH_ROW]),
    "/api/v5/public/mark-price": lambda r: ok([{"instId": BTC_ID, "markPx": "100000", "ts": NOW_MS}]),
    "/api/v5/market/ticker": lambda r: ok([{"instId": BTC_ID, "last": "100001", "bidPx": "99995", "askPx": "100005", "ts": NOW_MS}]),
    "/api/v5/market/index-tickers": lambda r: ok([{"instId": "BTC-USD", "idxPx": "100002", "ts": NOW_MS}]),
    "/api/v5/public/funding-rate": lambda r: {"code": "51001", "msg": "Instrument ID does not exist", "data": []},
    "/api/v5/public/position-tiers": lambda r: ok([{"tier": "1", "minSz": "0", "maxSz": "500", "mmr": "0.004"}]),
}


def test_public_client_reads_mocked_okx_and_sends_explicit_user_agent():
    recorder = Recorder(PUBLIC_ROUTES)
    client = public_client(recorder)

    async def run():
        spec = await client.resolve("BTC/USD:XPERP")
        snap = await client.fetch_market_snapshot(spec, now=lambda: NOW)
        tiers = await client.fetch_position_tiers(spec)
        return spec, snap, tiers

    spec, snap, tiers = asyncio.run(run())
    assert spec.instrument_id == BTC_ID
    assert snap.mark_price == Decimal("100000")
    assert snap.index_price == Decimal("100002")
    assert snap.bid_price == Decimal("99995")
    assert snap.funding.status is FundingStatus.NO_RATE_PUBLISHED
    assert snap.price_currency == "USD"
    assert tiers[0].maintenance_margin_rate == Decimal("0.004")
    assert all(r.headers["User-Agent"] == "TradingCenter-ConnectivityCheck/1.0" for r in recorder.requests)
    assert all(r.method == "GET" for r in recorder.requests)
    assert not any("OK-ACCESS-KEY" in r.headers for r in recorder.requests)
    tier_request = [r for r in recorder.requests if r.url.path.endswith("position-tiers")][0]
    assert tier_request.url.params["instFamily"] == "BTC-USD_UM"
    row = snap.snapshot_row(quality={"usable": True})
    assert row["funding_status"] == "no_rate_published" and row["funding_rate"] is None


def test_rate_limit_is_retried_then_fails_closed():
    recorder = Recorder(PUBLIC_ROUTES, rate_limit_first=True)
    rows = asyncio.run(public_client(recorder).fetch_instruments())
    assert len(rows) == 2 and len(recorder.requests) == 2

    always = Recorder({"/api/v5/public/instruments": lambda r: {"code": "50011", "msg": "slow down"}})
    with pytest.raises(OKXFuturesError) as exc:
        asyncio.run(public_client(always).fetch_instruments())
    assert exc.value.code == "rate_limited"
    assert len(always.requests) == 4


def test_timeouts_and_http_errors_are_controlled():
    with pytest.raises(OKXFuturesError) as timeout:
        asyncio.run(public_client(Recorder({}, timeout=True)).fetch_instruments())
    assert timeout.value.code == "timeout"
    forbidden = Recorder({})
    with pytest.raises(OKXFuturesError) as missing:
        asyncio.run(public_client(forbidden).fetch_instruments())
    assert missing.value.code == "http_404"


def test_client_refuses_insecure_url_empty_agent_and_unlisted_paths():
    with pytest.raises(OKXFuturesError):
        OKXFuturesPublicClient(base_url="http://eea.okx.com", user_agent="x")
    with pytest.raises(OKXFuturesError):
        OKXFuturesPublicClient(base_url="https://eea.okx.com", user_agent=" ")
    client = public_client(Recorder({}))
    with pytest.raises(OKXFuturesError) as exc:
        asyncio.run(client._request("/api/v5/trade/order", {}, allowed=PUBLIC_PATHS))
    assert exc.value.code == "path_not_allowed"


def test_allow_lists_contain_no_order_or_mutation_endpoints():
    for path in PUBLIC_PATHS | ACCOUNT_READ_PATHS:
        assert "/trade/" not in path
        assert "set-" not in path
        assert "/asset/" not in path
    client_methods = {name for name in dir(OKXReadOnlyAccountClient) if not name.startswith("__")}
    assert not any(word in name for name in client_methods for word in ("order", "post", "cancel", "leverage_set"))


def account_client(recorder):
    return OKXReadOnlyAccountClient(
        credentials=CREDS,
        clock=lambda: NOW,
        base_url="https://eea.okx.com",
        user_agent="TradingCenter-ConnectivityCheck/1.0",
        transport=httpx.MockTransport(recorder),
        sleep=no_sleep,
    )


def test_account_client_signs_get_requests_per_okx_contract():
    recorder = Recorder({
        "/api/v5/account/config": lambda r: ok([{"acctLv": "2", "posMode": "net_mode", "perm": "read_only", "uid": "777", "ip": "1.2.3.4"}]),
        "/api/v5/account/instruments": lambda r: ok([BTC_ROW]),
        "/api/v5/account/trade-fee": lambda r: ok([VERIFIED_TRADE_FEE_ROW | {"uid": "777"}]),
        "/api/v5/account/positions": lambda r: ok([]),
    })
    client = account_client(recorder)

    async def run():
        mode = await client.fetch_account_mode()
        account_spec = await client.fetch_account_instrument(btc_spec())
        fee = await client.fetch_trade_fee_rows(btc_spec())
        positions = await client.count_open_futures_positions()
        return mode, account_spec, fee, positions

    mode, account_spec, fee, positions = asyncio.run(run())
    assert mode == {"acctLv": "2", "posMode": "net_mode", "perm": "read_only"}
    assert account_spec.instrument_id == BTC_ID
    assert "uid" not in fee[0]
    assert fee_bps_for_group(fee, "7") == {
        "maker_fee_bps": Decimal("2.0000"), "taker_fee_bps": Decimal("5.0000"),
    }
    assert positions == 0
    first = recorder.requests[0]
    timestamp = "2026-10-22T12:00:00.000Z"
    expected = base64.b64encode(
        hmac.new(b"SECRET-123456", f"{timestamp}GET/api/v5/account/config".encode(), hashlib.sha256).digest()
    ).decode()
    assert first.headers["OK-ACCESS-SIGN"] == expected
    assert first.headers["OK-ACCESS-TIMESTAMP"] == timestamp
    assert first.headers["OK-ACCESS-KEY"] == "KEY-abcdef"
    assert all(r.method == "GET" for r in recorder.requests)
    query_request = recorder.requests[1]
    signed_path = f"/api/v5/account/instruments?instType=FUTURES&instId={BTC_ID}"
    assert query_request.headers["OK-ACCESS-SIGN"] == okx_signature(
        secret="SECRET-123456", timestamp=timestamp, method="GET", request_path=signed_path,
    )


def test_credentials_never_appear_in_errors_reprs_or_logs(caplog):
    echo = Recorder({
        "/api/v5/account/config": lambda r: {
            "code": "50113",
            "msg": f"Invalid sign for key {r.headers['OK-ACCESS-KEY']} pass {r.headers['OK-ACCESS-PASSPHRASE']}",
        },
    })
    caplog.set_level(logging.DEBUG)
    with pytest.raises(OKXFuturesError) as exc:
        asyncio.run(account_client(echo).fetch_account_mode())
    message = str(exc.value)
    assert "KEY-abcdef" not in message and "PASS-xyz" not in message
    assert "[REDACTED]" in message
    assert exc.value.__cause__ is None
    for secret in ("KEY-abcdef", "SECRET-123456", "PASS-xyz"):
        assert secret not in repr(CREDS)
        assert secret not in caplog.text
    with pytest.raises(OKXFuturesError):
        OKXReadOnlyCredentials(api_key="k", secret="", passphrase="p")


def test_snapshot_rows_are_json_serialisable_for_raw_metadata():
    row = btc_spec().snapshot_row(observed_at=NOW)
    assert row["raw"]["instId"] == BTC_ID
    json.dumps(row["raw"])
    assert row["metadata_fingerprint"] == btc_spec().metadata_fingerprint


def test_verified_xperp_terms_settle_in_usdc_per_account_view():
    public = parse_instrument("BTC/USD:XPERP", VERIFIED_PUBLIC_BTC)
    account = parse_instrument("BTC/USD:XPERP", VERIFIED_ACCOUNT_BTC)
    assert public.settle_currency == "USD" and account.settle_currency == "USDC"
    assert account.fee_group_id == "7" and public.fee_group_id is None
    assert account.metadata_fingerprint != public.metadata_fingerprint
    reconciled = reconcile_account_instrument(public, account)
    assert reconciled["settle_currency"] == "USDC"
    assert reconciled["fee_group_id"] == "7"
    assert reconciled["blockers"] == []
    assert reconciled["public_settle_currency"] == "USD"
    # Index the instrument tracks, from the verified family name.
    assert index_id_for(public) == "BTC-USD"
    # 1 contract = 0.0001 BTC.
    assert base_quantity_for_contracts(account, Decimal("1")) == Decimal("0.0001")
    assert contract_model_blockers(
        account, verified_settle_currencies=frozenset({"USDC"}), now=NOW,
    ) == []
    # The public view alone (USD) is not the verified settlement.
    assert "settle_currency_not_verified" in contract_model_blockers(
        public, verified_settle_currencies=frozenset({"USDC"}), now=NOW,
    )


def test_reconciliation_fails_closed_without_account_view_or_on_disagreement():
    public = parse_instrument("BTC/USD:XPERP", VERIFIED_PUBLIC_BTC)
    assert reconcile_account_instrument(public, None)["blockers"] == [
        "account_instrument_view_missing"
    ]
    other = parse_instrument("BTC/USD:XPERP", {**VERIFIED_ACCOUNT_BTC, "ctVal": "0.001"})
    assert "contract_terms_disagree:contract_value" in reconcile_account_instrument(
        public, other,
    )["blockers"]
    no_group = parse_instrument("BTC/USD:XPERP", {**VERIFIED_ACCOUNT_BTC, "groupId": ""})
    assert "fee_group_missing" in reconcile_account_instrument(public, no_group)["blockers"]
    wrong = parse_instrument("BTC/USD:XPERP", {**VERIFIED_ACCOUNT_BTC, "instId": "BTC-USD_UM_XPERP-320101"})
    with pytest.raises(OKXFuturesError):
        reconcile_account_instrument(public, wrong)


def test_fee_group_rates_are_required_and_never_guessed():
    fees = fee_bps_for_group([VERIFIED_TRADE_FEE_ROW], "7")
    assert fees == {"maker_fee_bps": Decimal("2"), "taker_fee_bps": Decimal("5")}
    # A positive OKX rate is a rebate: negative cost.
    rebate = {**VERIFIED_TRADE_FEE_ROW, "feeGroup": [{"groupId": "9", "maker": "0.0001", "taker": "-0.0004"}]}
    assert fee_bps_for_group([rebate], "9")["maker_fee_bps"] == Decimal("-1")
    for group_id, rows, code in (
        (None, [VERIFIED_TRADE_FEE_ROW], "fee_group_missing"),
        ("8", [VERIFIED_TRADE_FEE_ROW], "fee_group_not_found"),
        ("7", [{**VERIFIED_TRADE_FEE_ROW, "feeGroup": [{"groupId": "7", "maker": "", "taker": ""}]}], "fee_rate_missing"),
    ):
        with pytest.raises(OKXFuturesError) as exc:
            fee_bps_for_group(rows, group_id)
        assert exc.value.code == code
