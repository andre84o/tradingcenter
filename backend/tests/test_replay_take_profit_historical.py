from __future__ import annotations

from copy import deepcopy
from decimal import Decimal
from uuid import uuid4

import pytest

from app.config import Settings
from app.services.replay_take_profit_historical import (
    ADAPTER_VERSION,
    FORMULA_VERSION,
    ReplayTakeProfitAdapterError,
    build_replay_take_profit_historical_plans,
    derive_take_profit_rr,
)


def _replay_result() -> dict:
    return {
        "analyzer_version": "fixed-entry-counterfactual-replay-v1",
        "analysis_policy_version": (
            "frozen-friction-conservative-intrabar-v1"
        ),
        "lineage": "momentum-day",
        "symbol": None,
        "source_analysis_run_id": (
            "370e5054-0449-4254-b6de-9de6ab82fbf9"
        ),
        "market_data_provider": "kraken",
        "ranking_scope": (
            "loss_only_hypothesis_recovery_not_strategy_selection"
        ),
        "frozen_friction": {
            "fee_bps": "40.00000000",
            "slippage_bps": "5.00000000",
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
                "recovery_rank": 7,
            }
        ],
    }


def _settings() -> Settings:
    return Settings(
        research_validation_start_date="2019-01-01",
        research_validation_end_date="2026-07-01",
        paper_fee_bps=Decimal("99"),
        paper_slippage_bps=Decimal("77"),
        market_data_provider="other-provider",
    )


def test_fill_target_to_market_rr_formula_is_exact() -> None:
    calculation = derive_take_profit_rr(
        replay_target_return_pct=Decimal("1.28045951"),
        frozen_slippage_bps=Decimal("5"),
        baseline_stop_loss_pct=Decimal("0.018"),
    )

    assert calculation[
        "derived_market_target_return_pct"
    ] == Decimal("1.33109973975500")
    assert calculation["derived_take_profit_rr"] == Decimal(
        "0.7394998554194444444444444444"
    )


def test_adapter_builds_baseline_and_derived_for_btc_and_eth() -> None:
    plans = build_replay_take_profit_historical_plans(
        replay_run_id=uuid4(),
        replay_result=_replay_result(),
        settings=_settings(),
    )

    assert len(plans) == 4
    assert {
        (plan["symbol"], plan["variant_role"])
        for plan in plans
    } == {
        ("BTC/USD", "baseline"),
        ("BTC/USD", "derived_take_profit"),
        ("ETH/USD", "baseline"),
        ("ETH/USD", "derived_take_profit"),
    }

    derived = next(
        plan
        for plan in plans
        if (
            plan["symbol"] == "BTC/USD"
            and plan["variant_role"] == "derived_take_profit"
        )
    )
    config = derived["config_snapshot"]
    calculation = config["adapter_calculation"]

    assert config["adapter_version"] == ADAPTER_VERSION
    assert calculation["formula_version"] == FORMULA_VERSION
    assert calculation["replay_target_return_pct"] == "1.28045951"
    assert calculation["frozen_slippage_bps"] == "5"
    assert calculation["baseline_take_profit_rr"] == "2"
    assert calculation["derived_take_profit_rr"] == (
        "0.7394998554194444444444444444"
    )
    assert derived["variant_value"] == (
        "0.7394998554194444444444444444"
    )


def test_adapter_uses_frozen_replay_friction_not_current_settings() -> None:
    plan = build_replay_take_profit_historical_plans(
        replay_run_id=uuid4(),
        replay_result=_replay_result(),
        settings=_settings(),
        symbols=("BTC/USD",),
    )[0]

    execution = plan["config_snapshot"]["execution_protocol"]
    assert execution["market_data_provider"] == "kraken"
    assert execution["fee_bps"] == "40"
    assert execution["slippage_bps"] == "5"


def test_derived_genome_changes_only_take_profit_rr() -> None:
    plans = build_replay_take_profit_historical_plans(
        replay_run_id=uuid4(),
        replay_result=_replay_result(),
        settings=_settings(),
        symbols=("BTC/USD",),
    )
    baseline = next(
        plan for plan in plans if plan["variant_role"] == "baseline"
    )
    derived = next(
        plan
        for plan in plans
        if plan["variant_role"] == "derived_take_profit"
    )

    baseline_genome = baseline["config_snapshot"]["genome"]
    derived_genome = derived["config_snapshot"]["genome"]
    assert baseline_genome["take_profit_rr"] == 2.0
    assert derived_genome["take_profit_rr"] == (
        "0.7394998554194444444444444444"
    )

    stripped = deepcopy(derived_genome)
    stripped["take_profit_rr"] = baseline_genome["take_profit_rr"]
    assert stripped == baseline_genome


def test_ambiguous_take_profit_replay_variant_is_rejected() -> None:
    replay = _replay_result()
    replay["variant_recovery_ranking"][0][
        "intrabar_ambiguous_count"
    ] = 1

    with pytest.raises(
        ReplayTakeProfitAdapterError,
        match="intrabar ambiguous",
    ):
        build_replay_take_profit_historical_plans(
            replay_run_id=uuid4(),
            replay_result=replay,
            settings=_settings(),
            symbols=("BTC/USD",),
        )
