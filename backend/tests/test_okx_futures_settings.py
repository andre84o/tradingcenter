import json
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.domain.models import ExecutionMode, TradeAction
from app.domain.trading import MarketType
from app.services.execution import (
    ExecutionVenueCapabilityError,
    ExecutionVenueError,
    PaperExecutionVenue,
    create_execution_venue,
)
from app.services.market_data.okx_futures import read_only_credentials_from_settings

CREDS = {
    "okx_readonly_api_key": "KEY-abcdef",
    "okx_readonly_api_secret": "SECRET-123456",
    "okx_readonly_api_passphrase": "PASS-xyz",
}


def settings(**values):
    return Settings(_env_file=None, **values)


def test_futures_is_off_by_default():
    current = settings()
    assert current.okx_futures_market_data_enabled is False
    assert current.okx_futures_account_read_enabled is False
    assert current.paper_futures_execution_enabled is False
    assert current.okx_futures_funding_model == "unverified"
    assert current.okx_futures_verified_settle_currency_set == frozenset()
    assert current.okx_http_user_agent == "TradingCenter-ConnectivityCheck/1.0"
    assert current.live_trading_enabled is False
    # Spot configuration is untouched by the futures settings.
    assert current.market_data_symbol_list == ["BTC/USD", "ETH/USD"]
    assert current.okx_futures_symbol_list == ["BTC/USD:XPERP", "ETH/USD:XPERP"]


def test_paper_futures_execution_settings_default_fail_closed():
    current = settings()
    assert current.paper_futures_execution_enabled is False
    assert current.paper_futures_maker_fee_rate is None
    assert current.paper_futures_taker_fee_rate is None
    assert current.paper_futures_slippage_bps == Decimal("5")
    assert current.paper_futures_reduce_fallback_slippage_bps == Decimal("25")
    assert current.paper_futures_reduce_fallback_max_age_seconds == Decimal("120")
    assert current.paper_futures_fx_max_age_seconds == Decimal("30")
    assert current.paper_futures_funding_mark_max_gap_seconds == Decimal("300")
    assert current.paper_futures_liquidation_fee_rate == Decimal("0")
    assert current.paper_futures_allow_top_of_book_fill is True
    assert current.paper_futures_max_combined_exposure_pct == Decimal("1.0")


def test_paper_futures_execution_requires_futures_market_data():
    with pytest.raises(
        ValidationError, match="requires OKX_FUTURES_MARKET_DATA_ENABLED=true"
    ):
        settings(paper_futures_execution_enabled=True)


ACCOUNT_READ = {
    "okx_futures_account_read_enabled": True,
    "okx_readonly_api_key": "KEY-abcdef",
    "okx_readonly_api_secret": "SECRET-123456",
    "okx_readonly_api_passphrase": "PASS-xyz",
}


def test_paper_futures_execution_requires_the_account_view():
    # Settlement currency (USDC for this account; the public list says USD)
    # and fee group come from the account view.
    with pytest.raises(
        ValidationError, match="requires OKX_FUTURES_ACCOUNT_READ_ENABLED=true"
    ):
        settings(
            paper_futures_execution_enabled=True,
            okx_futures_market_data_enabled=True,
        )


def test_paper_futures_execution_requires_the_futures_worker():
    # No futures add without the worker that runs funding, stop-loss and
    # liquidation for the position (P10).
    with pytest.raises(
        ValidationError, match="requires PAPER_FUTURES_WORKER_ENABLED=true"
    ):
        settings(
            paper_futures_execution_enabled=True,
            okx_futures_market_data_enabled=True,
            **ACCOUNT_READ,
        )


def test_paper_futures_worker_is_off_by_default_and_needs_market_data():
    assert settings().paper_futures_worker_enabled is False
    with pytest.raises(
        ValidationError, match="requires OKX_FUTURES_MARKET_DATA_ENABLED=true"
    ):
        settings(paper_futures_worker_enabled=True)
    # Market data in turn refuses LIVE.
    with pytest.raises(ValidationError):
        settings(
            paper_futures_worker_enabled=True,
            okx_futures_market_data_enabled=True,
            live_trading_enabled=True,
        )
    worker_only = settings(
        paper_futures_worker_enabled=True, okx_futures_market_data_enabled=True
    )
    assert worker_only.paper_futures_execution_enabled is False


