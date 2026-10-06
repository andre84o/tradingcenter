from __future__ import annotations

from copy import deepcopy
from typing import Any, Awaitable, Callable

from app.config import Settings
from app.domain.models import BacktestMode
from app.services.immutable_child_candidate import (
    validate_immutable_child_candidate,
)
from app.services.knowledge_bank import canonical_fingerprint
from app.services.research_entry_gate import (
    validate_research_entry_gate_spec,
)
from app.services.walk_forward_runner import (
    execute_walk_forward,
    parse_utc_datetime,
)


RESEARCH_CHILD_EXECUTION_VERSION = "research-child-execution-v1"
RESEARCH_CHILD_EXECUTION_POLICY_VERSION = (
    "paired-frozen-d4-protocol-v1"
)

_EXECUTION_CORE_KEYS = (
    "research_child_execution_version",
    "research_child_execution_policy_version",
    "plan_fingerprint",
    "parent_binding_fingerprint",
    "child_candidate_fingerprint",
    "execution_protocol",
    "run_pairs",
    "provenance",
)


class ResearchChildExecutionError(RuntimeError):
    pass


def _execution_core(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        key: deepcopy(payload.get(key))
        for key in _EXECUTION_CORE_KEYS
    }


def _protocols_by_symbol(
    test_plan: dict[str, Any],
) -> tuple[list[str], dict[str, dict[str, Any]], dict[str, Any]]:
    historical = (
        test_plan.get("historical_test")
        if isinstance(test_plan.get("historical_test"), dict)
        else {}
    )
    if historical.get("design") != "paired_purged_walk_forward_v1":
        raise ResearchChildExecutionError(
            "E3 requires the D4 paired purged walk-forward design"
        )
    if historical.get("mode") != "research":
        raise ResearchChildExecutionError("E3 is research-only")
    for key in (
        "point_in_time_only",
        "purged_walk_forward_required",
        "embargo_required",
        "cost_aware",
    ):
        if historical.get(key) is not True:
            raise ResearchChildExecutionError(
                f"D4 historical contract is missing required invariant: {key}"
            )
    if int(historical.get("provider_calls_required") or 0) != 0:
        raise ResearchChildExecutionError(
            "E3 deterministic historical execution cannot require AI calls"
        )

    scope = (
        historical.get("scope")
        if isinstance(historical.get("scope"), dict)
        else {}
    )
    symbols = sorted(
        {
            str(value).strip()
            for value in (scope.get("symbols") or [])
            if str(value or "").strip()
        }
    )
    if not symbols:
        raise ResearchChildExecutionError(
            "E3 requires explicit D4 symbol scope"
        )

    raw_protocols = historical.get("validation_protocols")
    raw_protocols = (
        raw_protocols if isinstance(raw_protocols, list) else []
    )
    by_symbol: dict[str, dict[str, Any]] = {}
    for row in raw_protocols:
        if not isinstance(row, dict):
            continue
        symbol = str(row.get("symbol") or "").strip()
        if not symbol or symbol in by_symbol:
            raise ResearchChildExecutionError(
                "D4 validation protocols must contain one row per symbol"
            )
        by_symbol[symbol] = deepcopy(row)
    if set(by_symbol) != set(symbols):
        raise ResearchChildExecutionError(
            "D4 validation protocols do not exactly match symbol scope"
        )

    execution_protocol = (
        deepcopy(historical.get("execution_protocol"))
        if isinstance(historical.get("execution_protocol"), dict)
        else {}
    )
    required_execution_keys = {
        "execution_version",
        "timeframe_synthesis_version",
        "market_data_provider",
        "base_interval_minutes",
        "evaluation_interval_minutes",
        "history_candles",
        "min_candles",
        "initial_capital_usd",
        "fee_bps",
        "slippage_bps",
        "market_structure_version",
    }
    missing = sorted(required_execution_keys - set(execution_protocol))
    if missing:
        raise ResearchChildExecutionError(
            "D4 execution protocol is incomplete: " + ", ".join(missing)
        )

    costs = (
        test_plan.get("cost_assumptions")
        if isinstance(test_plan.get("cost_assumptions"), dict)
        else {}
    )
    for key in (
        "market_data_provider",
        "initial_capital_usd",
        "fee_bps",
        "slippage_bps",
    ):
        if str(costs.get(key)) != str(execution_protocol.get(key)):
            raise ResearchChildExecutionError(
                f"D4 cost assumption does not match execution protocol: {key}"
            )
    if int(costs.get("ai_provider_calls") or 0) != 0:
        raise ResearchChildExecutionError(
            "E3 cannot execute a D4 plan that budgets AI provider calls"
        )

    return symbols, by_symbol, execution_protocol


