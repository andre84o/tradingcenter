import importlib.util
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