def test_paper_futures_execution_allowed_only_in_simulated_paper():
    enabled = settings(
        paper_futures_execution_enabled=True,
        okx_futures_market_data_enabled=True,
        paper_futures_worker_enabled=True,
        **ACCOUNT_READ,
    )
    assert enabled.paper_futures_execution_enabled is True
    assert enabled.live_trading_enabled is False
    for values in (
        {"live_trading_enabled": True},
        {"exchange_provider": "okx"},
    ):
        with pytest.raises(ValidationError):
            settings(
                paper_futures_execution_enabled=True,
                okx_futures_market_data_enabled=True,
                **values,
            )
    # Without futures market data the LIVE refusal is the flag's own rule.
    with pytest.raises(ValidationError, match="LIVE_TRADING_ENABLED=false"):
        settings(paper_futures_execution_enabled=True, live_trading_enabled=True)
    with pytest.raises(ValidationError, match="EXCHANGE_PROVIDER=paper"):
        settings(paper_futures_execution_enabled=True, exchange_provider="okx")
    with pytest.raises(ValidationError):
        settings(
            paper_futures_execution_enabled=True,
            okx_futures_market_data_enabled=True,
            execution_mode=ExecutionMode.LIVE,
            live_trading_enabled=True,
            live_trading_confirmation="ENABLE_REAL_MONEY",
            exchange_provider="okx",
        )


def test_paper_futures_fee_rates_parse_and_are_bounded():
    current = settings(
        paper_futures_maker_fee_rate=Decimal("-0.0001"),
        paper_futures_taker_fee_rate=Decimal("0.0005"),
    )
    assert current.paper_futures_maker_fee_rate == Decimal("-0.0001")
    assert current.paper_futures_taker_fee_rate == Decimal("0.0005")


@pytest.mark.parametrize(
    ("values", "match"),
    [
        ({"paper_futures_maker_fee_rate": Decimal("-0.002")}, "MAKER_FEE_RATE"),
        ({"paper_futures_maker_fee_rate": Decimal("0.02")}, "MAKER_FEE_RATE"),
        ({"paper_futures_taker_fee_rate": Decimal("-0.0001")}, "TAKER_FEE_RATE"),
        ({"paper_futures_taker_fee_rate": Decimal("0.011")}, "TAKER_FEE_RATE"),
        ({"paper_futures_slippage_bps": Decimal("-1")}, "PAPER_FUTURES_SLIPPAGE_BPS"),
        ({"paper_futures_slippage_bps": Decimal("501")}, "PAPER_FUTURES_SLIPPAGE_BPS"),
        (
            {"paper_futures_reduce_fallback_slippage_bps": Decimal("-1")},
            "REDUCE_FALLBACK_SLIPPAGE_BPS",
        ),
        (
            {"paper_futures_reduce_fallback_max_age_seconds": Decimal("0")},
            "REDUCE_FALLBACK_MAX_AGE_SECONDS",
        ),
        ({"paper_futures_fx_max_age_seconds": Decimal("-5")}, "FX_MAX_AGE_SECONDS"),
        (
            {"paper_futures_funding_mark_max_gap_seconds": Decimal("0")},
            "FUNDING_MARK_MAX_GAP_SECONDS",
        ),
        ({"paper_futures_liquidation_fee_rate": Decimal("-0.001")}, "LIQUIDATION_FEE_RATE"),
        ({"paper_futures_max_combined_exposure_pct": Decimal("0")}, "COMBINED_EXPOSURE_PCT"),
        ({"paper_futures_max_combined_exposure_pct": Decimal("1.5")}, "COMBINED_EXPOSURE_PCT"),
    ],
)
def test_invalid_paper_futures_settings_are_rejected(values, match):
    with pytest.raises(ValidationError, match=match):
        settings(**values)


