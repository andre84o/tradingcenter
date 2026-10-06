from __future__ import annotations

import asyncio
from copy import deepcopy
from decimal import Decimal

import pytest

from app.config import Settings
from app.domain.models import BacktestMode
from app.services.historical_parent_child_comparison import (
    compare_historical_parent_child,
)
from app.services.hypothesis_test_plan import (
    TEST_PLAN_POLICY_VERSION,
    TEST_PLAN_VERSION,
)
from app.services.immutable_child_candidate import (
    ImmutableChildCandidateError,
    build_immutable_child_candidate,
)
from app.services.knowledge_bank import canonical_fingerprint
from app.services.parent_strategy_selection import select_parent_strategy
from app.services.research_entry_gate import compile_research_entry_gate
from app.services.research_child_execution import (
    ResearchChildExecutionError,
    build_research_execution_contract,
    execute_research_pair,
)
from app.services.walk_forward_runner import (
    build_walk_forward_execution_protocol,
)


PARENT_ID = "11111111-1111-4111-8111-111111111111"


def _settings() -> Settings:
    return Settings(
        market_data_provider="kraken",
        market_data_symbols="BTC/USD",
        research_validation_start_date="2019-01-01",
        research_validation_end_date="2026-07-01",
        research_walk_forward_train_days=365,
        research_walk_forward_test_days=90,
        research_walk_forward_purge_minutes=1440,
        research_walk_forward_embargo_days=7,
        research_challenger_min_windows=4,
        research_challenger_min_trades=10,
        research_challenger_max_drawdown_pct=Decimal("20"),
        paper_fee_bps=Decimal("40"),
        paper_slippage_bps=Decimal("5"),
        research_walk_forward_workers=2,
    )


def _parent_genome() -> dict:
    return {
        "lineage": "base-lineage",
        "strategy_type": "weighted_signal_v1",
        "research_only": False,
        "trading_style": "day",
        "timeframe_weights": {
            "5": 0.25,
            "15": 0.50,
            "60": 0.25,
        },
        "weights": {
            "quant": 1.0,
            "news": 0.0,
            "macro": 0.0,
            "chief": 0.0,
        },
        "entry_threshold": 0.60,
        "exit_threshold": 0.25,
        "stop_loss_pct": 0.015,
        "take_profit_rr": 2.0,
    }


