from decimal import Decimal

import pytest

from app.services.market_data.okx import (
    OKXMarketDataError,
    instrument_for,
    parse_ticker,
    parse_candles,
    parse_order_book,
)
from app.services.market_data.okx_ticker_websocket import (
    parse_okx_ticker_update,
)


def ok(data):
    return {"code": "0", "msg": "", "data": [data]}


def test_okx_quote_identity_never_relabels_usdc_as_usd():
    assert instrument_for("BTC/USDC") == "BTC-USDC"
    assert instrument_for("ETH/USDC") == "ETH-USDC"
    with pytest.raises(OKXMarketDataError):
        instrument_for("BTC/USD")
    with pytest.raises(OKXMarketDataError):
        instrument_for("BTC/USDT")


def test_okx_spot_ticker_and_vwap_are_quote_aware():
    row = {
        "instId": "BTC-USDC", "last": "100",
        "bidPx": "99", "askPx": "101",
        "vol24h": "5", "volCcy24h": "500",
        "low24h": "95", "high24h": "105",
        "open24h": "98", "ts": "1792411200000",
    }
    result = parse_ticker("BTC/USDC", ok(row))
    assert result["exchange"] == "okx"
    assert result["symbol"] == "BTC/USDC"
    assert Decimal(result["vwap_24h"]) == Decimal("100")
    assert Decimal(result["bid_price"]) == Decimal("99")
    assert Decimal(result["ask_price"]) == Decimal("101")
    with pytest.raises(OKXMarketDataError):
        parse_ticker("ETH/USDC", ok(row))


def test_okx_candles_use_only_completed_bars_and_usdc_volume():
    payload = {
        "code": "0", "msg": "",
        "data": [
            ["1792411260000", "110", "110", "109", "109",
             "1", "109.5", "109.5", "0"],
            ["1792411200000", "100", "101", "99", "100.5",
             "2", "200", "200", "1"],
            ["1792411140000", "99", "100", "98", "100",
             "2", "198", "198", "1"],
        ],
    }
    result = parse_candles(
        "BTC/USDC", payload, interval_minutes=1, limit=3
    )
    assert len(result) == 2
    assert Decimal(result[-1]["vwap"]) == Decimal("100")
    assert result[-1]["trade_count"] == 0
    assert result[-1]["exchange"] == "okx"
    assert result[-1]["symbol"] == "BTC/USDC"
    assert result[0]["open_time"] < result[-1]["open_time"]


def test_okx_book_preserves_spread_and_5_level_depth():
    row = {
        "ts": "1792411200000",
        "bids": [["99", "2", "1"]],
        "asks": [["101", "1", "1"]],
    }
    result = parse_order_book("ETH/USDC", ok(row), levels=5)
    assert Decimal(result["bid_depth_usd"]) == Decimal("198")
    assert Decimal(result["ask_depth_usd"]) == Decimal("101")
    assert Decimal(result["spread_usd"]) == Decimal("2")
    row["asks"][0][0] = "98"
    with pytest.raises(OKXMarketDataError):
        parse_order_book("ETH/USDC", ok(row), levels=5)


def test_okx_realtime_prices_are_isolated_by_instrument():
    row = {
        "instId": "BTC-USDC", "last": "102",
        "bidPx": "101", "askPx": "103", "ts": "1792411200000",
    }
    ticks = parse_okx_ticker_update(
        {"arg": {"channel": "tickers"}, "data": [row]},
        {"BTC-USDC": "BTC/USDC"},
    )
    assert len(ticks) == 1
    assert ticks[0].symbol == "BTC/USDC"
    assert ticks[0].source == "okx_ws_v5_tickers"
    assert ticks[0].bid_price == Decimal("101")
    with pytest.raises(OKXMarketDataError):
        parse_okx_ticker_update(
            {"arg": {"channel": "tickers"}, "data": [row]},
            {"ETH-USDC": "ETH/USDC"},
        )


def test_okx_api_errors_fail_closed():
    with pytest.raises(OKXMarketDataError):
        parse_ticker(
            "BTC/USDC", {"code": "51001", "msg": "bad instrument", "data": []}
        )


def test_okx_paper_accounting_must_be_migrated_before_cutover():
    from types import SimpleNamespace

    from app.services.market_data.adapter import (
        MarketDataAdapterError,
        create_market_data_adapter,
    )

    settings = SimpleNamespace(
        market_data_provider="okx",
        execution_mode="paper",
        market_data_symbol_list=["BTC/USDC", "ETH/USDC"],
        okx_api_url="https://eea.okx.com",
        okx_websocket_url="wss://wseea.okx.com/ws/v5/public",
    )
    with pytest.raises(MarketDataAdapterError, match="PAPER cutover blocked"):
        create_market_data_adapter(settings)

    # Even for independent market-data research, the symbol remains explicit.
    settings.execution_mode = "backtest"
    adapter = create_market_data_adapter(settings)
    assert adapter.provider == "okx"
    settings.market_data_symbol_list = ["BTC/USD"]
    with pytest.raises(MarketDataAdapterError):
        create_market_data_adapter(settings)
