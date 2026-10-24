import importlib.util
import pytest
import random
from decimal import Decimal
from pathlib import Path

from app.domain.models import TradeAction
from app.services.agent_strategy_research_gates import (
    build_agent_strategy_research_entry_gate,
)
from app.services.strategy_registry import (
    evaluate_registered_strategy,
    research_history_candles_for_genome,
)

PATH = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "run_breakout_trend_candidates.py"
)
SPEC = importlib.util.spec_from_file_location(
    "run_breakout_trend_candidates", PATH
)
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


def test_four_independent_deterministic_candidates():
    first = module.build_candidates()
    second = module.build_candidates()

    assert [item["label"] for item in first] == ["A", "B", "C", "D"]
    assert [item["id"] for item in first] == [item["id"] for item in second]
    assert len({item["id"] for item in first}) == 4
    assert len({item["lineage"] for item in first}) == 4
    for item in first:
        genome = item["genome"]
        assert genome["strategy_type"] == "research_rule_spec_v1"
        assert research_history_candles_for_genome(
            genome, default=120
        ) == 240
        assert genome["rule_spec"]["required_features"] == []
        assert genome["trading_style"] == "swing"
        assert genome["research_evaluation_interval_minutes"] == (
            item["evidence"]["provenance"]["gate_branch"][
                "timeframe_minutes"
            ]
        )
        assert item["evidence"]["origin"] == "system_hypothesis"
        assert item["evidence"]["provenance"]["strategy_family"] == (
            "breakout_trend"
        )
        assert item["evidence"]["manual_design_fingerprint"] == (
            item["fingerprint"]
        )
        intervals = {
            rule["timeframe_minutes"]
            for rule in genome["rule_spec"]["entry_rules"]
        }
        assert intervals == {
            item["evidence"]["provenance"]["gate_branch"][
                "timeframe_minutes"
            ]
        }


def _snapshot(rng: random.Random) -> dict:
    return {
        "close_price": 100,
        "bollinger_breakout_up": rng.random() < 0.5,
        "breakout_retest_confirmation": rng.random() < 0.5,
        "volume_ratio_20": rng.choice([0.5, 1, 1.5]),
        "macd_histogram": rng.choice([-1, 0, 1]),
        "ema_200_distance_pct": rng.choice([-1, 0, 1]),
        "momentum_10_pct": rng.choice([-1, 0, 1]),
        "rsi_14": rng.choice([40, 50, 60]),
        "ema_200_warmup_complete": rng.random() < 0.8,
    }


def test_candidates_together_equal_the_momentum_gate():
    gate = build_agent_strategy_research_entry_gate("momentum-day")
    candidates = module.build_candidates()
    rng = random.Random(5)
    gate_hits = 0
    for _ in range(3000):
        snapshots = {5: _snapshot(rng), 15: _snapshot(rng)}
        any_candidate = any(
            evaluate_registered_strategy(
                genome=item["genome"], snapshots=snapshots
            ).action
            == TradeAction.BUY
            for item in candidates
        )
        expected = gate({"snapshots": snapshots})
        gate_hits += int(expected)
        assert any_candidate is expected
    assert gate_hits > 0


def _window(index: int, return_pct: str, regime: str, trades=()):
    return {
        "window": {"index": index},
        "strategy": {
            "trade_count": len(trades),
            "wins": sum(1 for item in trades if Decimal(item) > 0),
            "losses": sum(1 for item in trades if Decimal(item) <= 0),
            "return_pct": return_pct,
            "max_drawdown_pct": "1",
            "evaluated_steps": 10,
            "score_diagnostics": {"entry_signal_count": len(trades)},
            "trade_audit": [
                {
                    "quantity": "1",
                    "entry_fill_price_usd": "100",
                    "stop_loss_price_usd": "98",
                    "net_pnl_usd": pnl,
                    "gross_pnl_usd": pnl,
                    "exit_reason": "take_profit_exit",
                }
                for pnl in trades
            ],
        },
        "benchmarks": {"buy_and_hold": {"return_pct": "2"}},
        "regime": {"trend_regime": regime},
    }


def test_window_metrics_average_r_uses_stop_distance():
    metrics = module.window_metrics(
        [_window(1, "1", "bull", ["4", "-2"])], test_days=90
    )

    assert metrics["trade_count"] == 2
    assert metrics["win_rate_pct"] == 50.0
    assert metrics["average_r"] == 0.5
    assert metrics["positive_windows"] == 1


def test_evidence_label_never_claims_replication():
    def metrics(returns, regime="bull", trades=("1",)):
        return module.window_metrics(
            [
                _window(index, value, regime, trades)
                for index, value in enumerate(returns, start=1)
            ],
            test_days=90,
        )

    assert module.evidence_label(
        {"BTC/USD": metrics(["1"], trades=()),
         "ETH/USD": metrics(["1"], trades=())}
    )["evidence_level"] == "REJECTED"
    both_positive = module.evidence_label(
        {"BTC/USD": metrics(["1", "2"]), "ETH/USD": metrics(["1", "2"])}
    )
    assert both_positive["evidence_level"] == "EXPLORATORY_SIGNAL"
    assert module.evidence_label(
        {"BTC/USD": metrics(["-1", "-2"]), "ETH/USD": metrics(["-1"])}
    )["evidence_level"] == "REJECTED"


