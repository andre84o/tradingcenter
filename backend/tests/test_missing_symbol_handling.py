"""A requested symbol without history fails challenger eligibility.

The 2026-10-20 XRP/USD and DOGE/USD trend-following v3 runs found no candles
for either symbol, yet validation reported ``validated`` from the BTC/USD and
ETH/USD results carried over from earlier runs, and ``diagnose`` crashed with
``KeyError: 'history_end'``.
"""

import asyncio
import importlib.util
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.config import Settings
from app.services.research_validation import (
    CHALLENGER_ELIGIBILITY_V1,
    CHALLENGER_ELIGIBILITY_V2,
    _challenger_rejection_details,
    challenger_eligibility,
    validate_strategy_candidate,
)
from app.services.research_validation_checkpoint import (
    validation_checkpoint_fingerprint,
)
from tests.test_challenger_eligibility_v2 import _trend_v3

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _carried_over_trend_v3() -> dict:
    per_symbol = _trend_v3()
    for value in per_symbol.values():
        value["carried_over"] = True
    return per_symbol


@pytest.mark.parametrize(
    "version", [CHALLENGER_ELIGIBILITY_V1, CHALLENGER_ELIGIBILITY_V2]
)
def test_requested_symbol_without_history_fails_every_version(version):
    with_results = _carried_over_trend_v3()
    per_symbol = {
        **with_results,
        "XRP/USD": {"status": "insufficient_history"},
    }
    baseline = challenger_eligibility(
        per_symbol=with_results, settings=Settings(), version=version
    )
    result = challenger_eligibility(
        per_symbol=per_symbol, settings=Settings(), version=version
    )

    assert result["eligible"] is False
    assert result["reason"] == "missing_history_for_symbol"
    assert result["missing_history_symbols"] == ["XRP/USD"]
    # The version's own checks are unchanged; only the verdict is closed.
    assert result["checks"] == baseline["checks"]
    assert result.get("risk_adjusted_checks") == baseline.get(
        "risk_adjusted_checks"
    )
    assert _challenger_rejection_details(result)["rejection_reason"] == (
        "missing_history_for_symbol"
    )


def test_every_missing_symbol_is_listed():
    per_symbol = {
        "DOGE/USD": {"status": "insufficient_history"},
        "XRP/USD": {"status": "insufficient_history"},
    }
    result = challenger_eligibility(
        per_symbol=per_symbol,
        settings=Settings(),
        version=CHALLENGER_ELIGIBILITY_V2,
    )

    assert result["eligible"] is False
    assert result["reason"] == "missing_history_for_symbol"
    assert result["missing_history_symbols"] == ["DOGE/USD", "XRP/USD"]


def test_carried_over_symbols_are_not_missing():
    result = challenger_eligibility(
        per_symbol=_carried_over_trend_v3(),
        settings=Settings(),
        version=CHALLENGER_ELIGIBILITY_V2,
    )

    # Trend-following v3 stays validated through the risk-adjusted path.
    assert result["eligible"] is True
    assert result["reason"] == "risk_adjusted_challenger_gates_passed"
    assert "missing_history_symbols" not in result


def test_validation_of_a_symbol_without_candles_is_rejected():
    (spec,) = _load("run_trend_following_candidates").build_candidates(
        "trend-following-candidates-v3"
    )
    candidate = {
        "id": str(spec["id"]),
        "lineage": spec["lineage"],
        "strategy_type": spec["strategy_type"],
        "genome": spec["genome"],
    }
    earlier = Settings(market_data_symbols="BTC/USD,ETH/USD")
    fingerprint = validation_checkpoint_fingerprint(
        candidate=candidate, settings=earlier, benchmark_interval=240
    )
    per_symbol = deepcopy(_trend_v3())
    for value in per_symbol.values():
        value["checkpoint_fingerprint"] = fingerprint
        value["checkpoint_symbols"] = ["BTC/USD", "ETH/USD"]
    candidate["validation_summary"] = {
        "per_symbol": per_symbol,
        "checkpointing": {
            "fingerprint": fingerprint,
            "symbols": ["BTC/USD", "ETH/USD"],
        },
    }

    class NoCandles:
        async def get_historical_candle_bounds(self, **kwargs):
            return None

    status, summary = asyncio.run(
        validate_strategy_candidate(
            candidate=candidate,
            settings=Settings(market_data_symbols="XRP/USD"),
            backtest_repository=NoCandles(),
        )
    )

    assert summary["checkpointing"]["carried_over_symbols"] == [
        "BTC/USD",
        "ETH/USD",
    ]
    assert summary["per_symbol"]["XRP/USD"]["status"] == (
        "insufficient_history"
    )
    assert status == "rejected"
    assert summary["rejection_reason"] == "missing_history_for_symbol"
    assert summary["challenger_eligibility"]["missing_history_symbols"] == [
        "XRP/USD"
    ]


def test_diagnose_reports_no_history_instead_of_crashing(monkeypatch, capsys):
    module = _load("run_breakout_trend_candidates")
    (spec,) = _load("run_trend_following_candidates").build_candidates(
        "trend-following-candidates-v3"
    )

    async def repositories(settings):
        return object(), object(), object()

    async def candidate_history(repository, candidates):
        return {"XRP/USD": {"status": "insufficient_history"}}

    async def load_candidate(repository, spec):
        return {"id": str(spec["id"])}

    calls = []

    async def trade_diagnosis_for(**kwargs):
        # What the VPS run printed before crashing on history["history_end"].
        calls.append(kwargs["symbol"])
        return {"windows": 0, "trade_count": 0}

    monkeypatch.setattr(module, "_repositories", repositories)
    monkeypatch.setattr(module, "_candidate_history", candidate_history)
    monkeypatch.setattr(module, "_load_candidate", load_candidate)
    monkeypatch.setattr(module, "_trade_diagnosis_for", trade_diagnosis_for)
    args = SimpleNamespace(symbol="XRP/USD", previous_candidate_id=None, days=30)

    payload = asyncio.run(module.cmd_diagnose(args, [spec]))

    expected = {
        "symbol": "XRP/USD",
        "status": "no_history",
        "reason": "insufficient_history",
        "windows": 0,
        "trades": 0,
    }
    assert payload == {
        "trade_diagnosis": [],
        "rule_pass_rates": [],
        "no_history": [expected],
    }
    assert calls == []
    assert '"status": "no_history"' in capsys.readouterr().out
