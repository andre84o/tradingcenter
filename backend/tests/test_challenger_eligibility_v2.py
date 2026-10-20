"""challenger-eligibility-v2: v1's raw benchmark path OR a risk-adjusted one.

The trend-following v3 fixtures are the real per-window returns of the
2026-10-20 VPS runs (BTC/USD candidate 60e369dc, ETH/USD same candidate,
24 windows each).
"""

import asyncio
import importlib.util
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest

from app.config import Settings
from app.services.research_validation import (
    CHALLENGER_ELIGIBILITY_V1,
    CHALLENGER_ELIGIBILITY_V2,
    _carried_over_per_symbol,
    _challenger_eligibility_v1,
    _challenger_rejection_details,
    challenger_eligibility,
    window_sharpe_annualized,
)
from app.services.research_validation_checkpoint import (
    validation_checkpoint_fingerprint,
)

BTC_RETURNS = [
    "-0.48085485", "-0.18225862", "2.09247687", "7.92568664",
    "-1.08706070", "-0.74964221", "2.06994027", "-0.59333110",
    "-0.26931425", "0", "0", "3.13833225", "-0.63941459", "-1.82098859",
    "4.07900481", "2.27617706", "-0.28680395", "-1.22488048",
    "4.25269601", "-1.38852447", "1.21138638", "-0.64924347", "0", "0",
]
ETH_RETURNS = [
    "1.60174545", "0.69571477", "5.00497196", "4.82585296", "0.07253969",
    "0.45666867", "2.20776734", "-1.10100267", "-0.30684119", "0", "0",
    "1.23492247", "-0.22806148", "-0.64589256", "2.08224544",
    "1.34654613", "0.41363037", "-0.46024451", "0.88559634", "0",
    "3.49806212", "-0.37434082", "-0.13032274", "0",
]


def _symbol(
    returns: list[str],
    *,
    trades: int,
    drawdown: str,
    bh_delta: str,
    sma_delta: str,
) -> dict:
    values = [Decimal(value) for value in returns]
    mean = sum(values) / len(values)
    return {
        "walk_forward": {
            "window_count": len(values),
            "windows": [
                {"strategy": {"return_pct": value}} for value in returns
            ],
            "strategy": {
                "trade_count": trades,
                "mean_return_pct": str(mean),
                "worst_max_drawdown_pct": drawdown,
            },
            "paired_deltas": {
                "strategy_minus_buy_and_hold_mean_pct": bh_delta,
                "strategy_minus_sma_trend_mean_pct": sma_delta,
            },
        }
    }


def _trend_v3() -> dict:
    return {
        # Deltas = strategy mean minus the logged benchmark means.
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
            sma_delta="-10.82219180",
        ),
    }


def test_sharpe_matches_the_research_report():
    btc = window_sharpe_annualized(
        [Decimal(value) for value in BTC_RETURNS], test_days=90
    )
    eth = window_sharpe_annualized(
        [Decimal(value) for value in ETH_RETURNS], test_days=90
    )

    # window_sharpe_annualized printed by the report on the VPS.
    assert abs(btc - Decimal("0.6498492621068885")) < Decimal("1e-12")
    assert abs(eth - Decimal("1.0863606636508845")) < Decimal("1e-12")
    assert window_sharpe_annualized([Decimal("1")], test_days=90) is None
    assert (
        window_sharpe_annualized([Decimal("1"), Decimal("1")], test_days=90)
        is None
    )


def test_v1_is_the_default_and_unchanged():
    per_symbol = _trend_v3()
    default = challenger_eligibility(per_symbol=per_symbol, settings=Settings())
    explicit = challenger_eligibility(
        per_symbol=per_symbol,
        settings=Settings(),
        version=CHALLENGER_ELIGIBILITY_V1,
    )

    assert default == explicit == _challenger_eligibility_v1(
        per_symbol=per_symbol, settings=Settings()
    )
    assert "version" not in default
    assert "risk_adjusted_checks" not in default
    assert default["eligible"] is False
    assert default["reason"] == "one_or_more_challenger_gates_failed"


def test_trend_following_v3_qualifies_through_the_risk_adjusted_path():
    v1 = challenger_eligibility(per_symbol=_trend_v3(), settings=Settings())
    v2 = challenger_eligibility(
        per_symbol=_trend_v3(),
        settings=Settings(),
        version=CHALLENGER_ELIGIBILITY_V2,
    )

    assert v2["version"] == CHALLENGER_ELIGIBILITY_V2
    assert v2["eligible"] is True
    assert v2["reason"] == "risk_adjusted_challenger_gates_passed"
    assert v2["paths"] == {"raw_benchmark": False, "risk_adjusted": True}
    # v1's checks are reported unchanged (Promotion Gate reads them).
    assert v2["checks"] == v1["checks"]
    assert v2["checks"]["beats_buy_and_hold_mean"]["passed"] is False
    sharpe = v2["risk_adjusted_checks"]["minimum_window_sharpe"]
    assert sharpe["passed"] is True
    assert Decimal(sharpe["actual_min"]) == Decimal(
        sharpe["per_symbol"]["BTC/USD"]
    )
    assert set(v2["risk_adjusted_checks"]) == {
        "minimum_windows",
        "minimum_trades",
        "positive_mean_return",
        "drawdown_limit",
        "minimum_window_sharpe",
    }
    assert _challenger_rejection_details(v2) == {}


