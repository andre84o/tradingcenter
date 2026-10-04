from __future__ import annotations

import ast
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from app.config import Settings
from app.services.backtest import _detect_intrabar_trailing_exit
from app.services.profit_protection_historical import (
    EXIT_POLICY_VERSION,
    ProfitProtectionHistoricalAdapterError,
    build_profit_protection_historical_plans,
)
from app.services.profit_protection_historical_runner import (
    _comparison_rows,
    verify_profit_protection_experiment_identity,
)


START = datetime(
    2026,
    1,
    1,
    tzinfo=timezone.utc,
)


def _source_result() -> dict:
    return {
        "research_type": "profit_protection_research_v1",
        "generated_at": "2026-10-04T08:00:00+00:00",
        "read_only": True,
        "database_writes": 0,
        "ai_provider_calls": 0,
        "paper_behavior_changed": False,
        "filters": {
            "lineages": ["momentum-day"],
        },
        "cost_assumptions": {
            "paper_fee_bps": "40",
            "paper_slippage_bps": "5",
        },
        "population": {
            "episodes_total": 24,
            "symbols": ["BTC/USD", "ETH/USD"],
            "lineages": ["momentum-day"],
        },
        "evidence_policy": {
            "promotion_evidence": False,
        },
        "counterfactual": {
            "variants": {
                (
                    "activation_1.0000pct__"
                    "trail_0.5000pct"
                ): {
                    "activation_pct": "0.01000000",
                    "trail_pct": "0.00500000",
                    "summary": {
                        "evaluation_status": (
                            "RULE_CANNOT_BE_RELIABLY_EVALUATED"
                        ),
                        "evaluation_reason": (
                            "MISSING_WINNER_OR_LOSER_COHORT"
                        ),
                        "triggered": 6,
                        "improved": 6,
                        "worsened": 0,
                    },
                }
            }
        },
    }


def _settings() -> Settings:
    return Settings(
        research_validation_start_date="2019-01-01",
        research_validation_end_date="2026-07-01",
        paper_fee_bps=Decimal("99"),
        paper_slippage_bps=Decimal("77"),
        market_data_provider="other-provider",
    )


def _candle(
    minute: int,
    *,
    open_price: str,
    high: str,
    low: str,
) -> dict:
    return {
        "open_time": (
            START + timedelta(minutes=minute)
        ).isoformat(),
        "open": open_price,
        "high": high,
        "low": low,
        "close": open_price,
    }


def test_trailing_exit_uses_prior_closed_high_only() -> None:
    candles = [
        _candle(
            0,
            open_price="100",
            high="101.5",
            low="99.5",
        )
    ]
    close_times = [
        START + timedelta(minutes=1)
    ]

    hit, high_water = _detect_intrabar_trailing_exit(
        base_candles=candles,
        base_close_times=close_times,
        after=START,
        through=close_times[0],
        entry_price=Decimal("100"),
        activation_pct=Decimal("0.01"),
        trail_pct=Decimal("0.005"),
        prior_high=None,
    )

    assert hit is None
    assert high_water == Decimal("101.5")


def test_trailing_exit_next_candle_and_gap_fill_are_conservative() -> None:
    candle = _candle(
        1,
        open_price="100.4",
        high="100.6",
        low="100.2",
    )
    close_time = START + timedelta(minutes=2)

    hit, high_water = _detect_intrabar_trailing_exit(
        base_candles=[candle],
        base_close_times=[close_time],
        after=START + timedelta(minutes=1),
        through=close_time,
        entry_price=Decimal("100"),
        activation_pct=Decimal("0.01"),
        trail_pct=Decimal("0.005"),
        prior_high=Decimal("101.5"),
    )

    assert high_water == Decimal("101.5")
    assert hit is not None
    assert hit["reason"] == "research_trailing_stop_exit"
    assert hit["market_price_usd"] == Decimal("100.4")
    assert hit["gap_through"] is True


