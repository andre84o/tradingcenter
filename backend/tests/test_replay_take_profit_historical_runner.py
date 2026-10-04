from __future__ import annotations

import ast
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.config import Settings
from app.services.replay_take_profit_historical import (
    build_replay_take_profit_historical_plans,
)
from app.services.replay_take_profit_historical_runner import (
    ReplayTakeProfitExperimentIdentityMismatch,
    _comparison_rows,
    _execution_history_bounds,
    _initial_results_from_persisted_windows,
    verify_replay_take_profit_experiment_identity,
)


def _replay_result() -> dict:
    return {
        "analyzer_version": "fixed-entry-counterfactual-replay-v1",
        "lineage": "momentum-day",
        "source_analysis_run_id": (
            "370e5054-0449-4254-b6de-9de6ab82fbf9"
        ),
        "market_data_provider": "kraken",
        "ranking_scope": (
            "loss_only_hypothesis_recovery_not_strategy_selection"
        ),
        "frozen_friction": {
            "fee_bps": "40",
            "slippage_bps": "5",
            "break_even_mfe_pct": "0.85363967",
        },
        "variant_recovery_ranking": [
            {
                "variant_id": "take_profit:t1.50",
                "family": "take_profit_sensitivity",
                "parameters": {
                    "target_multiplier": "1.50",
                    "target_return_pct": "1.28045951",
                },
                "trades_worsened": 0,
                "became_profitable": 6,
                "intrabar_ambiguous_count": 0,
            }
        ],
    }


def _plan() -> dict:
    settings = Settings(
        research_validation_start_date="2019-01-01",
        research_validation_end_date="2026-07-01",
    )
    return build_replay_take_profit_historical_plans(
        replay_run_id="bf12518d-41a8-4ec8-8180-ad1a43755a6a",
        replay_result=_replay_result(),
        settings=settings,
        symbols=("BTC/USD",),
    )[1]


def test_identity_accepts_candidate_free_frozen_plan() -> None:
    plan = _plan()
    experiment = {
        "candidate_id": None,
        "config_snapshot": dict(plan["config_snapshot"]),
    }
    verify_replay_take_profit_experiment_identity(
        experiment=experiment,
        plan=plan,
    )


def test_identity_rejects_candidate_linkage() -> None:
    plan = _plan()
    experiment = {
        "candidate_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        "config_snapshot": dict(plan["config_snapshot"]),
    }
    with pytest.raises(
        ReplayTakeProfitExperimentIdentityMismatch,
        match="candidate_id",
    ):
        verify_replay_take_profit_experiment_identity(
            experiment=experiment,
            plan=plan,
        )


def test_runner_has_no_candidate_or_paper_mutation_imports() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    path = (
        backend_root
        / "app/services/replay_take_profit_historical_runner.py"
    )
    tree = ast.parse(path.read_text(encoding="utf-8"))

    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)

    forbidden = (
        "app.services.strategy_candidate_repository",
        "app.services.post_trade_candidate",
        "app.services.historical_validation",
        "app.services.evidence_policy",
        "app.services.challenger",
        "app.services.paper",
        "app.workers.colony",
    )
    assert not any(
        module.startswith(forbidden)
        for module in imported
    )


def test_script_does_not_auto_start_downstream_stages() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    source = (
        backend_root
        / "scripts/run_replay_take_profit_historical.py"
    ).read_text(encoding="utf-8")

    forbidden_calls = (
        "create_post_trade_candidate_from_analysis",
        "run_historical_validation_adapter",
        "evaluate_learning_evidence",
        "create_strategy_version",
        "promote",
    )
    assert not any(value in source for value in forbidden_calls)




def test_resume_results_are_rebuilt_from_persisted_windows() -> None:
    rows = [
        {
            "window_index": 2,
            "result": {"window": {"index": 2}, "strategy": {}},
        },
        {
            "window_index": 1,
            "result": {"window": {"index": 1}, "strategy": {}},
        },
        {
            "window_index": 3,
            "result": None,
        },
    ]

    results = _initial_results_from_persisted_windows(rows)

    assert [row["window"]["index"] for row in results] == [1, 2]


def test_replay_tp_script_exposes_parallel_workers() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    source = (
        backend_root
        / "scripts/run_replay_take_profit_historical.py"
    ).read_text(encoding="utf-8")

    assert '"--workers"' in source
    assert "workers=args.workers" in source

def test_comparison_reports_derived_minus_baseline() -> None:
    rows = _comparison_rows(
        [
            {
                "symbol": "BTC/USD",
                "variant_role": "baseline",
                "variant_value": "2",
                "experiment_id": "baseline-id",
                "strategy_summary": {
                    "compound_return_pct": "-10",
                    "mean_return_pct": "-1",
                    "worst_max_drawdown_pct": "20",
                    "trade_count": 10,
                    "wins": 2,
                    "losses": 8,
                    "win_rate_pct": "20",
                    "profit_factor": "0.4",
                },
            },
            {
                "symbol": "BTC/USD",
                "variant_role": "derived_take_profit",
                "variant_value": "0.739",
                "experiment_id": "derived-id",
                "strategy_summary": {
                    "compound_return_pct": "-4",
                    "mean_return_pct": "-0.4",
                    "worst_max_drawdown_pct": "12",
                    "trade_count": 14,
                    "wins": 6,
                    "losses": 8,
                    "win_rate_pct": "42.857",
                    "profit_factor": "0.8",
                },
            },
        ]
    )

    assert len(rows) == 1
    delta = rows[0]["derived_minus_baseline"]
    assert delta["compound_return_pct"] == "6"
    assert delta["trade_count"] == 4
    assert delta["wins"] == 4
    assert delta["losses"] == 0
    assert delta["worst_max_drawdown_pct"] == "-8"



def test_coverage_requirement_matches_actual_first_and_last_test_windows() -> None:
    validation = {
        "evaluation_start": "2019-01-01T00:00:00+00:00",
        "evaluation_end": "2026-07-01T00:00:00+00:00",
        "train_days": 365,
        "test_days": 90,
        "purge_minutes": 1440,
        "embargo_days": 7,
        "benchmark_interval_minutes": 240,
        "benchmark_sma_lookback": 20,
    }
    execution = {
        "history_candles": 120,
    }

    required_start, required_end = _execution_history_bounds(
        validation=validation,
        execution=execution,
        interval_minutes=1,
    )

    assert required_start.isoformat() == (
        "2020-01-01T21:58:00+00:00"
    )
    assert required_end == datetime.fromisoformat(
        "2026-06-03T00:00:00+00:00"
    )
    assert required_start > datetime.fromisoformat(
        validation["evaluation_start"]
    )


def test_benchmark_coverage_includes_sma_warmup() -> None:
    validation = {
        "evaluation_start": "2019-01-01T00:00:00+00:00",
        "evaluation_end": "2026-07-01T00:00:00+00:00",
        "train_days": 365,
        "test_days": 90,
        "purge_minutes": 1440,
        "embargo_days": 7,
        "benchmark_interval_minutes": 240,
        "benchmark_sma_lookback": 200,
    }
    execution = {
        "history_candles": 120,
    }

    required_start, _ = _execution_history_bounds(
        validation=validation,
        execution=execution,
        interval_minutes=240,
    )

    first_test_start = datetime.fromisoformat(
        "2020-01-02T00:00:00+00:00"
    )
    expected = first_test_start - timedelta(
        minutes=240 * (205 + 2)
    )
    assert required_start == expected
