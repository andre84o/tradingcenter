"""P8b: backtest fee per venue and market type.

docs/multi-venue-inventory.md, "Avgifter per börs i backtest (P8b)". Kraken
SPOT keeps PAPER_FEE_BPS byte-identically unless
RESEARCH_BACKTEST_FEE_MARKET=okx:FUTURES (owner's decision 2026-10-25: Kraken
history, OKX futures costs); OKX needs an operator-verified rate and refuses
without one; no fallback across venues.
"""
import ast
from decimal import Decimal
from pathlib import Path

import pytest

from app.config import Settings
from app.services.backtest_fees import (
    BacktestFeeUnavailable,
    backtest_fee,
    backtest_fee_bps,
)
from app.services.research_validation_checkpoint import (
    validation_checkpoint_fingerprint,
)
from app.services.walk_forward_runner import build_walk_forward_execution_protocol

CANDIDATE = {
    "id": "00000000-0000-0000-0000-0000000000c1", "lineage": "golden",
    "strategy_type": "weighted_signal_v1",
    "genome": {"strategy_type": "weighted_signal_v1", "min_confidence": 0.3},
}
OKX_SPOT = {"venue": "okx", "market_type": "SPOT"}
OKX_FUTURES = {"venue": "okx", "market_type": "FUTURES"}


def _settings(**values):
    return Settings(_env_file=None, **values)


def test_kraken_spot_is_paper_fee_bps():
    settings = _settings()
    assert backtest_fee_bps(settings) == Decimal("40") == settings.paper_fee_bps
    assert backtest_fee_bps(settings, venue="kraken", market_type="SPOT") == Decimal("40")
    assert str(backtest_fee_bps(settings)) == str(settings.paper_fee_bps)
    fee = backtest_fee(_settings(paper_fee_bps="25"))
    assert (fee.fee_bps, fee.market, fee.source) == (Decimal("25"), "kraken:SPOT", "PAPER_FEE_BPS")


OKX_COSTS = {"research_backtest_fee_market": "okx:FUTURES",
             "paper_futures_taker_fee_rate": "0.0005",
             "paper_futures_maker_fee_rate": "0.0002"}


def test_kraken_history_can_be_charged_the_okx_futures_fee():
    settings = _settings(paper_fee_bps="10", **OKX_COSTS)
    fee = backtest_fee(settings)
    assert (fee.fee_bps, fee.market) == (Decimal("5"), "kraken:SPOT")
    assert fee.source.startswith("PAPER_FUTURES_TAKER_FEE_RATE")
    assert backtest_fee_bps(settings, venue="kraken", market_type="SPOT") == Decimal("5")
    protocol = build_walk_forward_execution_protocol(settings, genome=CANDIDATE["genome"])
    assert Decimal(protocol["fee_bps"]) == Decimal("5")


def test_okx_costs_refuse_without_the_futures_rate_and_move_the_checkpoint():
    # No fallback to PAPER_FEE_BPS (Kraken PAPER's own fee).
    with pytest.raises(BacktestFeeUnavailable) as refused:
        backtest_fee(_settings(research_backtest_fee_market="okx:FUTURES"))
    assert (refused.value.reason_code, refused.value.market) == (
        "backtest_fee_unverified", "okx:FUTURES")
    with pytest.raises(BacktestFeeUnavailable):
        validation_checkpoint_fingerprint(
            candidate=CANDIDATE, settings=_settings(research_backtest_fee_market="okx:FUTURES"))
    kraken_fee = validation_checkpoint_fingerprint(
        candidate=CANDIDATE, settings=_settings(paper_fee_bps="10"))
    okx_fee = validation_checkpoint_fingerprint(
        candidate=CANDIDATE, settings=_settings(paper_fee_bps="10", **OKX_COSTS))
    assert okx_fee != kraken_fee
    # Under OKX costs Kraken PAPER's fee no longer moves the checkpoint.
    assert validation_checkpoint_fingerprint(
        candidate=CANDIDATE, settings=_settings(paper_fee_bps="25", **OKX_COSTS)) == okx_fee


def test_research_fee_market_is_validated():
    with pytest.raises(ValueError, match="RESEARCH_BACKTEST_FEE_MARKET"):
        _settings(research_backtest_fee_market="okx:SPOT")


