from decimal import Decimal

import pytest

from app.services.okx_adapter import (
    OKXAdapter,
    VenueShadowError,
    simulate_closed_long_episode,
)


def test_okx_regular_spot_taker_profile_is_non_executing() -> None:
    adapter = OKXAdapter()
    profile = adapter.profile(liquidity_mode="taker")

    assert adapter.execution_authority is False
    assert profile.venue == "okx"
    assert profile.profile_version == (
        "okx-eea-spot-regular-2026-09-25-v1"
    )
    assert profile.fee_bps == Decimal("20")
    assert profile.slippage_bps == Decimal("5")


def test_okx_shadow_simulates_same_market_path_costs() -> None:
    adapter = OKXAdapter()
    profile = adapter.profile(liquidity_mode="taker")

    result = simulate_closed_long_episode(
        trade_learning_outcome_id=(
            "11111111-1111-4111-8111-111111111111"
        ),
        symbol="BTC/USD",
        source_market_exchange="kraken",
        market_entry_price_usd="100",
        market_exit_price_usd="100",
        entry_notional_usd="100",
        entry_ai_cost_usd="0.10",
        actual_entry_cash_out_usd="100.40",
        actual_economic_pnl_usd="-0.90",
        profile=profile,
    )

    assert result["venue"] == "okx"
    assert result["liquidity_mode"] == "taker"
    assert result["fee_bps"] == Decimal("20")
    assert result["slippage_bps"] == Decimal("5")
    assert result["simulated_entry_fill_price_usd"] == (
        Decimal("100.0500")
    )
    assert result["simulated_exit_fill_price_usd"] == (
        Decimal("99.9500")
    )
    assert result["market_reference_return_pct"] == Decimal("0")
    assert result["simulated_economic_return_pct"] > Decimal("-0.7")
    assert result["improvement_vs_actual_economic_pct"] > Decimal("0")
    assert result["provenance"]["descriptive_only"] is True
    assert result["provenance"]["execution_authority"] is False
    assert (
        result["provenance"]["alternative_venue_orderbook_replayed"]
        is False
    )


def test_okx_maker_profile_uses_lower_fee() -> None:
    adapter = OKXAdapter()
    profile = adapter.profile(liquidity_mode="maker")

    assert profile.fee_bps == Decimal("10")


def test_okx_adapter_rejects_unknown_liquidity_mode() -> None:
    with pytest.raises(
        VenueShadowError,
        match="maker or taker",
    ):
        OKXAdapter().profile(liquidity_mode="magic")