def test_a_candidate_passing_v1_still_passes_v2():
    per_symbol = _trend_v3()
    for value in per_symbol.values():
        value["walk_forward"]["paired_deltas"] = {
            "strategy_minus_buy_and_hold_mean_pct": "1",
            "strategy_minus_sma_trend_mean_pct": "1",
        }
        # Constant window returns: no defined Sharpe, so only v1 can pass.
        value["walk_forward"]["windows"] = [
            {"strategy": {"return_pct": "1"}}
        ] * 24
    v2 = challenger_eligibility(
        per_symbol=per_symbol,
        settings=Settings(),
        version=CHALLENGER_ELIGIBILITY_V2,
    )

    assert v2["eligible"] is True
    assert v2["reason"] == "all_challenger_gates_passed"
    assert v2["paths"] == {"raw_benchmark": True, "risk_adjusted": False}


def test_every_symbol_must_clear_the_sharpe_floor():
    per_symbol = _trend_v3()
    v2_low_floor = challenger_eligibility(
        per_symbol=per_symbol,
        settings=Settings(research_challenger_min_sharpe=Decimal("0.6")),
        version=CHALLENGER_ELIGIBILITY_V2,
    )
    v2_high_floor = challenger_eligibility(
        per_symbol=per_symbol,
        settings=Settings(research_challenger_min_sharpe=Decimal("1.0")),
        version=CHALLENGER_ELIGIBILITY_V2,
    )

    assert v2_low_floor["eligible"] is True
    # ETH (1.09) clears 1.0 but BTC (0.65) does not: not eligible.
    assert v2_high_floor["eligible"] is False
    details = _challenger_rejection_details(v2_high_floor)
    assert details["failed_risk_adjusted_checks"] == ["minimum_window_sharpe"]


@pytest.mark.parametrize(
    "mutate,failed",
    [
        (
            lambda w: w["strategy"].update(mean_return_pct="-0.1"),
            "positive_mean_return",
        ),
        (
            lambda w: w["strategy"].update(worst_max_drawdown_pct="25"),
            "drawdown_limit",
        ),
        (
            lambda w: w["strategy"].update(trade_count=1),
            "minimum_trades",
        ),
        (
            lambda w: w.update(
                windows=[{"strategy": {"return_pct": "1"}}],
                window_count=1,
            ),
            "minimum_windows",
        ),
    ],
)
def test_risk_adjusted_path_keeps_the_quality_checks(mutate, failed):
    per_symbol = deepcopy(_trend_v3())
    for value in per_symbol.values():
        mutate(value["walk_forward"])
    v2 = challenger_eligibility(
        per_symbol=per_symbol,
        settings=Settings(),
        version=CHALLENGER_ELIGIBILITY_V2,
    )

    assert v2["eligible"] is False
    assert v2["risk_adjusted_checks"][failed]["passed"] is False


def test_missing_sharpe_fails_closed():
    per_symbol = _trend_v3()
    per_symbol["ETH/USD"]["walk_forward"]["windows"] = []
    v2 = challenger_eligibility(
        per_symbol=per_symbol,
        settings=Settings(),
        version=CHALLENGER_ELIGIBILITY_V2,
    )

    assert v2["risk_adjusted_checks"]["minimum_window_sharpe"]["passed"] is False
    assert v2["eligible"] is False


def test_unknown_version_is_rejected():
    with pytest.raises(ValueError, match="challenger eligibility"):
        challenger_eligibility(
            per_symbol=_trend_v3(), settings=Settings(), version="v3"
        )


@pytest.mark.parametrize(
    "update",
    [
        {"research_challenger_min_sharpe": Decimal("0")},
        {"research_challenger_eligibility_version": "v2"},
    ],
)
def test_invalid_settings_fail(update):
    with pytest.raises(ValueError):
        Settings(**update)


def test_validation_defaults_to_v2():
    assert (
        Settings().research_challenger_eligibility_version
        == CHALLENGER_ELIGIBILITY_V2
    )
    assert Settings().research_challenger_min_sharpe == Decimal("0.5")


# --- LATEST_RUN_ONLY_OVERWRITES_PREVIOUS ------------------------------------