def test_okx_rates_are_verified_settings_in_bps():
    settings = _settings(
        research_okx_spot_taker_fee_rate="0.001",
        paper_futures_taker_fee_rate="0.0005",
    )
    spot = backtest_fee(settings, **OKX_SPOT)
    futures = backtest_fee(settings, **OKX_FUTURES)
    assert (spot.fee_bps, spot.source) == (Decimal("10"), "RESEARCH_OKX_SPOT_TAKER_FEE_RATE")
    assert (futures.fee_bps, futures.source) == (Decimal("5"), "PAPER_FUTURES_TAKER_FEE_RATE")


@pytest.mark.parametrize(
    "market, values, code",
    [
        # Unverified: no fallback to PAPER_FEE_BPS or to the other OKX rate.
        (OKX_SPOT, {"paper_futures_taker_fee_rate": "0.0005"}, "backtest_fee_unverified"),
        (OKX_FUTURES, {"research_okx_spot_taker_fee_rate": "0.001"}, "backtest_fee_unverified"),
        ({"venue": "kraken", "market_type": "FUTURES"}, {}, "backtest_market_unsupported"),
        ({"venue": "binance", "market_type": "SPOT"}, {}, "backtest_market_unsupported"),
        ({"venue": "okx", "market_type": None}, {}, "backtest_market_unsupported"),
    ],
)
def test_unverified_or_unknown_markets_refuse(market, values, code):
    with pytest.raises(BacktestFeeUnavailable) as refused:
        backtest_fee(_settings(**values), **market)
    assert refused.value.reason_code == code


@pytest.mark.parametrize("value", ["-0.0001", "0.02"])
def test_okx_spot_rate_is_bounded(value):
    with pytest.raises(ValueError, match="RESEARCH_OKX_SPOT_TAKER_FEE_RATE"):
        _settings(research_okx_spot_taker_fee_rate=value)


def test_checkpoints_carry_the_resolved_fee_and_refuse_without_one():
    unverified = _settings()
    kraken = validation_checkpoint_fingerprint(candidate=CANDIDATE, settings=unverified)
    with pytest.raises(BacktestFeeUnavailable):
        validation_checkpoint_fingerprint(
            candidate=CANDIDATE, settings=unverified, history_source=OKX_SPOT,
        )
    # Setting an OKX rate never moves a Kraken checkpoint ...
    low = _settings(research_okx_spot_taker_fee_rate="0.001")
    high = _settings(research_okx_spot_taker_fee_rate="0.002")
    assert validation_checkpoint_fingerprint(candidate=CANDIDATE, settings=low) == kraken
    # ... and a changed OKX rate invalidates the OKX checkpoint.
    assert validation_checkpoint_fingerprint(
        candidate=CANDIDATE, settings=low, history_source=OKX_SPOT,
    ) != validation_checkpoint_fingerprint(
        candidate=CANDIDATE, settings=high, history_source=OKX_SPOT,
    )


def test_walk_forward_protocol_keeps_the_kraken_fee():
    protocol = build_walk_forward_execution_protocol(_settings(), genome=CANDIDATE["genome"])
    assert protocol["fee_bps"] == "40"


RESEARCH_FEE_MODULES = (
    "app/services/research_validation.py",
    "app/services/research_validation_checkpoint.py",
    "app/services/walk_forward_runner.py",
    "scripts/run_research_orchestrator.py",
)


@pytest.mark.parametrize("path", RESEARCH_FEE_MODULES)
def test_research_reads_the_fee_only_through_backtest_fees(path):
    tree = ast.parse(Path(path).read_text())
    direct = [
        node.lineno for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and node.attr == "paper_fee_bps"
    ]
    assert direct == [], f"{path} reads paper_fee_bps directly at {direct}"


def test_the_ai_cost_text_follows_the_fee_research_charges():
    from app.services.backtest_fees import research_cost_text

    okx = Settings(_env_file=None, research_backtest_fee_market="okx:FUTURES",
                   paper_futures_taker_fee_rate=Decimal("0.0005"), paper_slippage_bps=Decimal("5"))
    assert research_cost_text(okx) == (
        "5 bps avgift (OKX FUTURES taker) + 5 bps slippage per sida (0,20 % tur och retur)")
    kraken = Settings(_env_file=None, paper_fee_bps=Decimal("10"), paper_slippage_bps=Decimal("5"))
    assert research_cost_text(kraken).endswith("(0,30 % tur och retur)")
    unset = Settings(_env_file=None, research_backtest_fee_market="okx:FUTURES",
                     paper_futures_taker_fee_rate=None)
    assert research_cost_text(unset).startswith("avgift ej verifierad")