def _plan() -> dict:
    settings = _settings()
    execution_protocol = build_walk_forward_execution_protocol(
        settings
    )
    core = {
        "test_plan_version": TEST_PLAN_VERSION,
        "test_plan_policy_version": TEST_PLAN_POLICY_VERSION,
        "hypothesis": {
            "rule_subject_key": "feature:macd_histogram",
            "effect_direction": "positive",
            "identity_fingerprint": "a" * 64,
            "statement": "test one additional entry gate",
        },
        "mutation_contract": {
            "simultaneous_rule_changes": 1,
            "rule_subject_key": "feature:macd_histogram",
            "effect_direction": "positive",
            "rule_knowledge_item_ids": ["knowledge-1"],
            "parameterization_status": "unbound",
            "parameter_binding_required_before_execution": True,
            "parameter_selection_allowed_in_d4": False,
            "exit_logic_must_remain_unchanged": True,
            "risk_guard_mutation_allowed": False,
        },
        "baseline_contract": {
            "binding_stage": "parent_strategy_selection",
            "parent_strategy_required": True,
            "immutable_parent_strategy_version_required": True,
            "immutable_parent_genome_fingerprint_required": True,
            "same_parent_for_baseline_and_variant": True,
            "same_validation_protocol_required": True,
            "same_execution_protocol_required": True,
            "exit_logic_unchanged": True,
            "only_allowed_difference": "feature:macd_histogram",
        },
        "historical_test": {
            "design": "paired_purged_walk_forward_v1",
            "mode": "research",
            "scope": {
                "symbols": ["BTC/USD"],
                "timeframes": ["15m"],
                "regimes": [],
                "lineage": "base-lineage",
                "strategy_version": "base-v1",
            },
            "validation_protocols": [
                {
                    "symbol": "BTC/USD",
                    "evaluation_start": "2019-01-01T00:00:00+00:00",
                    "evaluation_end": "2026-07-01T00:00:00+00:00",
                    "train_days": 365,
                    "test_days": 90,
                    "purge_minutes": 1440,
                    "embargo_days": 7,
                    "benchmark_interval_minutes": 240,
                    "benchmark_sma_lookback": 20,
                    "structure_cache_mode": "require",
                }
            ],
            "execution_protocol": execution_protocol,
            "benchmarks": [
                "bound_parent_strategy",
                "buy_and_hold",
                "sma_trend",
            ],
            "point_in_time_only": True,
            "future_feature_reconstruction_allowed": False,
            "purged_walk_forward_required": True,
            "embargo_required": True,
            "cost_aware": True,
            "provider_calls_required": 0,
        },
        "criteria": {
            "policy_basis": "research_validation.challenger_eligibility",
            "success": {
                "requires_evaluable_result": True,
                "minimum_windows": {
                    "operator": ">=",
                    "value": 4,
                },
                "minimum_trades": {
                    "operator": ">=",
                    "value": 10,
                },
                "mean_strategy_return_pct": {
                    "operator": ">",
                    "value": "0",
                },
                "mean_strategy_minus_buy_hold_pct": {
                    "operator": ">",
                    "value": "0",
                },
                "mean_strategy_minus_sma_pct": {
                    "operator": ">",
                    "value": "0",
                },
                "worst_max_drawdown_pct": {
                    "operator": "<=",
                    "value": "20",
                },
                "all_explicit_symbols_must_be_evaluable": True,
                "paired_parent_metrics_required": True,
                "parent_improvement_threshold_selected": False,
            },
            "failure": {
                "requires_minimum_sample": True,
            },
            "inconclusive": {
                "rules": [
                    "minimum_windows_not_met",
                    "minimum_trades_not_met",
                ]
            },
        },
        "cost_assumptions": {
            "estimated_test_cost_level": "low",
            "estimated_test_cost_basis": "pytest",
            "market_data_provider": execution_protocol[
                "market_data_provider"
            ],
            "initial_capital_usd": execution_protocol[
                "initial_capital_usd"
            ],
            "fee_bps": execution_protocol["fee_bps"],
            "slippage_bps": execution_protocol[
                "slippage_bps"
            ],
            "ai_provider_calls": 0,
        },
        "provenance": {
            "source_ranking_result_fingerprint": "b" * 64,
            "knowledge_item_ids": ["knowledge-1"],
        },
    }
    return {
        **core,
        "plan_fingerprint": canonical_fingerprint(core),
        "status": "READY_FOR_PARENT_SELECTION",
        "execution_ready": False,
        "execution_preconditions": [
            "bind_immutable_parent_strategy",
            "bind_exact_single_rule_mutation",
            "preserve_plan_fingerprint",
            "verify_historical_data_coverage",
        ],
        "next_stage": "parent_strategy_selection",
        "authority": {
            "candidate_creation": False,
            "automatic_test_start": False,
            "historical_test_start": False,
            "paper_mutation": False,
            "risk_guard_mutation": False,
            "promotion": False,
            "live_execution": False,
        },
    }


def _parent_binding(plan: dict) -> dict:
    genome = _parent_genome()
    return select_parent_strategy(
        test_plan=plan,
        strategy_versions=[
            {
                "id": PARENT_ID,
                "lineage": "base-lineage",
                "version": "base-v1",
                "strategy_type": "weighted_signal_v1",
                "parent_version_id": None,
                "source_candidate_id": None,
                "source_learning_analysis_run_id": None,
                "config_snapshot": genome,
                "provenance": {
                    "source_kind": "pytest",
                    "immutable": True,
                },
                "created_at": "2026-10-06T06:00:00+00:00",
            }
        ],
    )