def test_trade_diagnostics_counts_losers_that_were_in_profit():
    def trade(entry, exit_, pnl):
        return {
            "entry_time": entry,
            "exit_time": exit_,
            "entry_fill_price_usd": "100",
            "quantity": "1",
            "stop_loss_price_usd": "98",
            "net_pnl_usd": pnl,
            "exchange_fee_usd": "0.2",
            "slippage_cost_usd": "0",
            "holding_minutes": 30,
            "exit_reason": "stop_loss_exit",
            "entry_market_regime": {"primary_regime": "trend"},
        }

    window = _window(1, "-1", "bear")
    window["strategy"]["trade_audit"] = [
        trade("2026-01-01T00:00:00+00:00", "2026-01-01T00:30:00+00:00", "-2"),
        trade("2026-01-01T01:00:00+00:00", "2026-01-01T01:30:00+00:00", "-2"),
    ]
    window["strategy"]["trade_count"] = 2
    candles = [
        # First loser traded up to 101 before failing; second never rose.
        {"open_time": "2026-01-01T00:05:00+00:00", "high": "101"},
        {"open_time": "2026-01-01T01:05:00+00:00", "high": "99.9"},
    ]

    result = module.trade_diagnostics(
        [window], candles=candles, interval_minutes=5
    )

    assert result["trade_count"] == 2
    assert result["exit_reasons"] == {"stop_loss_exit": 2}
    assert result["holding_minutes"]["median"] == 30
    assert result["profit_before_loss"]["gross_in_profit_before_loss"] == 1
    assert result["profit_before_loss"]["net_in_profit_before_loss"] == 1
    assert result["window_regimes"]["bear"]["windows"] == 1


def test_spec_versions_keep_v2_reproducible_and_v3_risk():
    v2 = {
        item["label"]: item
        for item in module.build_candidates("breakout-trend-candidates-v2")
    }
    v3 = {
        item["label"]: item
        for item in module.build_candidates("breakout-trend-candidates-v3")
    }

    # Ids persisted on the VPS for the v2 run must stay reproducible.
    assert str(v2["A"]["id"]) == "d4eef08e-6264-58a1-9bc3-ced579ff6fe6"
    assert str(v2["B"]["id"]) == "5b60a468-2fdd-526b-9bdf-fe6f3eea1717"
    assert v2["A"]["genome"]["stop_loss_pct"] == 0.018
    assert v2["A"]["genome"]["take_profit_rr"] == 2.0
    assert "risk_overrides" not in v2["A"]["evidence"]["provenance"]

    assert v3["A"]["genome"]["stop_loss_pct"] == 0.025
    assert v3["A"]["genome"]["take_profit_rr"] == 1.5
    assert v3["A"]["evidence"]["provenance"]["risk_overrides"] == {
        "stop_loss_pct": 0.025,
        "take_profit_rr": 1.5,
    }
    assert v3["A"]["id"] != v2["A"]["id"]
    # Only risk changes; entry rules and cadence are identical.
    for key in ("rule_spec", "research_evaluation_interval_minutes",
                "research_history_candles", "trading_style"):
        assert v3["A"]["genome"][key] == v2["A"]["genome"][key]


def test_a_test_robot_run_keeps_its_validation_off_the_candidate(tmp_path, monkeypatch):
    # Research Hub steps and validation blocks (docs/architecture.md,
    # "Candidate validation is frozen once promoted"): the run's status and
    # summary go to the run directory and the later steps read them there.
    import asyncio
    from uuid import uuid4

    class Repository:
        def __init__(self):
            self.writes = []

        async def update_strategy_candidate_validation(self, **kwargs):
            self.writes.append(kwargs)

    candidate_id = uuid4()
    stored = {"id": candidate_id, "status": "challenger",
              "validation_summary": {"final_status": "validated"}}
    repository = Repository()
    path = tmp_path / "run" / "validation_summary.json"
    monkeypatch.setenv(module.RUN_SUMMARY_ENV, str(path))
    with pytest.raises(SystemExit):
        module._with_run_summary(stored)
    asyncio.run(module._record_validation(
        repository, candidate_id=candidate_id, status="rejected",
        validation_summary={"final_status": "rejected"},
    ))
    assert repository.writes == []
    view = module._with_run_summary(stored)
    assert view["status"] == "rejected"
    assert view["validation_summary"] == {"final_status": "rejected"}
    assert stored["status"] == "challenger"

    monkeypatch.delenv(module.RUN_SUMMARY_ENV)
    assert module._with_run_summary(stored) is stored
    asyncio.run(module._record_validation(
        repository, candidate_id=candidate_id, status="validated",
        validation_summary={"final_status": "validated"},
    ))
    assert [w["status"] for w in repository.writes] == ["validated"]


def test_a_full_validation_stores_its_context_on_the_candidate(monkeypatch):
    # app.services.full_candidate_validation: the one Test-Robot run that
    # writes the candidate row carries "holdout already seen" with it.
    import asyncio
    import json
    from uuid import uuid4

    class Repository:
        writes = []

        async def update_strategy_candidate_validation(self, **kwargs):
            self.writes.append(kwargs)

    monkeypatch.delenv(module.RUN_SUMMARY_ENV, raising=False)
    monkeypatch.setenv(module.VALIDATION_CONTEXT_ENV, json.dumps({"holdout_independent": False}))
    repository = Repository()
    asyncio.run(module._record_validation(
        repository, candidate_id=uuid4(), status="validated",
        validation_summary={"final_status": "validated"},
    ))
    [write] = repository.writes
    assert write["validation_summary"] == {
        "final_status": "validated", "validation_context": {"holdout_independent": False},
    }
