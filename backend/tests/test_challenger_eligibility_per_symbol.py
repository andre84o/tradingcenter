"""Per-symbol challenger eligibility (RESEARCH_CHALLENGER_SYMBOL_MODE).

BTC/USD and ETH/USD use the real trend-following v3 window returns from
the v2 tests. XRP/USD and DOGE/USD are shaped like the 2026-10-20 VPS runs
(XRP: 24 windows, 75 trades, positive but Sharpe below 0.5; DOGE: 20
windows, 30 trades); their per-window returns are synthetic.
"""

from decimal import Decimal

import pytest

from app.config import Settings
from app.services.research_validation import (
    CHALLENGER_ELIGIBILITY_V2,
    challenger_eligibility,
)
from tests.test_challenger_eligibility_v2 import (
    BTC_RETURNS,
    ETH_RETURNS,
    _symbol,
)

XRP_RETURNS = ["3.0", "-1.5", "-1.0", "0.5"] * 6
DOGE_RETURNS = ["1.0", "-0.5", "0.5", "-1.2"] * 5


def _four_symbols() -> dict:
    return {
        "BTC/USD": _symbol(
            BTC_RETURNS,
            trades=87,
            drawdown="2.59106007",
            bh_delta="-14.41029958",
            sma_delta="-0.85134835",
        ),
        "ETH/USD": _symbol(
            ETH_RETURNS,
            trades=63,
            drawdown="2.22443200",
            bh_delta="-18.29930766",
            sma_delta="-0.50000000",
        ),
        "XRP/USD": _symbol(
            XRP_RETURNS,
            trades=75,
            drawdown="2.96092705",
            bh_delta="-20.0",
            sma_delta="-1.0",
        ),
        "DOGE/USD": _symbol(
            DOGE_RETURNS,
            trades=30,
            drawdown="1.98039881",
            bh_delta="-30.0",
            sma_delta="-2.0",
        ),
    }


def _settings(**overrides) -> Settings:
    return Settings(
        research_challenger_min_windows=4,
        research_challenger_min_trades=10,
        research_challenger_max_drawdown_pct=20,
        research_walk_forward_test_days=90,
        **overrides,
    )


def _per_symbol(per_symbol: dict) -> dict:
    return challenger_eligibility(
        per_symbol=per_symbol,
        settings=_settings(),
        version=CHALLENGER_ELIGIBILITY_V2,
        symbol_mode="per_symbol",
    )


def _status(result: dict) -> dict:
    return {row["symbol"]: row["status"] for row in result["symbols"]}


def test_trend_v3_validates_btc_eth_rejects_xrp_excludes_doge() -> None:
    result = _per_symbol(_four_symbols())

    assert _status(result) == {
        "BTC/USD": "validated",
        "DOGE/USD": "insufficient_data",
        "ETH/USD": "validated",
        "XRP/USD": "rejected",
    }
    assert result["eligible"] is True
    assert result["reason"] == "per_symbol_challenger_gates_passed"
    assert result["validated_symbols"] == ["BTC/USD", "ETH/USD"]
    assert result["rejected_symbols"] == ["XRP/USD"]
    assert result["insufficient_data_symbols"] == ["DOGE/USD"]
    assert result["paper_promotion_allowed"] is False
    # Top-level checks cover only the validated symbols.
    sharpe = result["risk_adjusted_checks"]["minimum_window_sharpe"]
    assert set(sharpe["per_symbol"]) == {"BTC/USD", "ETH/USD"}
    assert result["paths"]["risk_adjusted"] is True
    xrp = next(r for r in result["symbols"] if r["symbol"] == "XRP/USD")
    assert Decimal(xrp["window_sharpe"]) < Decimal("0.5")
    assert Decimal(xrp["window_sharpe"]) > Decimal("0")


def test_one_symbol_rejected_does_not_affect_another() -> None:
    symbols = _four_symbols()
    alone = _per_symbol({"BTC/USD": symbols["BTC/USD"]})
    with_xrp = _per_symbol(
        {"BTC/USD": symbols["BTC/USD"], "XRP/USD": symbols["XRP/USD"]}
    )
    btc_alone = next(r for r in alone["symbols"] if r["symbol"] == "BTC/USD")
    btc_with = next(
        r for r in with_xrp["symbols"] if r["symbol"] == "BTC/USD"
    )
    assert btc_alone == btc_with
    assert with_xrp["eligible"] is True


def test_insufficient_data_is_excluded_not_failed() -> None:
    symbols = _four_symbols()
    result = _per_symbol(
        {"BTC/USD": symbols["BTC/USD"], "DOGE/USD": symbols["DOGE/USD"]}
    )
    assert result["eligible"] is True
    assert result["rejected_symbols"] == []
    doge = next(r for r in result["symbols"] if r["symbol"] == "DOGE/USD")
    assert doge["status"] == "insufficient_data"
    assert doge["reason"] == "below_minimum_sample"
    assert doge["required"] == {"min_windows": 20, "min_trades": 50}


def test_only_insufficient_data_is_not_eligible() -> None:
    result = _per_symbol({"DOGE/USD": _four_symbols()["DOGE/USD"]})
    assert result["eligible"] is False
    assert result["reason"] == "insufficient_data_for_every_symbol"
    assert result["validated_symbols"] == []


def test_symbol_without_history_is_insufficient_data() -> None:
    symbols = _four_symbols()
    result = _per_symbol(
        {
            "BTC/USD": symbols["BTC/USD"],
            "SOL/USD": {
                "status": "insufficient_history",
                "reason": "insufficient_history",
            },
        }
    )
    sol = next(r for r in result["symbols"] if r["symbol"] == "SOL/USD")
    assert sol["status"] == "insufficient_data"
    assert sol["reason"] == "no_history"
    assert result["validated_symbols"] == ["BTC/USD"]


def test_no_symbol_passing_is_rejected() -> None:
    result = _per_symbol({"XRP/USD": _four_symbols()["XRP/USD"]})
    assert result["eligible"] is False
    assert result["reason"] == "no_symbol_passed_challenger_gates"
    assert result["evaluated_symbols"] == []


def test_all_symbols_mode_still_requires_every_symbol() -> None:
    symbols = _four_symbols()
    default = challenger_eligibility(
        per_symbol=symbols,
        settings=_settings(),
        version=CHALLENGER_ELIGIBILITY_V2,
    )
    explicit = challenger_eligibility(
        per_symbol=symbols,
        settings=_settings(),
        version=CHALLENGER_ELIGIBILITY_V2,
        symbol_mode="all",
    )
    assert default == explicit
    assert default["eligible"] is False
    assert "symbol_mode" not in default
    assert "symbols" not in default
    btc_eth = challenger_eligibility(
        per_symbol={k: symbols[k] for k in ("BTC/USD", "ETH/USD")},
        settings=_settings(),
        version=CHALLENGER_ELIGIBILITY_V2,
    )
    assert btc_eth["eligible"] is True


def test_settings_default_and_validation() -> None:
    settings = Settings()
    assert settings.research_challenger_symbol_mode == "all"
    assert settings.research_challenger_symbol_min_windows == 20
    assert settings.research_challenger_symbol_min_trades == 50
    with pytest.raises(ValueError):
        Settings(research_challenger_symbol_mode="some")
    with pytest.raises(ValueError):
        Settings(research_challenger_symbol_min_trades=0)
    with pytest.raises(ValueError):
        challenger_eligibility(
            per_symbol={},
            settings=settings,
            symbol_mode="some",
        )