def _knowledge_item(
    *,
    value: str = "0",
    operator: str = ">",
) -> dict:
    return {
        "id": "knowledge-1",
        "knowledge_type": "FEATURE_LOSS_ASSOCIATION",
        "subject_key": "feature:macd_histogram",
        "subject": {
            "kind": "feature",
            "feature_key": "macd_histogram",
            "dimension": "entry",
        },
        "claim": {
            "predicate": "feature_loss_association",
            "direction": "higher_value_associated_with_win",
            "operator": operator,
            "value": value,
        },
        "scope": {
            "symbols": ["BTC/USD"],
            "timeframes": ["15m"],
            "regimes": [],
            "lineage": "base-lineage",
            "strategy_version": "base-v1",
        },
        "symbol_scope": ["BTC/USD"],
        "timeframe_scope": ["15m"],
        "regime_scope": [],
        "lineage": "base-lineage",
        "strategy_version": "base-v1",
        "evidence_state": "ASSOCIATION_ONLY",
        "evidence_type": "association",
        "effect_direction": "positive",
        "evidence_quality": "medium",
        "sample_size": 20,
        "metrics": {},
        "source_kind": "pytest",
        "source_id": "source-knowledge-1",
        "source_fingerprint": "c" * 64,
        "claim_fingerprint": "d" * 64,
        "projector_name": "pytest-projector",
        "projector_version": "v1",
        "provenance": {},
    }


def _child() -> tuple[dict, dict, dict]:
    plan = _plan()
    binding = _parent_binding(plan)
    child = build_immutable_child_candidate(
        test_plan=plan,
        parent_binding=binding,
        knowledge_items=[_knowledge_item()],
    )
    return plan, binding, child


def _window(
    index: int,
    *,
    return_pct: str,
) -> dict:
    return {
        "window": {
            "index": index,
            "train_start": f"202{index}-01-01T00:00:00+00:00",
            "train_end": f"202{index}-12-31T00:00:00+00:00",
            "test_start": f"202{index + 1}-01-01T00:00:00+00:00",
            "test_end": f"202{index + 1}-03-31T00:00:00+00:00",
            "purge_minutes": 1440,
            "embargo_minutes": 10080,
        },
        "strategy": {
            "return_pct": return_pct,
        },
    }


def _summary(
    *,
    return_pct: str,
    trade_count: int = 12,
    windows: int = 4,
    benchmark_delta: str = "1",
) -> dict:
    return {
        "window_count": windows,
        "strategy": {
            "windows": windows,
            "mean_return_pct": return_pct,
            "worst_max_drawdown_pct": "5",
            "trade_count": trade_count,
        },
        "paired_deltas": {
            "strategy_minus_buy_and_hold_mean_pct": benchmark_delta,
            "strategy_minus_sma_trend_mean_pct": benchmark_delta,
        },
        "windows": [
            _window(index, return_pct=return_pct)
            for index in range(1, windows + 1)
        ],
    }


def _refingerprint_report(report: dict) -> dict:
    result = deepcopy(report)
    core = {
        key: deepcopy(result.get(key))
        for key in (
            "research_child_execution_version",
            "execution_contract_fingerprint",
            "plan_fingerprint",
            "parent_binding_fingerprint",
            "child_candidate_fingerprint",
            "per_symbol",
        )
    }
    result["execution_report_fingerprint"] = (
        canonical_fingerprint(core)
    )
    return result


