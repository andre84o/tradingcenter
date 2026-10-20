"""promotion-gate-v2: raw benchmark comparison OR the risk-adjusted path.

Pure policy tests (no database). The trend-following v3 fixtures are the
real per-window returns of the 2026-10-20 VPS runs (see
test_challenger_eligibility_v2).
"""

from copy import deepcopy

from app.config import Settings
from app.services.promotion_gate import (
    PROMOTION_GATE_VERSION_V2,
    _historical_evidence,
    evaluate_promotion_policy,
    promotion_policy_snapshot,
    risk_adjusted_benchmark_path,
)
from app.services.research_validation import (
    CHALLENGER_ELIGIBILITY_V1,
    CHALLENGER_ELIGIBILITY_V2,
    challenger_eligibility,
)
from tests.test_challenger_eligibility_v2 import _symbol, _trend_v3


def _passing_metrics() -> tuple[dict, dict, dict]:
    champion = {
        "observation_count": 192,
        "actionable_signals": 40,
        "mean_action_quality_pct": "0.20",
        "positive_action_rate_pct": "52",
    }
    challenger = {
        "observation_count": 192,
        "actionable_signals": 44,
        "mean_action_quality_pct": "0.35",
        "positive_action_rate_pct": "58",
    }
    comparison = {
        "observation_count": 192,
        "mean_action_quality_delta_pct": "0.15",
        "positive_action_rate_delta_pct": "6",
    }
    return champion, challenger, comparison


def _historical(eligibility: dict) -> dict:
    return {
        "available": True,
        "challenger_eligibility": eligibility,
        "economic_evidence": {
            "net_pnl_available": True,
            "net_pnl_usd": "38.75",
            "execution_cost_available": True,
            "total_execution_cost_usd": "3.58",
        },
        "window_consistency": {"median_window_return_pct": "0.25"},
        "regime_evidence": {"regime_group_count": 3},
    }


def _evaluate(historical: dict) -> dict:
    champion, challenger, comparison = _passing_metrics()
    return evaluate_promotion_policy(
        champion_metrics=champion,
        challenger_metrics=challenger,
        comparison_metrics=comparison,
        historical_evidence=historical,
        evidence_policy={"status": "EVIDENCE_SUPPORTED"},
    )


def _eligibility(per_symbol: dict, version=CHALLENGER_ELIGIBILITY_V2):
    return challenger_eligibility(
        per_symbol=per_symbol, settings=Settings(), version=version
    )


def _fully_invested_winner() -> dict:
    # Beats both benchmarks in raw mean return, but one symbol's Sharpe is
    # below 0.5: only the raw benchmark path can carry it.
    volatile = ["12", "-9", "11", "-8", "10", "-7", "9", "-6"]
    return {
        "BTC/USD": _symbol(
            volatile,
            trades=40,
            drawdown="9",
            bh_delta="0.5",
            sma_delta="0.4",
        ),
        "ETH/USD": _symbol(
            ["3", "2", "4", "1", "3", "2", "5", "-1"],
            trades=40,
            drawdown="6",
            bh_delta="0.8",
            sma_delta="0.2",
        ),
    }


def test_low_exposure_strategy_promotes_through_the_risk_adjusted_path():
    eligibility = _eligibility(_trend_v3())
    assert eligibility["paths"] == {
        "raw_benchmark": False,
        "risk_adjusted": True,
    }

    result = _evaluate(_historical(eligibility))

    assert result["decision"] == "PROMOTED"
    assert result["promotion_gate_version"] == PROMOTION_GATE_VERSION_V2
    path = result["reason_details"]["benchmark_path"]
    assert path["path"] == "risk_adjusted"
    assert path["failed"] == []
    assert set(path["window_sharpe_per_symbol"]) == {"BTC/USD", "ETH/USD"}
    assert path["window_sharpe_per_symbol"]["BTC/USD"].startswith("0.6498")
    assert path["window_sharpe_per_symbol"]["ETH/USD"].startswith("1.0863")


def test_fully_invested_winner_still_promotes_through_raw_benchmarks():
    eligibility = _eligibility(_fully_invested_winner())
    assert eligibility["paths"] == {
        "raw_benchmark": True,
        "risk_adjusted": False,
    }

    result = _evaluate(_historical(eligibility))

    assert result["decision"] == "PROMOTED"
    # The raw path never consults the risk-adjusted one.
    assert "benchmark_path" not in result["reason_details"]


def test_v1_eligibility_with_raw_benchmark_pass_is_unchanged():
    eligibility = _eligibility(
        _fully_invested_winner(), version=CHALLENGER_ELIGIBILITY_V1
    )

    result = _evaluate(_historical(eligibility))

    assert result["decision"] == "PROMOTED"
    assert result["reason_details"] == {}