def test_adapter_builds_baseline_and_profit_protection_for_both_symbols() -> None:
    plans = build_profit_protection_historical_plans(
        source_result=_source_result(),
        settings=_settings(),
    )

    assert len(plans) == 4
    assert {
        (plan["symbol"], plan["variant_role"])
        for plan in plans
    } == {
        ("BTC/USD", "baseline"),
        ("BTC/USD", "derived_profit_protection"),
        ("ETH/USD", "baseline"),
        ("ETH/USD", "derived_profit_protection"),
    }

    baseline = next(
        plan
        for plan in plans
        if (
            plan["symbol"] == "BTC/USD"
            and plan["variant_role"] == "baseline"
        )
    )
    derived = next(
        plan
        for plan in plans
        if (
            plan["symbol"] == "BTC/USD"
            and plan["variant_role"]
            == "derived_profit_protection"
        )
    )

    assert (
        baseline["config_snapshot"]["research_exit_policy"]
        is None
    )
    policy = derived["config_snapshot"][
        "research_exit_policy"
    ]
    assert policy["policy_version"] == EXIT_POLICY_VERSION
    assert policy["activation_pct"] == "0.01"
    assert policy["trail_pct"] == "0.005"
    assert (
        baseline["config_snapshot"]["genome"]
        == derived["config_snapshot"]["genome"]
    )
    assert (
        baseline["experiment_fingerprint"]
        != derived["experiment_fingerprint"]
    )


def test_adapter_freezes_source_friction_not_current_settings() -> None:
    plan = build_profit_protection_historical_plans(
        source_result=_source_result(),
        settings=_settings(),
        symbols=("BTC/USD",),
    )[1]

    execution = plan["config_snapshot"]["execution_protocol"]
    assert execution["market_data_provider"] == "kraken"
    assert execution["fee_bps"] == "40"
    assert execution["slippage_bps"] == "5"


def test_adapter_rejects_unfrozen_variant_drift() -> None:
    source = _source_result()
    source["counterfactual"]["variants"][
        "activation_1.0000pct__trail_0.5000pct"
    ]["trail_pct"] = "0.0075"

    with pytest.raises(
        ProfitProtectionHistoricalAdapterError,
        match="do not match 1.0/0.5",
    ):
        build_profit_protection_historical_plans(
            source_result=source,
            settings=_settings(),
            symbols=("BTC/USD",),
        )


def test_identity_accepts_candidate_free_frozen_plan() -> None:
    plan = build_profit_protection_historical_plans(
        source_result=_source_result(),
        settings=_settings(),
        symbols=("BTC/USD",),
    )[1]
    experiment = {
        "candidate_id": None,
        "config_snapshot": dict(plan["config_snapshot"]),
    }

    verify_profit_protection_experiment_identity(
        experiment=experiment,
        plan=plan,
    )


def test_comparison_reports_derived_minus_baseline() -> None:
    rows = _comparison_rows(
        [
            {
                "symbol": "BTC/USD",
                "variant_role": "baseline",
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
                "variant_role": "derived_profit_protection",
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


def test_historical_runner_has_no_trading_authority_imports() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    path = (
        backend_root
        / "app/services/profit_protection_historical_runner.py"
    )
    tree = ast.parse(path.read_text(encoding="utf-8"))

    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(
                alias.name for alias in node.names
            )
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)

    forbidden = (
        "app.services.strategy_candidate_repository",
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


def test_cli_does_not_auto_start_downstream_stages() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    source = (
        backend_root
        / "scripts/run_profit_protection_historical.py"
    ).read_text(encoding="utf-8")

    forbidden_calls = (
        "create_post_trade_candidate_from_analysis",
        "run_historical_validation_adapter",
        "evaluate_learning_evidence",
        "create_strategy_version",
        "promote",
    )
    assert not any(
        value in source
        for value in forbidden_calls
    )
