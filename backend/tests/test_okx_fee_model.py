"""S2: FEE_MODEL=okx-fees-v1, only OKX fees in the whole system.

docs/self-improving-system-plan.md, section 6b (owner decision 2026-10-27):
Kraken is a candle source only. A SPOT market costs the verified OKX SPOT
taker fee wherever its candles come from, OKX FUTURES costs the verified
futures taker fee, and Kraken SPOT PAPER fills charge the same SPOT fee.
The default ``legacy`` model stays byte-identical.
"""
from decimal import Decimal
from uuid import uuid4

import pytest

from app.config import Settings
from app.domain.models import PaperOrderRequest, TradeAction
from app.services.backtest_fees import (
    BacktestFeeUnavailable,
    backtest_fee,
    paper_spot_fee,
    research_cost_text,
)
from app.services.paper import execute_paper_order
from app.services.research_validation_checkpoint import (
    validation_checkpoint_fingerprint,
)
from app.services.walk_forward_runner import build_walk_forward_execution_protocol

CANDIDATE = {
    "id": "00000000-0000-0000-0000-0000000000c2", "lineage": "golden",
    "strategy_type": "weighted_signal_v1",
    "genome": {"strategy_type": "weighted_signal_v1", "min_confidence": 0.3},
}
# The production values (verified 2026-10-20 / 2026-10-25, owner 2026-10-27).
PRODUCTION = {
    "paper_fee_bps": "10",
    "okx_shadow_maker_fee_bps": "8",
    "okx_shadow_taker_fee_bps": "10",
    "okx_shadow_profile_version": "okx-eea-spot-regular-2026-10-20-v1",
    "research_backtest_fee_market": "okx:FUTURES",
    "paper_futures_maker_fee_rate": "0.0002",
    "paper_futures_taker_fee_rate": "0.0005",
}


def settings(**values):
    return Settings(_env_file=None, **{**PRODUCTION, **values})


def okx(**values):
    return settings(fee_model="okx-fees-v1", **values)


def test_default_is_legacy_and_unchanged():
    legacy = settings()
    assert legacy.fee_model == "legacy"
    assert backtest_fee(legacy).fee_bps == Decimal("5")  # okx:FUTURES on Kraken history
    fee = paper_spot_fee(legacy)
    assert (fee.fee_bps, fee.source) == (Decimal("10"), "PAPER_FEE_BPS")


def test_spot_costs_the_okx_spot_taker_wherever_the_candles_come_from():
    for venue in ("kraken", "okx"):
        fee = backtest_fee(okx(), venue=venue, market_type="SPOT")
        assert fee.fee_bps == Decimal("10")
        assert fee.market == "okx:SPOT"
        assert fee.source == "OKX SPOT taker (okx-eea-spot-regular-2026-10-20-v1)"
    assert backtest_fee(okx()).fee_bps == Decimal("10")  # NULL venue = Kraken SPOT history


def test_futures_cost_the_okx_futures_taker_and_refuse_unverified():
    assert backtest_fee(okx(), venue="okx", market_type="FUTURES").fee_bps == Decimal("5")
    with pytest.raises(BacktestFeeUnavailable) as refused:
        backtest_fee(okx(paper_futures_taker_fee_rate=None), venue="okx", market_type="FUTURES")
    assert refused.value.reason_code == "backtest_fee_unverified"
    with pytest.raises(BacktestFeeUnavailable) as unsupported:
        backtest_fee(okx(), venue="kraken", market_type="FUTURES")
    assert unsupported.value.reason_code == "backtest_market_unsupported"


def test_paper_and_research_charge_the_same_spot_fee_and_paper_fee_bps_is_not_read():
    for paper_fee_bps in ("1", "10", "40"):
        current = okx(paper_fee_bps=paper_fee_bps)
        assert paper_spot_fee(current) == backtest_fee(current)
        assert paper_spot_fee(current).fee_bps == Decimal("10")
    protocol = build_walk_forward_execution_protocol(okx(), genome=CANDIDATE["genome"])
    assert Decimal(protocol["fee_bps"]) == Decimal("10")


def test_one_okx_spot_fee_only():
    assert okx(research_okx_spot_taker_fee_rate="0.001").fee_model == "okx-fees-v1"
    with pytest.raises(ValueError, match="RESEARCH_OKX_SPOT_TAKER_FEE_RATE"):
        okx(research_okx_spot_taker_fee_rate="0.0005")
    with pytest.raises(ValueError, match="FEE_MODEL"):
        settings(fee_model="kraken")


def test_checkpoint_identity_moves_even_at_an_equal_fee():
    # Legacy Kraken history at PAPER_FEE_BPS=10 and OKX SPOT at 10 bps carry
    # the same number; the fee model keeps them apart.
    legacy = validation_checkpoint_fingerprint(
        candidate=CANDIDATE, settings=settings(research_backtest_fee_market="kraken:SPOT"))
    assert validation_checkpoint_fingerprint(candidate=CANDIDATE, settings=okx()) != legacy
    assert validation_checkpoint_fingerprint(
        candidate=CANDIDATE, settings=okx(paper_fee_bps="40")
    ) == validation_checkpoint_fingerprint(candidate=CANDIDATE, settings=okx())


def test_fill_records_its_fee_and_source():
    fee = paper_spot_fee(okx())
    fill = execute_paper_order(PaperOrderRequest(
        agent_id=uuid4(), symbol="BTC/USD", action=TradeAction.BUY,
        market_price_usd=Decimal("100"), notional_usd=Decimal("100"),
        cash_balance_usd=Decimal("1000"), fee_bps=fee.fee_bps, fee_source=fee.source,
        slippage_bps=Decimal("5"),
    ))
    assert fill.exchange_fee_usd == Decimal("0.1")
    assert (fill.fee_bps, fill.fee_source) == (Decimal("10"), fee.source)
    hold = execute_paper_order(PaperOrderRequest(
        agent_id=uuid4(), symbol="BTC/USD", action=TradeAction.HOLD,
        market_price_usd=Decimal("100"), cash_balance_usd=Decimal("1000"),
        fee_bps=fee.fee_bps, fee_source=fee.source,
    ))
    assert hold.fee_source is None


def test_cost_text_names_the_okx_spot_fee():
    assert "OKX SPOT taker" in research_cost_text(okx())
    assert "(0,30 % tur och retur)" in research_cost_text(okx())