def test_account_read_requires_market_data_and_all_credentials():
    with pytest.raises(ValidationError, match="requires OKX_FUTURES_MARKET_DATA_ENABLED"):
        settings(okx_futures_account_read_enabled=True, **CREDS)
    with pytest.raises(ValidationError, match="OKX_READONLY_API_KEY"):
        settings(
            okx_futures_market_data_enabled=True,
            okx_futures_account_read_enabled=True,
            okx_readonly_api_key="KEY-abcdef",
        )
    enabled = settings(
        okx_futures_market_data_enabled=True,
        okx_futures_account_read_enabled=True,
        **CREDS,
    )
    creds = read_only_credentials_from_settings(enabled)
    assert creds.api_key == "KEY-abcdef"


def test_futures_data_refuses_live_or_non_paper_execution():
    with pytest.raises(ValidationError, match="LIVE_TRADING_ENABLED=false"):
        settings(
            okx_futures_market_data_enabled=True,
            live_trading_enabled=True,
        )
    with pytest.raises(ValidationError, match="https"):
        settings(okx_futures_market_data_enabled=True, okx_api_url="http://eea.okx.com")


@pytest.mark.parametrize(
    ("values", "match"),
    [
        ({"okx_futures_symbols": "BTC/USD"}, "Unsupported OKX_FUTURES_SYMBOLS"),
        ({"okx_futures_instrument_pins": "BTC/USD:XPERP"}, "SYMBOL=INSTRUMENT_ID"),
        ({"okx_futures_instrument_pins": "SOL/USD:XPERP=SOL-X"}, "not in OKX_FUTURES_SYMBOLS"),
        ({"okx_futures_funding_model": "guess"}, "OKX_FUTURES_FUNDING_MODEL"),
        ({"okx_futures_max_market_age_seconds": Decimal("0")}, "MAX_MARKET_AGE"),
        ({"okx_http_user_agent": " "}, "OKX_HTTP_USER_AGENT"),
    ],
)
def test_invalid_futures_settings_are_rejected(values, match):
    with pytest.raises(ValidationError, match=match):
        settings(**values)


def test_pins_and_settle_currencies_parse():
    current = settings(
        okx_futures_instrument_pins="BTC/USD:XPERP=BTC-USD_UM_XPERP-310404",
        okx_futures_verified_settle_currencies="usdc, USD",
        okx_futures_funding_model="NONE",
    )
    assert current.okx_futures_instrument_pin_map == {
        "BTC/USD:XPERP": "BTC-USD_UM_XPERP-310404"
    }
    assert current.okx_futures_verified_settle_currency_set == {"USDC", "USD"}
    assert current.okx_futures_funding_model == "none"


def test_credentials_are_never_rendered():
    current = settings(**CREDS)
    rendered = repr(current) + str(current) + current.model_dump_json()
    rendered += json.dumps(current.model_dump(mode="json"))
    for secret in CREDS.values():
        assert secret not in rendered


def test_paper_venue_refuses_futures_and_live_stays_unimplemented():
    venue = PaperExecutionVenue()
    venue.capabilities.validate(action=TradeAction.BUY, order_type="market")
    with pytest.raises(ExecutionVenueCapabilityError, match="FUTURES"):
        venue.capabilities.validate(
            action=TradeAction.BUY,
            order_type="market",
            market_type=MarketType.FUTURES,
        )

    class LiveSettings:
        exchange_provider = "okx"
        execution_mode = ExecutionMode.LIVE

    with pytest.raises(ExecutionVenueError, match="LIVE execution provider is not implemented"):
        create_execution_venue(LiveSettings())

    class OkxPaperSettings:
        exchange_provider = "okx"
        execution_mode = ExecutionMode.PAPER

    with pytest.raises(ExecutionVenueError):
        create_execution_venue(OkxPaperSettings())