def test_low_sharpe_without_benchmark_win_is_rejected():
    weak = deepcopy(_trend_v3())
    # Same returns but noisier BTC: Sharpe below 0.5, benchmarks not beaten.
    windows = weak["BTC/USD"]["walk_forward"]["windows"]
    windows[0]["strategy"]["return_pct"] = "-12"
    eligibility = _eligibility(weak)
    assert eligibility["eligible"] is False

    result = _evaluate(_historical(eligibility))

    assert result["decision"] == "REJECTED"
    assert result["primary_reason_code"] == "benchmark_underperformance"
    detail = result["reason_details"]["benchmark_underperformance"]
    assert "min_window_sharpe_per_symbol" in detail["risk_adjusted_path"][
        "failed"
    ]


def test_v1_summary_cannot_use_the_risk_adjusted_path():
    # Stored v1 summaries have no risk-adjusted checks: fail closed.
    eligibility = _eligibility(_trend_v3(), version=CHALLENGER_ELIGIBILITY_V1)

    result = _evaluate(_historical(eligibility))

    assert result["decision"] == "REJECTED"
    assert "benchmark_underperformance" in result["reason_codes"]
    failed = result["reason_details"]["benchmark_underperformance"][
        "risk_adjusted_path"
    ]["failed"]
    assert "challenger_eligibility_version" in failed


def test_gate_rechecks_sharpe_and_drawdown_against_its_own_constants():
    # A research setting lower than 0.5 must not widen promotion.
    lenient = challenger_eligibility(
        per_symbol=_trend_v3(),
        settings=Settings(research_challenger_min_sharpe="0.1"),
        version=CHALLENGER_ELIGIBILITY_V2,
    )
    sharpe = lenient["risk_adjusted_checks"]["minimum_window_sharpe"]
    sharpe["per_symbol"]["BTC/USD"] = "0.3"
    assert sharpe["passed"] is True
    assert "min_window_sharpe_per_symbol" in risk_adjusted_benchmark_path(
        lenient
    )["failed"]

    deep = _eligibility(_trend_v3())
    deep["risk_adjusted_checks"]["drawdown_limit"]["actual_pct"] = "25"
    assert "max_drawdown_pct" in risk_adjusted_benchmark_path(deep)["failed"]


def test_missing_history_symbol_blocks_the_risk_adjusted_path():
    per_symbol = {
        **_trend_v3(),
        "XRP/USD": {"status": "insufficient_history"},
    }
    eligibility = _eligibility(per_symbol)

    result = _evaluate(_historical(eligibility))

    assert result["decision"] == "REJECTED"
    assert "benchmark_underperformance" in result["reason_codes"]


def test_policy_snapshot_records_the_gate_version_and_path():
    snapshot = promotion_policy_snapshot()

    assert snapshot["policy_version"] == "paper-promotion-gate-v2"
    assert snapshot["promotion_gate_version"] == PROMOTION_GATE_VERSION_V2
    assert snapshot["risk_adjusted_benchmark_path"] == {
        "challenger_eligibility_version": CHALLENGER_ELIGIBILITY_V2,
        "min_window_sharpe_per_symbol": "0.5",
        "max_drawdown_pct": "20",
        "required_checks": [
            "minimum_windows",
            "minimum_trades",
            "positive_mean_return",
            "drawdown_limit",
            "minimum_window_sharpe",
        ],
    }


def test_trend_following_v3_real_evidence_still_fails_window_consistency():
    # Through the gate's own evidence builder, as the repository calls it.
    per_symbol = _trend_v3()
    per_symbol["BTC/USD"]["walk_forward"]["strategy"].update(
        net_pnl_usd="17.67338301", total_execution_cost_usd="2.27604721"
    )
    per_symbol["ETH/USD"]["walk_forward"]["strategy"].update(
        net_pnl_usd="21.07955774", total_execution_cost_usd="1.30682239"
    )
    for value in per_symbol.values():
        value["walk_forward"]["regime_breakdown"] = {
            "bull": {},
            "bear": {},
            "range": {},
        }
    historical = _historical_evidence(
        {
            "per_symbol": per_symbol,
            "challenger_eligibility": _eligibility(per_symbol),
        }
    )

    result = _evaluate(historical)

    # The benchmark comparison now passes through the risk-adjusted path;
    # the pooled median of the 48 windows is exactly 0 (21 positive, 8 flat),
    # and the gate requires > 0.
    assert historical["window_consistency"]["median_window_return_pct"] == "0"
    assert result["reason_details"]["benchmark_path"]["path"] == (
        "risk_adjusted"
    )
    assert result["decision"] == "REJECTED"
    assert result["reason_codes"] == ["poor_window_consistency"]