CANDIDATE = {
    "id": "60e369dc-b5e4-50b9-8f5f-a6a64cffec32",
    "lineage": "trend-following-1d",
    "strategy_type": "research_rule_spec_v1",
    "genome": {"strategy_type": "research_rule_spec_v1", "lineage": "x"},
}


def _settings(symbols: str) -> Settings:
    return Settings(market_data_symbols=symbols)


def _previous_summary(symbols: str, *, legacy: bool = False) -> dict:
    settings = _settings(symbols)
    fingerprint = validation_checkpoint_fingerprint(
        candidate=CANDIDATE, settings=settings, benchmark_interval=240
    )
    per_symbol = {
        symbol: deepcopy(_trend_v3()[symbol])
        for symbol in settings.market_data_symbol_list
    }
    checkpointing = {"fingerprint": fingerprint}
    if not legacy:
        checkpointing["symbols"] = settings.market_data_symbol_list
        for value in per_symbol.values():
            value["checkpoint_fingerprint"] = fingerprint
            value["checkpoint_symbols"] = settings.market_data_symbol_list
    return {"per_symbol": per_symbol, "checkpointing": checkpointing}


@pytest.mark.parametrize("legacy", [False, True])
def test_earlier_symbol_is_kept_when_only_the_symbol_set_differs(legacy):
    candidate = {
        **CANDIDATE,
        "validation_summary": _previous_summary("BTC/USD", legacy=legacy),
    }
    kept = _carried_over_per_symbol(
        candidate=candidate,
        settings=_settings("ETH/USD"),
        benchmark_interval=240,
        current_symbols=["ETH/USD"],
    )

    assert set(kept) == {"BTC/USD"}
    assert kept["BTC/USD"]["carried_over"] is True
    assert kept["BTC/USD"]["checkpoint_symbols"] == ["BTC/USD"]
    assert kept["BTC/USD"]["checkpoint_fingerprint"] == (
        candidate["validation_summary"]["checkpointing"]["fingerprint"]
    )


def test_symbols_validated_now_are_not_carried_over():
    candidate = {
        **CANDIDATE,
        "validation_summary": _previous_summary("BTC/USD,ETH/USD"),
    }
    kept = _carried_over_per_symbol(
        candidate=candidate,
        settings=_settings("ETH/USD"),
        benchmark_interval=240,
        current_symbols=["ETH/USD"],
    )

    assert set(kept) == {"BTC/USD"}
    assert kept["BTC/USD"]["checkpoint_symbols"] == ["BTC/USD", "ETH/USD"]


@pytest.mark.parametrize(
    "change",
    [
        lambda c, s: c["genome"].update(stop_loss_pct=0.05),
        lambda c, s: s.update(paper_fee_bps=Decimal("20")),
        lambda c, s: s.update(research_validation_start_date="2020-01-01"),
    ],
)
def test_incompatible_earlier_results_are_dropped(change):
    candidate = deepcopy(
        {**CANDIDATE, "validation_summary": _previous_summary("BTC/USD")}
    )
    settings_update: dict = {"market_data_symbols": "ETH/USD"}
    change(candidate, settings_update)

    assert _carried_over_per_symbol(
        candidate=candidate,
        settings=Settings(**settings_update),
        benchmark_interval=240,
        current_symbols=["ETH/USD"],
    ) == {}


def test_report_reads_each_symbol_under_its_own_fingerprint():
    path = (
        Path(__file__).resolve().parents[1]
        / "scripts"
        / "run_breakout_trend_candidates.py"
    )
    spec = importlib.util.spec_from_file_location("step5b_report", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def row(symbol: str, index: int) -> dict:
        return {
            "symbol": symbol,
            "checkpoint_kind": "walk_forward",
            "payload": {"result": {"window": {"index": index}}},
        }

    rows = {
        "fp-btc": [row("BTC/USD", 2), row("BTC/USD", 1)],
        "fp-eth": [row("ETH/USD", 1), row("BTC/USD", 9)],
    }

    class Repository:
        async def get_validation_checkpoints(
            self, *, candidate_id, validation_fingerprint
        ):
            assert candidate_id == UUID(CANDIDATE["id"])
            return rows.get(validation_fingerprint, [])

    candidate = {
        "id": CANDIDATE["id"],
        "validation_summary": {
            "checkpointing": {"fingerprint": "fp-eth"},
            "per_symbol": {
                "BTC/USD": {"checkpoint_fingerprint": "fp-btc"},
                "ETH/USD": {"checkpoint_fingerprint": "fp-eth"},
            },
        },
    }
    windows = asyncio.run(module._checkpoint_windows(Repository(), candidate))

    assert sorted(windows) == ["BTC/USD", "ETH/USD"]
    # BTC rows under ETH's fingerprint (a stale row) are ignored.
    assert [w["window"]["index"] for w in windows["BTC/USD"]] == [1, 2]
    assert len(windows["ETH/USD"]) == 1