def test_e2_binds_one_evidence_backed_gate_and_preserves_parent() -> None:
    plan, binding, child = _child()

    assert child["status"] == "IMMUTABLE_CHILD_READY"
    assert child["execution_ready"] is False
    assert not any(child["authority"].values())
    assert child["plan_fingerprint"] == plan["plan_fingerprint"]
    assert child["parent_binding_fingerprint"] == (
        binding["parent_binding_fingerprint"]
    )

    genome = child["child"]["immutable_child_genome"]
    assert genome == _parent_genome()
    assert child["child"]["strategy_type"] == "weighted_signal_v1"
    assert child["child"]["child_genome_fingerprint"] == (
        binding["parent"]["parent_genome_fingerprint"]
    )

    gate = child["mutation"]["research_entry_gate_spec"]
    assert gate["logic"] == "all"
    assert gate["rules"] == [
        {
            "timeframe_minutes": 15,
            "feature": "macd_histogram",
            "operator": "gt",
            "value": "0",
        }
    ]


def test_research_child_is_not_a_colony_agent() -> None:
    _, binding, child = _child()

    forbidden_economic_fields = {
        "id",
        "agent_id",
        "parent_id",
        "birth_capital_usd",
        "gross_equity_usd",
        "net_equity_usd",
        "peak_net_equity_usd",
        "cash_balance_usd",
        "lifecycle_state",
        "lifecycle_policy_version",
        "execution_role",
    }
    assert not forbidden_economic_fields.intersection(child)
    assert child["child"]["research_only"] is True
    assert child["execution_ready"] is False
    assert not any(child["authority"].values())
    assert child["provenance"][
        "source_parent_strategy_version_id"
    ] == binding["parent"]["strategy_version_id"]


def test_e2_fails_closed_when_rule_parameter_is_missing() -> None:
    plan = _plan()
    binding = _parent_binding(plan)
    item = _knowledge_item()
    item["claim"].pop("value")

    with pytest.raises(
        ImmutableChildCandidateError,
        match="missing rule value",
    ):
        build_immutable_child_candidate(
            test_plan=plan,
            parent_binding=binding,
            knowledge_items=[item],
        )


def test_research_entry_gate_compiles_without_mutating_parent() -> None:
    _, _, child = _child()
    spec = child["mutation"]["research_entry_gate_spec"]
    gate = compile_research_entry_gate(spec)

    assert gate(
        {
            "snapshots": {15: {"macd_histogram": 1}},
            "feature_history": {},
        }
    ) is True
    assert gate(
        {
            "snapshots": {15: {"macd_histogram": -1}},
            "feature_history": {},
        }
    ) is False
    assert child["child"]["immutable_child_genome"] == _parent_genome()


def test_e3_builds_bounded_research_only_pair_contract() -> None:
    plan, binding, child = _child()
    contract = build_research_execution_contract(
        test_plan=plan,
        parent_binding=binding,
        child_candidate=child,
        workers=2,
    )

    assert contract["status"] == "READY_FOR_RESEARCH_EXECUTION"
    assert contract["execution_ready"] is True
    assert contract["authority"]["historical_research_execution"] is True
    assert contract["authority"]["automatic_start"] is False
    assert contract["authority"]["paper_mutation"] is False
    assert contract["authority"]["risk_guard_mutation"] is False
    assert contract["authority"]["live_execution"] is False
    assert len(contract["run_pairs"]) == 1
    assert (
        contract["run_pairs"][0]["validation_protocol"][
            "structure_cache_mode"
        ]
        == "require"
    )


def test_e3_executes_parent_and_child_under_same_frozen_protocol() -> None:
    plan, binding, child = _child()
    contract = build_research_execution_contract(
        test_plan=plan,
        parent_binding=binding,
        child_candidate=child,
        workers=2,
    )
    calls: list[dict] = []

    async def fake_executor(**kwargs):
        calls.append(deepcopy(kwargs))
        is_child = isinstance(
            kwargs.get("research_entry_gate_spec"),
            dict,
        )
        return {
            "summary": _summary(
                return_pct="2" if is_child else "1"
            )
        }

    report = asyncio.run(execute_research_pair(
        contract=contract,
        settings=_settings(),
        executor=fake_executor,
    ))

    assert report["status"] == "COMPLETED"
    assert report["next_stage"] == (
        "historical_parent_child_comparison"
    )
    assert len(calls) == 2
    assert all(
        call["backtest_mode"] == BacktestMode.RESEARCH
        for call in calls
    )
    assert all(
        call["structure_cache_mode"] == "require"
        for call in calls
    )
    assert calls[0]["execution_protocol"] == calls[1][
        "execution_protocol"
    ]
    assert calls[0]["genome"] == calls[1]["genome"] == _parent_genome()
    assert calls[0]["research_entry_gate_spec"] is None
    assert isinstance(calls[1]["research_entry_gate_spec"], dict)
    assert calls[0]["evaluation_start"] == calls[1][
        "evaluation_start"
    ]
    assert calls[0]["evaluation_end"] == calls[1][
        "evaluation_end"
    ]
    assert not any(report["authority"].values())


