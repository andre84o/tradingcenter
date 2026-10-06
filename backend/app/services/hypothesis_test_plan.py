from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime, time, timezone
from typing import Any

from app.config import Settings
from app.services.experiment_validation_protocol import (
    build_historical_validation_protocol,
)
from app.services.hypothesis_combination_policy import (
    COMBINATION_POLICY_VERSION,
)
from app.services.hypothesis_complexity_budget import (
    COMPLEXITY_BUDGET_VERSION,
)
from app.services.hypothesis_ranking import (
    RANKING_POLICY_VERSION,
    RANKING_VERSION,
)
from app.services.knowledge_bank import canonical_fingerprint
from app.services.walk_forward_runner import (
    build_walk_forward_execution_protocol,
)


TEST_PLAN_VERSION = "hypothesis-test-plan-v1"
TEST_PLAN_POLICY_VERSION = "paired-purged-walk-forward-v1"


class HypothesisTestPlanError(RuntimeError):
    pass


def _authority_clear(payload: dict[str, Any]) -> bool:
    authority = payload.get("authority")
    if not isinstance(authority, dict):
        return True
    return not any(bool(value) for value in authority.values())


def _utc_day_start(value: str) -> str:
    parsed = date.fromisoformat(str(value).strip())
    return datetime.combine(
        parsed,
        time.min,
        tzinfo=timezone.utc,
    ).isoformat(timespec="seconds")


def _selected_row(
    ranking: dict[str, Any],
) -> dict[str, Any]:
    selected_key = str(
        ranking.get("selected_candidate_key") or ""
    ).strip()
    if not selected_key:
        raise HypothesisTestPlanError(
            "D3 ranking has no selected candidate"
        )

    rows = ranking.get("rows")
    rows = rows if isinstance(rows, list) else []
    selected = [
        dict(row)
        for row in rows
        if isinstance(row, dict)
        and str(row.get("candidate_key") or "").strip()
        == selected_key
    ]
    if len(selected) != 1:
        raise HypothesisTestPlanError(
            "D3 selected candidate must resolve to exactly one ranking row"
        )

    row = selected[0]
    if row.get("eligible") is not True or int(row.get("rank") or 0) != 1:
        raise HypothesisTestPlanError(
            "D4 requires the eligible rank-1 D3 hypothesis"
        )
    if not str(row.get("ranking_fingerprint") or "").strip():
        raise HypothesisTestPlanError(
            "Selected D3 ranking row is missing its fingerprint"
        )
    return row


def _scope(seed: dict[str, Any]) -> dict[str, Any]:
    raw = seed.get("combined_scope")
    raw = dict(raw) if isinstance(raw, dict) else {}

    def values(key: str) -> list[str]:
        value = raw.get(key)
        if not isinstance(value, list):
            return []
        return sorted(
            {
                str(item).strip()
                for item in value
                if str(item or "").strip()
            }
        )

    return {
        "symbols": values("symbols"),
        "timeframes": values("timeframes"),
        "regimes": values("regimes"),
        "lineage": (
            str(raw.get("lineage")).strip()
            if raw.get("lineage") is not None
            else None
        ),
        "strategy_version": (
            str(raw.get("strategy_version")).strip()
            if raw.get("strategy_version") is not None
            else None
        ),
    }


def _validate_upstream(
    *,
    ranking: dict[str, Any],
    row: dict[str, Any],
) -> None:
    if str(ranking.get("ranking_version") or "") != RANKING_VERSION:
        raise HypothesisTestPlanError(
            "D4 requires the current D3 ranking version"
        )
    if (
        str(ranking.get("ranking_policy_version") or "")
        != RANKING_POLICY_VERSION
    ):
        raise HypothesisTestPlanError(
            "D4 requires the current D3 ranking policy"
        )
    if str(ranking.get("next_stage") or "") != "test_plan_generation":
        raise HypothesisTestPlanError(
            "D3 next_stage must be test_plan_generation"
        )
    if not _authority_clear(ranking):
        raise HypothesisTestPlanError(
            "D3 ranking unexpectedly grants downstream authority"
        )
    if not str(ranking.get("result_fingerprint") or "").strip():
        raise HypothesisTestPlanError(
            "D3 ranking is missing result_fingerprint"
        )

    seed = row.get("hypothesis_seed")
    seed = dict(seed) if isinstance(seed, dict) else {}
    identity = str(
        seed.get("hypothesis_identity_fingerprint") or ""
    ).strip()
    if not identity:
        raise HypothesisTestPlanError(
            "Selected hypothesis is missing identity fingerprint"
        )
    if identity != str(
        ranking.get("selected_hypothesis_identity_fingerprint") or ""
    ).strip():
        raise HypothesisTestPlanError(
            "D3 selected hypothesis identity does not match rank-1 row"
        )

    upstream = row.get("upstream")
    upstream = dict(upstream) if isinstance(upstream, dict) else {}
    if (
        str(upstream.get("combination_policy_version") or "")
        != COMBINATION_POLICY_VERSION
    ):
        raise HypothesisTestPlanError(
            "D4 requires current D1 combination provenance"
        )
    if (
        str(upstream.get("complexity_budget_version") or "")
        != COMPLEXITY_BUDGET_VERSION
    ):
        raise HypothesisTestPlanError(
            "D4 requires current D2 complexity provenance"
        )
    if not str(
        upstream.get("combination_fingerprint") or ""
    ).strip():
        raise HypothesisTestPlanError(
            "D4 is missing D1 combination fingerprint provenance"
        )
    if not str(
        upstream.get("complexity_fingerprint") or ""
    ).strip():
        raise HypothesisTestPlanError(
            "D4 is missing D2 complexity fingerprint provenance"
        )


