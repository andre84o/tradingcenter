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
    assert current.paper_futures_maintenance_enabled is False
    assert current.okx_futures_funding_model == "unverified"
    assert current.okx_futures_verified_settle_currency_set == frozenset()
    assert current.okx_http_user_agent == "TradingCenter-ConnectivityCheck/1.0"
    assert current.live_trading_enabled is False
    # Spot configuration is untouched by the futures settings.
    assert current.market_data_symbol_list == ["BTC/USD", "ETH/USD"]
    assert current.okx_futures_symbol_list == ["BTC/USD:XPERP", "ETH/USD:XPERP"]


ENABLED_PREREQUISITES = {
    "database_backend": "postgres",
    "database_url": "postgresql://example/db",
    "okx_futures_market_data_enabled": True,
    "okx_futures_account_read_enabled": True,
    "paper_futures_maintenance_enabled": True,
    "okx_futures_funding_model": "periodic",
    "okx_futures_verified_settle_currencies": "USDC",
    **CREDS,
}


def test_paper_futures_execution_requires_every_prerequisite():
    with pytest.raises(ValidationError, match="PAPER_FUTURES_EXECUTION_ENABLED requires"):
        settings(paper_futures_execution_enabled=True)
    for missing in (
        "okx_futures_account_read_enabled",
        "paper_futures_maintenance_enabled",
    ):
        values = {**ENABLED_PREREQUISITES, missing: False}
        if missing == "okx_futures_account_read_enabled":
            values["okx_futures_account_read_enabled"] = False
        with pytest.raises(ValidationError):
            settings(paper_futures_execution_enabled=True, **values)
    with pytest.raises(ValidationError, match="OKX_FUTURES_FUNDING_MODEL verified"):
        settings(
            paper_futures_execution_enabled=True,
            **{**ENABLED_PREREQUISITES, "okx_futures_funding_model": "unverified"},
        )
    with pytest.raises(ValidationError, match="OKX_FUTURES_VERIFIED_SETTLE_CURRENCIES"):
        settings(
            paper_futures_execution_enabled=True,
            **{**ENABLED_PREREQUISITES, "okx_futures_verified_settle_currencies": ""},
        )
    with pytest.raises(ValidationError, match="LIVE_TRADING_ENABLED=false"):
        settings(
            paper_futures_execution_enabled=True,
            live_trading_enabled=True,
            **ENABLED_PREREQUISITES,
        )
    enabled = settings(paper_futures_execution_enabled=True, **ENABLED_PREREQUISITES)
    assert enabled.paper_futures_execution_enabled is True
    assert enabled.paper_futures_max_gross_exposure_multiple == Decimal("1.0")


@pytest.mark.parametrize(
    ("values", "match"),
    [
        ({"paper_futures_max_gross_exposure_multiple": Decimal("3.5")}, "GROSS_EXPOSURE"),
        ({"paper_futures_max_book_participation": Decimal("0")}, "BOOK_PARTICIPATION"),
        ({"paper_futures_stress_move_pct": Decimal("1")}, "STRESS_MOVE"),
        ({"paper_futures_extra_slippage_bps": Decimal("-1")}, "EXTRA_SLIPPAGE"),
        ({"paper_futures_maintenance_enabled": True}, "requires OKX_FUTURES_MARKET_DATA_ENABLED"),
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