def test_e4_requires_benchmarks_and_positive_parent_delta() -> None:
    plan, binding, child = _child()
    contract = build_research_execution_contract(
        test_plan=plan,
        parent_binding=binding,
        child_candidate=child,
    )

    async def fake_executor(**kwargs):
        is_child = isinstance(
            kwargs.get("research_entry_gate_spec"),
            dict,
        )
        return {
            "summary": _summary(
                return_pct="2" if is_child else "1"
            )
        }

    report = asyncio.run(execute_research_pair(
        contract=contract,
        settings=_settings(),
        executor=fake_executor,
    ))
    comparison = compare_historical_parent_child(
        test_plan=plan,
        child_candidate=child,
        execution_report=report,
    )

    assert comparison["classification"] == "SUCCESS"
    assert comparison["decision"] == (
        "CHILD_OUTPERFORMED_PARENT_AND_BENCHMARKS"
    )
    assert comparison["parent_improvement"]["passed"] is True
    assert comparison["child_challenger_gate"]["eligible"] is True
    assert comparison["next_stage"] == (
        "closed_learning_loop_success"
    )
    assert not any(comparison["authority"].values())

    worse = deepcopy(report)
    child_payload = worse["per_symbol"]["BTC/USD"]["child"]
    child_payload["summary"] = _summary(return_pct="0.5")
    child_payload["summary_fingerprint"] = canonical_fingerprint(
        child_payload["summary"]
    )
    worse = _refingerprint_report(worse)

    failed = compare_historical_parent_child(
        test_plan=plan,
        child_candidate=child,
        execution_report=worse,
    )
    assert failed["classification"] == "FAILED_SUCCESS_CRITERIA"
    assert failed["parent_improvement"]["passed"] is False
    assert failed["next_stage"] == (
        "closed_learning_loop_failure"
    )


def test_e4_marks_insufficient_sample_inconclusive() -> None:
    plan, binding, child = _child()
    contract = build_research_execution_contract(
        test_plan=plan,
        parent_binding=binding,
        child_candidate=child,
    )

    async def fake_executor(**kwargs):
        is_child = isinstance(
            kwargs.get("research_entry_gate_spec"),
            dict,
        )
        return {
            "summary": _summary(
                return_pct="2" if is_child else "1",
                trade_count=2,
                windows=2,
            )
        }

    report = asyncio.run(execute_research_pair(
        contract=contract,
        settings=_settings(),
        executor=fake_executor,
    ))
    comparison = compare_historical_parent_child(
        test_plan=plan,
        child_candidate=child,
        execution_report=report,
    )

    assert comparison["classification"] == "INCONCLUSIVE"
    assert comparison["decision"] == "INSUFFICIENT_EVIDENCE"
    assert comparison["next_stage"] == "research_review"


def test_e3_rejects_tampered_child_fingerprint() -> None:
    plan, binding, child = _child()
    child["child"]["immutable_child_genome"]["exit_threshold"] = 0.99

    with pytest.raises(
        (ResearchChildExecutionError, ImmutableChildCandidateError),
    ):
        build_research_execution_contract(
            test_plan=plan,
            parent_binding=binding,
            child_candidate=child,
        )