def _criteria(settings: Settings) -> dict[str, Any]:
    minimum_windows = int(
        settings.research_challenger_min_windows
    )
    minimum_trades = int(
        settings.research_challenger_min_trades
    )
    max_drawdown = str(
        settings.research_challenger_max_drawdown_pct
    )

    return {
        "policy_basis": (
            "research_validation.challenger_eligibility"
        ),
        "success": {
            "requires_evaluable_result": True,
            "minimum_windows": {
                "operator": ">=",
                "value": minimum_windows,
            },
            "minimum_trades": {
                "operator": ">=",
                "value": minimum_trades,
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
                "value": max_drawdown,
            },
            "all_explicit_symbols_must_be_evaluable": True,
            "paired_parent_metrics_required": True,
            "parent_improvement_threshold_selected": False,
        },
        "failure": {
            "requires_minimum_sample": True,
            "minimum_windows": minimum_windows,
            "minimum_trades": minimum_trades,
            "rule": (
                "adequate_sample_and_one_or_more_success_gates_failed"
            ),
            "classification": "FAILED_SUCCESS_CRITERIA",
        },
        "inconclusive": {
            "rules": [
                "minimum_windows_not_met",
                "minimum_trades_not_met",
                "explicit_symbol_not_evaluable",
                "point_in_time_integrity_failed",
                "walk_forward_integrity_failed",
                "required_historical_data_unavailable",
            ],
            "classification": "INCONCLUSIVE",
        },
    }


