"""PAPER-only OKX USDC migration safeguards and currency conversion."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.services.market_data.adapter import RealtimeTicker, create_market_data_adapter
from app.services.market_data.paper_usdc_fx import (
    PaperUSDQuoteConverter,
    QuoteConversionError,
    USDCUSDQuote,
    parse_kraken_usdcusd_ticker,
)
from app.services.postgres_repositories import (
    ColonyRepositoryError,
    PostgresColonyRepository,
)
from app.workers.realtime_execution import RealtimePaperExecutionWorker


def _quote() -> USDCUSDQuote:
    return USDCUSDQuote(
        bid=Decimal("0.9998"),
        ask=Decimal("0.9999"),
        observed_at=datetime.now(timezone.utc),
    )


class _Oracle:
    async def get_quote(self):
        return _quote()


def _reference():
    return {
        "last_price": Decimal("100"),
        "bid_price": Decimal("99"),
        "ask_price": Decimal("101"),
        "observed_at": datetime.now(timezone.utc),
        "source": "okx_ws_v5_tickers",
    }


def test_fx_quote_parser_requires_liquidity_and_safe_peg():
    payload = {
        "error": [],
        "result": {
            "USDCUSD": {
                "b": ["0.9998"], "a": ["0.9999"],
                "v": ["1500", "2000"],
            }
        },
    }
    parsed = parse_kraken_usdcusd_ticker(payload)
    assert parsed.bid == Decimal("0.9998")
    assert parsed.ask == Decimal("0.9999")
    payload["result"]["USDCUSD"]["b"][0] = "0.96"
    with pytest.raises(QuoteConversionError, match="depeg"):
        parse_kraken_usdcusd_ticker(payload)
    payload["result"]["USDCUSD"]["b"][0] = "0.9998"
    payload["result"]["USDCUSD"]["v"][1] = "0"
    with pytest.raises(QuoteConversionError):
        parse_kraken_usdcusd_ticker(payload)


def test_converter_does_not_silently_treat_usdc_as_usd():
    converter = PaperUSDQuoteConverter(_Oracle())
    result = asyncio.run(converter.normalize_market_reference(
        exchange="okx", symbol="BTC/USDC", reference=_reference(),
    ))
    assert result["last_price"] == Decimal("99.9800")
    assert result["bid_price"] == Decimal("98.9802")
    assert result["ask_price"] == Decimal("100.9899")
    assert result["fx_source"] == "kraken_public_USDCUSD"
    assert result["quote_currency"] == "USDC"
    assert result["account_currency"] == "USD"
    assert result["native_last_price_usdc"] == "100"

    with pytest.raises(QuoteConversionError, match="Unexpected OKX"):
        asyncio.run(converter.normalize_market_reference(
            exchange="okx", symbol="BTC/USD", reference=_reference(),
        ))


def _settings(**overrides):
    values = {
        "database_backend": "postgres",
        "database_url": "postgresql://test",
        "market_data_provider": "okx",
        "market_data_symbols": "BTC/USDC,ETH/USDC",
        "okx_paper_cutover_enabled": True,
        "paper_fee_bps": Decimal("20"),
        "paper_slippage_bps": Decimal("5"),
    }
    values.update(overrides)
    return Settings(**values)


def test_paper_okx_requires_approval_and_matching_fees():
    settings = _settings()
    assert settings.execution_mode.value == "paper"
    assert create_market_data_adapter(settings).provider == "okx"
    with pytest.raises(ValidationError, match="OKX_PAPER_CUTOVER_ENABLED"):
        Settings(
            database_backend="postgres", database_url="postgresql://test",
            market_data_provider="okx",
        )
    with pytest.raises(ValidationError, match="exactly BTC/USDC"):
        _settings(market_data_symbols="BTC/USD,ETH/USD")
    with pytest.raises(ValidationError, match="costs must match"):
        _settings(paper_fee_bps=Decimal("40"))


def test_paper_okx_refuses_live_even_with_cutover_flag():
    with pytest.raises(ValidationError, match="simulated PAPER"):
        _settings(execution_mode="live")


def test_repository_preflight_blocks_legacy_position_and_unsettled_order():
    repo = PostgresColonyRepository(
        database_url="postgresql://test",
        paper_fx_converter=PaperUSDQuoteConverter(_Oracle()),
    )

    async def old_position(*args, **kwargs):
        return {"incompatible_positions": 1, "unsettled_orders": 0}

    repo._fetchone = old_position
    with pytest.raises(ColonyRepositoryError, match="legacy"):
        asyncio.run(repo.assert_okx_paper_cutover_ready())

    async def pending_order(*args, **kwargs):
        return {"incompatible_positions": 0, "unsettled_orders": 1}

    repo._fetchone = pending_order
    with pytest.raises(ColonyRepositoryError, match="unsettled"):
        asyncio.run(repo.assert_okx_paper_cutover_ready())

    async def clear(*args, **kwargs):
        return {"incompatible_positions": 0, "unsettled_orders": 0}

    repo._fetchone = clear
    asyncio.run(repo.assert_okx_paper_cutover_ready())


def test_repository_fx_rate_protects_agent_equity_lookup():
    repo = PostgresColonyRepository(
        database_url="postgresql://test",
        paper_fx_converter=PaperUSDQuoteConverter(_Oracle()),
    )

    async def latest(*args, **kwargs):
        return _reference()

    stored_fx = []

    async def save_fx_observation(**kwargs):
        stored_fx.append(kwargs)
        return 7

    repo._fetchone = latest
    repo.save_fx_observation = save_fx_observation
    result = asyncio.run(repo.get_latest_market_reference(
        exchange="okx", symbol="BTC/USDC",
    ))
    assert result["bid_price"] == Decimal("98.9802")
    # The exact FX quote is stored and referenced (migration 109).
    assert result["fx_observation_id"] == 7
    assert stored_fx[0]["base_currency"] == "USDC"
    assert stored_fx[0]["quote_currency"] == "USD"
    price = asyncio.run(repo.get_latest_market_price(
        exchange="okx", symbol="BTC/USDC",
    ))
    assert price == Decimal("99.9800")


def test_realtime_exit_uses_fx_normalized_bid_not_native_bid(monkeypatch):
    import app.workers.realtime_execution as realtime

    class MarketRepo:
        async def upsert_realtime_price(self, data):
            assert data["bid_price"] == Decimal("99")
            assert data["exchange"] == "okx"
            return 123

    class ColonyRepo:
        async def get_realtime_open_positions(self, *, symbol):
            return [{"agent_id": "agent-1", "symbol": symbol}]

        async def normalize_paper_market_reference(
            self, *, exchange, symbol, reference,
        ):
            return await PaperUSDQuoteConverter(_Oracle()).normalize_market_reference(
                exchange=exchange, symbol=symbol, reference=reference
            )

    captured = []

    async def fake_exit(**kwargs):
        captured.append(kwargs)
        return True

    monkeypatch.setattr(realtime, "protective_exit_reason", lambda **kwargs: "stop_loss")
    monkeypatch.setattr(realtime, "execute_paper_protective_exit", fake_exit)

    worker = RealtimePaperExecutionWorker(
        settings=SimpleNamespace(
            realtime_price_persist_seconds=1,
            realtime_position_refresh_seconds=1,
        ),
        market_repository=MarketRepo(),
        colony_repository=ColonyRepo(),
    )
    ticker = RealtimeTicker(
        exchange="okx", source="okx_ws_v5_tickers",
        symbol="BTC/USDC", observed_at=datetime.now(timezone.utc),
        last_price=Decimal("100"),
        bid_price=Decimal("99"),
        ask_price=Decimal("101"),
    )
    assert asyncio.run(worker.handle_ticker(ticker)) == 1
    assert captured[0]["trigger_price"] == Decimal("98.9802")
    assert captured[0]["market_reference"]["fx_usdcusd_bid"] == "0.9998"
    assert captured[0]["market_reference"]["market_observation_id"] == 123