def _validate_protocol_row(row: dict[str, Any]) -> None:
    required = (
        "evaluation_start",
        "evaluation_end",
        "train_days",
        "test_days",
        "purge_minutes",
        "embargo_days",
        "benchmark_interval_minutes",
        "benchmark_sma_lookback",
        "structure_cache_mode",
    )
    missing = [key for key in required if row.get(key) is None]
    if missing:
        raise ResearchChildExecutionError(
            "D4 symbol protocol is incomplete: " + ", ".join(missing)
        )
    if int(row["train_days"]) <= 0 or int(row["test_days"]) <= 0:
        raise ResearchChildExecutionError(
            "D4 walk-forward train/test windows must be positive"
        )
    if int(row["purge_minutes"]) < 0 or int(row["embargo_days"]) < 0:
        raise ResearchChildExecutionError(
            "D4 purge/embargo must be non-negative"
        )
    if str(row["structure_cache_mode"]) not in {
        "off",
        "prefer",
        "require",
    }:
        raise ResearchChildExecutionError(
            "Unsupported D4 structure cache mode"
        )


def execution_contract_core(
    payload: dict[str, Any],
) -> dict[str, Any]:
    return _execution_core(payload)


def validate_research_execution_contract(
    contract: dict[str, Any],
) -> None:
    if (
        str(contract.get("research_child_execution_version") or "")
        != RESEARCH_CHILD_EXECUTION_VERSION
    ):
        raise ResearchChildExecutionError(
            "Unsupported E3 execution contract version"
        )
    if (
        str(contract.get("research_child_execution_policy_version") or "")
        != RESEARCH_CHILD_EXECUTION_POLICY_VERSION
    ):
        raise ResearchChildExecutionError(
            "Unsupported E3 execution policy"
        )
    if str(contract.get("status") or "") != "READY_FOR_RESEARCH_EXECUTION":
        raise ResearchChildExecutionError(
            "E3 contract is not ready for research execution"
        )
    if contract.get("execution_ready") is not True:
        raise ResearchChildExecutionError(
            "E3 contract must explicitly enable bounded research execution"
        )
    if str(contract.get("next_stage") or "") != "paired_historical_execution":
        raise ResearchChildExecutionError(
            "E3 next_stage must be paired_historical_execution"
        )

    authority = (
        contract.get("authority")
        if isinstance(contract.get("authority"), dict)
        else {}
    )
    if authority.get("historical_research_execution") is not True:
        raise ResearchChildExecutionError(
            "E3 must explicitly grant historical research execution"
        )
    forbidden = (
        "automatic_start",
        "paper_mutation",
        "risk_guard_mutation",
        "promotion",
        "live_execution",
    )
    if any(bool(authority.get(key)) for key in forbidden):
        raise ResearchChildExecutionError(
            "E3 contract grants forbidden downstream authority"
        )

    supplied = str(
        contract.get("execution_contract_fingerprint") or ""
    ).strip()
    expected = canonical_fingerprint(
        execution_contract_core(contract)
    )
    if not supplied or supplied != expected:
        raise ResearchChildExecutionError(
            "E3 execution contract fingerprint mismatch"
        )


def build_research_execution_contract(
    *,
    test_plan: dict[str, Any],
    parent_binding: dict[str, Any],
    child_candidate: dict[str, Any],
    workers: int = 1,
) -> dict[str, Any]:
    plan = deepcopy(test_plan if isinstance(test_plan, dict) else {})
    binding = deepcopy(
        parent_binding if isinstance(parent_binding, dict) else {}
    )
    child = deepcopy(
        child_candidate if isinstance(child_candidate, dict) else {}
    )
    validate_immutable_child_candidate(
        test_plan=plan,
        parent_binding=binding,
        child_candidate=child,
    )
    if not 1 <= int(workers) <= 3:
        raise ResearchChildExecutionError(
            "E3 workers must remain within the verified 1..3 range"
        )

    symbols, protocols, execution_protocol = _protocols_by_symbol(
        plan
    )
    parent = binding["parent"]
    parent_genome = deepcopy(parent["immutable_parent_genome"])
    child_snapshot = child["child"]
    child_genome = deepcopy(child_snapshot["immutable_child_genome"])
    gate_spec = deepcopy(child_snapshot["research_entry_gate_spec"])
    validate_research_entry_gate_spec(gate_spec)

    run_pairs: list[dict[str, Any]] = []
    for symbol in symbols:
        protocol = protocols[symbol]
        _validate_protocol_row(protocol)
        run_pairs.append(
            {
                "symbol": symbol,
                "validation_protocol": protocol,
                "parent": {
                    "lineage": str(parent.get("lineage") or ""),
                    "strategy_version_id": str(
                        parent.get("strategy_version_id") or ""
                    ),
                    "genome": deepcopy(parent_genome),
                    "genome_fingerprint": str(
                        parent.get("parent_genome_fingerprint") or ""
                    ),
                    "research_entry_gate_spec": None,
                },
                "child": {
                    "lineage": str(parent.get("lineage") or ""),
                    "genome": deepcopy(child_genome),
                    "genome_fingerprint": str(
                        child_snapshot.get("child_genome_fingerprint") or ""
                    ),
                    "research_entry_gate_spec": gate_spec,
                },
            }
        )

    provenance = {
        "source_plan_fingerprint": plan["plan_fingerprint"],
        "source_parent_binding_fingerprint": binding[
            "parent_binding_fingerprint"
        ],
        "source_child_candidate_fingerprint": child[
            "child_candidate_fingerprint"
        ],
        "workers": int(workers),
        "execution_mode": BacktestMode.RESEARCH.value,
        "ai_provider_calls": 0,
    }
    core = {
        "research_child_execution_version": (
            RESEARCH_CHILD_EXECUTION_VERSION
        ),
        "research_child_execution_policy_version": (
            RESEARCH_CHILD_EXECUTION_POLICY_VERSION
        ),
        "plan_fingerprint": plan["plan_fingerprint"],
        "parent_binding_fingerprint": binding[
            "parent_binding_fingerprint"
        ],
        "child_candidate_fingerprint": child[
            "child_candidate_fingerprint"
        ],
        "execution_protocol": execution_protocol,
        "run_pairs": run_pairs,
        "provenance": provenance,
    }
    result = {
        **core,
        "execution_contract_fingerprint": canonical_fingerprint(core),
        "status": "READY_FOR_RESEARCH_EXECUTION",
        "execution_ready": True,
        "next_stage": "paired_historical_execution",
        "authority": {
            "historical_research_execution": True,
            "automatic_start": False,
            "paper_mutation": False,
            "risk_guard_mutation": False,
            "promotion": False,
            "live_execution": False,
        },
        "warnings": [
            (
                "E3 authority is limited to deterministic BacktestMode.RESEARCH "
                "under the exact frozen D4 protocol."
            ),
            (
                "Creating this contract does not start a historical job."
            ),
        ],
    }
    validate_research_execution_contract(result)
    return result