def build_hypothesis_test_plan(
    *,
    ranking: dict[str, Any],
    settings: Settings,
) -> dict[str, Any]:
    snapshot = deepcopy(
        ranking if isinstance(ranking, dict) else {}
    )
    row = _selected_row(snapshot)
    _validate_upstream(
        ranking=snapshot,
        row=row,
    )

    seed = deepcopy(row["hypothesis_seed"])
    scope = _scope(seed)
    if not scope["symbols"]:
        raise HypothesisTestPlanError(
            "D4 requires explicit symbol scope"
        )
    if not scope["timeframes"]:
        raise HypothesisTestPlanError(
            "D4 requires explicit timeframe scope"
        )

    rule_subject_key = str(
        seed.get("rule_subject_key") or ""
    ).strip()
    if not rule_subject_key:
        raise HypothesisTestPlanError(
            "D4 requires a single rule subject"
        )
    directions = sorted(
        {
            str(value).strip().lower()
            for value in (
                seed.get("effect_directions") or []
            )
            if str(value or "").strip()
        }
    )
    if len(directions) != 1 or directions[0] not in {
        "positive",
        "negative",
    }:
        raise HypothesisTestPlanError(
            "D4 requires exactly one actionable effect direction"
        )

    evaluation_start = _utc_day_start(
        settings.research_validation_start_date
    )
    evaluation_end = _utc_day_start(
        settings.research_validation_end_date
    )
    validation_protocols = [
        build_historical_validation_protocol(
            settings=settings,
            symbol=symbol,
            evaluation_start=evaluation_start,
            evaluation_end=evaluation_end,
        )
        for symbol in scope["symbols"]
    ]
    execution_protocol = (
        build_walk_forward_execution_protocol(settings)
    )

    mutation_contract = {
        "simultaneous_rule_changes": 1,
        "rule_subject_key": rule_subject_key,
        "effect_direction": directions[0],
        "rule_knowledge_item_ids": sorted(
            {
                str(value).strip()
                for value in (
                    seed.get("rule_knowledge_item_ids") or []
                )
                if str(value or "").strip()
            }
        ),
        "parameterization_status": "unbound",
        "parameter_binding_required_before_execution": True,
        "parameter_selection_allowed_in_d4": False,
        "exit_logic_must_remain_unchanged": True,
        "risk_guard_mutation_allowed": False,
    }

    baseline_contract = {
        "binding_stage": "parent_strategy_selection",
        "parent_strategy_required": True,
        "immutable_parent_strategy_version_required": True,
        "immutable_parent_genome_fingerprint_required": True,
        "same_parent_for_baseline_and_variant": True,
        "same_validation_protocol_required": True,
        "same_execution_protocol_required": True,
        "exit_logic_unchanged": True,
        "only_allowed_difference": rule_subject_key,
    }

    criteria = _criteria(settings)
    historical_test = {
        "design": "paired_purged_walk_forward_v1",
        "mode": "research",
        "scope": scope,
        "validation_protocols": validation_protocols,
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
    }

    provenance = {
        "source_ranking_version": snapshot.get(
            "ranking_version"
        ),
        "source_ranking_policy_version": snapshot.get(
            "ranking_policy_version"
        ),
        "source_ranking_result_fingerprint": snapshot.get(
            "result_fingerprint"
        ),
        "selected_candidate_key": row.get("candidate_key"),
        "selected_ranking_fingerprint": row.get(
            "ranking_fingerprint"
        ),
        "hypothesis_identity_fingerprint": seed.get(
            "hypothesis_identity_fingerprint"
        ),
        "d1_combination_policy_version": row["upstream"].get(
            "combination_policy_version"
        ),
        "d1_combination_fingerprint": row["upstream"].get(
            "combination_fingerprint"
        ),
        "d2_complexity_budget_version": row["upstream"].get(
            "complexity_budget_version"
        ),
        "d2_complexity_fingerprint": row["upstream"].get(
            "complexity_fingerprint"
        ),
        "knowledge_item_ids": sorted(
            {
                *(
                    str(value).strip()
                    for value in (
                        seed.get("rule_knowledge_item_ids") or []
                    )
                    if str(value or "").strip()
                ),
                *(
                    str(value).strip()
                    for value in (
                        seed.get("context_knowledge_item_ids") or []
                    )
                    if str(value or "").strip()
                ),
            }
        ),
    }

    cost_assumptions = {
        "estimated_test_cost_level": (
            row.get("test_cost", {}).get("level")
            if isinstance(row.get("test_cost"), dict)
            else None
        ),
        "estimated_test_cost_basis": (
            row.get("test_cost", {}).get("basis")
            if isinstance(row.get("test_cost"), dict)
            else None
        ),
        "market_data_provider": execution_protocol[
            "market_data_provider"
        ],
        "initial_capital_usd": execution_protocol[
            "initial_capital_usd"
        ],
        "fee_bps": execution_protocol["fee_bps"],
        "slippage_bps": execution_protocol["slippage_bps"],
        "ai_provider_calls": 0,
    }

    plan_core = {
        "test_plan_version": TEST_PLAN_VERSION,
        "test_plan_policy_version": TEST_PLAN_POLICY_VERSION,
        "hypothesis": {
            "rule_subject_key": rule_subject_key,
            "effect_direction": directions[0],
            "identity_fingerprint": seed[
                "hypothesis_identity_fingerprint"
            ],
            "statement": (
                f"Changing only {rule_subject_key} in the "
                f"{directions[0]} evidence direction should be evaluated "
                "against an immutable parent baseline under identical "
                "historical conditions."
            ),
        },
        "mutation_contract": mutation_contract,
        "baseline_contract": baseline_contract,
        "historical_test": historical_test,
        "criteria": criteria,
        "cost_assumptions": cost_assumptions,
        "provenance": provenance,
    }
    plan_fingerprint = canonical_fingerprint(plan_core)

    return {
        **plan_core,
        "plan_fingerprint": plan_fingerprint,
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
        "warnings": [
            (
                "D4 freezes the research test contract but does not select "
                "a concrete mutation parameter or threshold."
            ),
            (
                "Parent comparison metrics are required, but their "
                "improvement threshold belongs to the later parent/child "
                "comparison policy rather than D4."
            ),
            (
                "No test may start until E1/E2 bind an immutable parent "
                "and exact single-rule mutation to this fingerprint."
            ),
        ],
    }