async def execute_research_pair(
    *,
    contract: dict[str, Any],
    settings: Settings,
    executor: Callable[..., Awaitable[dict[str, Any]]] = execute_walk_forward,
) -> dict[str, Any]:
    frozen = deepcopy(
        contract if isinstance(contract, dict) else {}
    )
    validate_research_execution_contract(frozen)

    execution_protocol = deepcopy(
        frozen["execution_protocol"]
    )
    workers = int(
        frozen.get("provenance", {}).get("workers") or 1
    )
    per_symbol: dict[str, dict[str, Any]] = {}

    for pair in frozen["run_pairs"]:
        symbol = str(pair["symbol"])
        protocol = dict(pair["validation_protocol"])
        roles: dict[str, Any] = {}

        for role in ("parent", "child"):
            spec = dict(pair[role])
            report = await executor(
                settings=settings,
                symbol=symbol,
                lineage=str(spec["lineage"]),
                genome=deepcopy(spec["genome"]),
                evaluation_start=parse_utc_datetime(
                    protocol["evaluation_start"]
                ),
                evaluation_end=parse_utc_datetime(
                    protocol["evaluation_end"]
                ),
                train_days=int(protocol["train_days"]),
                test_days=int(protocol["test_days"]),
                purge_minutes=int(protocol["purge_minutes"]),
                embargo_days=int(protocol["embargo_days"]),
                benchmark_interval_minutes=int(
                    protocol["benchmark_interval_minutes"]
                ),
                benchmark_sma_lookback=int(
                    protocol["benchmark_sma_lookback"]
                ),
                structure_cache_mode=str(
                    protocol["structure_cache_mode"]
                ),
                execution_protocol=deepcopy(
                    execution_protocol
                ),
                backtest_mode=BacktestMode.RESEARCH,
                workers=workers,
                research_entry_gate_spec=deepcopy(
                    spec.get("research_entry_gate_spec")
                ),
            )
            if not isinstance(report, dict):
                raise ResearchChildExecutionError(
                    f"E3 {role} executor returned a non-object report"
                )
            summary = report.get("summary")
            if not isinstance(summary, dict):
                raise ResearchChildExecutionError(
                    f"E3 {role} executor returned no walk-forward summary"
                )
            roles[role] = {
                "genome_fingerprint": spec["genome_fingerprint"],
                "research_entry_gate_spec_fingerprint": (
                    (
                        spec["research_entry_gate_spec"].get(
                            "spec_fingerprint"
                        )
                    )
                    if isinstance(
                        spec.get("research_entry_gate_spec"),
                        dict,
                    )
                    else None
                ),
                "summary": deepcopy(summary),
                "summary_fingerprint": canonical_fingerprint(
                    summary
                ),
            }

        per_symbol[symbol] = {
            "validation_protocol": protocol,
            **roles,
        }

    report_core = {
        "research_child_execution_version": (
            RESEARCH_CHILD_EXECUTION_VERSION
        ),
        "execution_contract_fingerprint": frozen[
            "execution_contract_fingerprint"
        ],
        "plan_fingerprint": frozen["plan_fingerprint"],
        "parent_binding_fingerprint": frozen[
            "parent_binding_fingerprint"
        ],
        "child_candidate_fingerprint": frozen[
            "child_candidate_fingerprint"
        ],
        "per_symbol": per_symbol,
    }
    return {
        **report_core,
        "execution_report_fingerprint": canonical_fingerprint(
            report_core
        ),
        "status": "COMPLETED",
        "next_stage": "historical_parent_child_comparison",
        "authority": {
            "paper_mutation": False,
            "risk_guard_mutation": False,
            "promotion": False,
            "live_execution": False,
        },
    }
