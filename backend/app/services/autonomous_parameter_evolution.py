"""Autonomous Strategy Evolution v1 — parameter-genome research track.

Runs inside the isolated research runner for one queued
``closed_learning_evolution_runs`` row with
``evolution_track='parameter_genome'``:

    P1 plan      frozen parent genome, one-parameter children, protocols
    P2 discovery bounded deterministic sweep on the first history half
    P3 selection best child that beat the parent on *every* symbol
    P4 holdout   parent vs selected child on the untouched second half
    P5 compare   paired windows, cost-aware, cross-symbol, regime deltas
    P6 evidence  Historical Validation Adapter + Evidence Policy v1

Selection never sees the holdout half, so the holdout is a genuine
out-of-sample confirmation and Evidence Policy receives non-overlapping
same-symbol replication plus cross-symbol confirmation from the same frozen
child genome. Every experiment is fingerprinted by execution semantics only,
so a parent baseline or an identical child is never re-run once completed.

The track has research authority only: it never mutates a seed genome,
never creates a Strategy Version/Challenger (that is the bridge's job),
never touches Risk Guard and never grants PAPER/LIVE authority.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, time, timedelta, timezone
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from typing import Any, Awaitable, Callable
from uuid import UUID

from app.config import Settings
from app.domain.models import BacktestMode
from app.services.agent_strategy import (
    SCORE_NORMALIZATION_ACTIVE_V2,
    SCORE_NORMALIZATION_LEGACY_V1,
)
from app.services.autonomous_strategy_evolution import (
    AUTONOMOUS_EVOLUTION_VERSION,
    HISTORICALLY_RECONSTRUCTABLE_COMPONENTS,
    HISTORICALLY_UNRECONSTRUCTABLE_PARAMETERS,
    MUTATION_KIND_CATEGORICAL,
    MUTATION_KIND_NUMERIC,
    genome_fingerprint,
)
from app.services.closed_learning_evolution import (
    ClosedLearningEvolutionBlocked,
    execute_persisted_experiment_plan,
)
from app.services.evidence_policy import (
    evaluate_learning_evidence_policy,
)
from app.services.experiment_validation_protocol import (
    build_historical_validation_protocol,
)
from app.services.historical_parent_child_comparison import (
    HistoricalParentChildComparisonError,
    paired_window_deltas,
)
from app.services.historical_validation_adapter import (
    run_historical_validation_adapter,
)
from app.services.knowledge_bank import canonical_fingerprint
from app.services.loss_research_history_preflight import run_loss_history_preflight
from app.services.research_validation import (
    challenger_eligibility,
    compact_walk_forward_summary,
)
from app.services.seed_genome_capability import (
    SEED_GENOME_CAPABILITY_CONTRACTS,
)
from app.services.legacy_runtime_parent import (
    rebuild_parent_from_block,
)
from app.services.agent_advisor_retry import settings_for_retry_plan, RETRY_VERSION
from app.services.strategy_baseline import get_strategy_baseline
from app.services.strategy_parameter_registry import (
    AUTONOMOUS_FORBIDDEN_PARAMETERS,
    autonomous_sweep_policy,
)
from app.services.walk_forward_runner import (
    build_walk_forward_execution_protocol,
    execute_walk_forward,
)


PARAMETER_PROTOCOL_VERSION = "autonomous-parameter-evolution-protocol-v1"
PARAMETER_EXPERIMENT_IDENTITY_VERSION = (
    "autonomous-parameter-experiment-v1"
)
PARAMETER_COMPARISON_VERSION = "autonomous-parameter-comparison-v1"
PARAMETER_COMPARISON_POLICY_VERSION = (
    "discovery-selection-holdout-confirmation-v2-risk-adjusted"
)
# TradingCenter optimises long-term risk-adjusted net profit. A child that
# earns more by taking disproportionately more drawdown, or that loses in
# more windows than its parent, is not an improvement. Provisional and
# uncalibrated like the other research thresholds; it only tightens.
ECONOMIC_RISK_POLICY_VERSION = "child-vs-parent-risk-adjusted-v1"
ECONOMIC_DRAWDOWN_FLOOR_PCT = Decimal("0.5")
PARAMETER_VALIDATION_VERSION = "autonomous-parameter-evolution-v1"
EXPERIMENT_TYPE = "autonomous_parameter_evolution"
BASELINE_VARIANT_KEY = "parent"
VALUE_QUANTUM = Decimal("0.000001")
LOSS_ONLY_RESEARCH_TRIGGERS = frozenset({
    "loss_only_cost_aware_entry_quality_v1",
    "loss_only_cost_aware_profit_giveback_v1",
    "loss_dominant_cost_aware_entry_quality_v1",
    "loss_dominant_cost_aware_profit_giveback_v1",
})
LOSS_ONLY_MAX_VARIANTS = 1
LOSS_ONLY_MAX_WORKERS = 1
LOSS_ONLY_MARGIN_DAYS_PER_HALF = 14


def _bounded_loss_only_settings(
    settings: Settings, block: dict[str, Any],
) -> tuple[Settings, dict[str, Any] | None]:
    evidence = block.get("evidence")
    trigger = evidence.get("research_trigger") if isinstance(evidence, dict) else None
    if trigger not in LOSS_ONLY_RESEARCH_TRIGGERS:
        return settings, None
    if not settings.learning_auto_loss_research_enabled:
        raise AutonomousParameterEvolutionBlocked("loss_only_research_disabled")
    if block.get("retry"):
        raise AutonomousParameterEvolutionBlocked("loss_only_advisor_retry_not_supported")

    # Keep the standard evidence windows and all challenger floors. Trim only
    # unused years, add room for embargo and boundary effects in each half.
    required = (
        int(settings.research_walk_forward_train_days)
        + int(settings.research_walk_forward_test_days)
        * int(settings.research_challenger_min_windows)
    )
    stage_days = (
        required
        + int(settings.research_walk_forward_embargo_days)
        * int(settings.research_challenger_min_windows)
        + LOSS_ONLY_MARGIN_DAYS_PER_HALF
    )
    end = _utc_day(settings.research_validation_end_date)
    configured_start = _utc_day(settings.research_validation_start_date)
    start = max(configured_start, end - timedelta(days=2 * stage_days))
    if start >= end or (end - start).days < 2 * required:
        raise AutonomousParameterEvolutionBlocked(
            "loss_only_bounded_window_cannot_meet_unchanged_evidence_floors"
        )
    bounded = settings.model_copy(update={
        "research_validation_start_date": start.date().isoformat(),
        "research_validation_end_date": end.date().isoformat(),
        "research_walk_forward_workers": min(
            int(settings.research_walk_forward_workers), LOSS_ONLY_MAX_WORKERS
        ),
    })
    return bounded, {
        "version": "bounded-loss-only-research-v1",
        "start": start.date().isoformat(),
        "end": end.date().isoformat(),
        "max_variants": LOSS_ONLY_MAX_VARIANTS,
        "max_walk_forward_workers": LOSS_ONLY_MAX_WORKERS,
        "discovery_and_holdout_required": True,
        "same_minimum_windows": int(settings.research_challenger_min_windows),
        "same_minimum_trades": int(settings.research_challenger_min_trades),
        "does_not_weaken_evidence_floors": True,
    }


class AutonomousParameterEvolutionBlocked(ClosedLearningEvolutionBlocked):
    pass


def _authority() -> dict[str, bool]:
    return {
        "candidate_creation": False,
        "strategy_version_creation": False,
        "challenger_creation": False,
        "paper_mutation": False,
        "seed_genome_mutation": False,
        "risk_guard_mutation": False,
        "promotion": False,
        "paper_activation": False,
        "execution_authority": False,
        "live_authority": False,
    }


def _decimal(value: Any) -> Decimal:
    if value is None or isinstance(value, bool):
        raise AutonomousParameterEvolutionBlocked(
            f"Expected finite numeric value, got {value!r}"
        )
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise AutonomousParameterEvolutionBlocked(
            f"Expected finite numeric value, got {value!r}"
        ) from exc
    if not parsed.is_finite():
        raise AutonomousParameterEvolutionBlocked(
            f"Expected finite numeric value, got {value!r}"
        )
    return parsed


def number_string(value: Decimal) -> str:
    if value == 0:
        return "0"
    rendered = format(value.normalize(), "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered or "0"


def _get_path(payload: dict[str, Any], path: str) -> Any:
    current: Any = payload
    for key in path.split("."):
        if not isinstance(current, dict) or key not in current:
            raise AutonomousParameterEvolutionBlocked(
                f"Parent genome has no parameter {path}"
            )
        current = current[key]
    return current


def _set_path(payload: dict[str, Any], path: str, value: Any) -> None:
    keys = path.split(".")
    current: Any = payload
    for key in keys[:-1]:
        if not isinstance(current, dict) or key not in current:
            raise AutonomousParameterEvolutionBlocked(
                f"Child genome cannot set missing parameter {path}"
            )
        current = current[key]
    if not isinstance(current, dict) or keys[-1] not in current:
        # Autonomous evolution may only change an existing runtime key; it
        # never introduces a new component/timeframe/parameter.
        raise AutonomousParameterEvolutionBlocked(
            f"Child genome cannot introduce new parameter {path}"
        )
    current[keys[-1]] = value


def changed_leaf_paths(
    parent: Any,
    child: Any,
    prefix: str = "",
) -> list[str]:
    if isinstance(parent, dict) and isinstance(child, dict):
        paths: list[str] = []
        for key in sorted(set(parent) | set(child), key=str):
            path = f"{prefix}.{key}" if prefix else str(key)
            if key not in parent or key not in child:
                paths.append(path)
                continue
            paths.extend(changed_leaf_paths(parent[key], child[key], path))
        return paths
    if canonical_fingerprint({"v": parent}) != canonical_fingerprint(
        {"v": child}
    ):
        return [prefix]
    return []


def _quantize(value: Decimal, integer: bool) -> Decimal:
    if integer:
        return value.to_integral_value(rounding=ROUND_HALF_EVEN)
    return value.quantize(VALUE_QUANTUM, rounding=ROUND_HALF_EVEN)


def numeric_sweep_values(
    *,
    parameter: str,
    baseline: Decimal,
    direction: str,
    integer: bool = False,
) -> dict[str, Any]:
    """Deterministic registry-bounded sweep, baseline excluded.

    Values move away from the frozen parent in the evidence direction first,
    then one opposite-direction control, always clamped to canonical hard
    bounds and capped at AUTONOMOUS_MAX_SWEEP_VARIANTS.
    """

    if parameter in AUTONOMOUS_FORBIDDEN_PARAMETERS:
        raise AutonomousParameterEvolutionBlocked(
            f"Risk parameter {parameter} can never be auto-optimized"
        )
    policy = autonomous_sweep_policy(parameter)
    if policy is None:
        raise AutonomousParameterEvolutionBlocked(
            f"No autonomous sweep policy for parameter={parameter}"
        )
    if direction not in {"increase", "decrease"}:
        raise AutonomousParameterEvolutionBlocked(
            f"Unsupported sweep direction={direction or 'missing'}"
        )
    hard_min = _decimal(policy["hard_min"])
    hard_max = _decimal(policy["hard_max"])
    if not hard_min <= baseline <= hard_max:
        raise AutonomousParameterEvolutionBlocked(
            "Parent value is outside canonical registry bounds"
        )
    if policy.get("step_size") is not None:
        step = _decimal(policy["step_size"])
    else:
        step = baseline * _decimal(policy.get("step_fraction"))
    if step <= 0:
        raise AutonomousParameterEvolutionBlocked(
            f"Sweep step must be positive for parameter={parameter}"
        )
    sign = Decimal("1") if direction == "increase" else Decimal("-1")
    ordered: list[Decimal] = []
    for k in range(1, int(policy["observed_direction_steps"]) + 1):
        ordered.append(baseline + sign * step * k)
    for k in range(1, int(policy["opposite_direction_steps"]) + 1):
        ordered.append(baseline - sign * step * k)

    values: list[Decimal] = []
    for raw in ordered:
        value = _quantize(raw, integer)
        if value == baseline or not hard_min <= value <= hard_max:
            continue
        if value not in values:
            values.append(value)
        if len(values) >= int(policy["max_variants"]):
            break
    if not values:
        raise AutonomousParameterEvolutionBlocked(
            "Sweep produced no in-bounds child values"
        )
    return {
        "policy": {
            key: (str(value) if isinstance(value, Decimal) else value)
            for key, value in policy.items()
        },
        "step": number_string(step),
        "values": sorted(values),
    }


def variant_strategy_version(lineage: str, fingerprint: str) -> str:
    return f"auto-{lineage}-{fingerprint[:16]}"


def _utc_day(value: Any) -> datetime:
    raw = str(value).strip()
    parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    parsed = parsed.astimezone(timezone.utc)
    return datetime.combine(parsed.date(), time.min, tzinfo=timezone.utc)


def _periods(settings: Settings) -> dict[str, dict[str, str]]:
    start = _utc_day(settings.research_validation_start_date)
    end = _utc_day(settings.research_validation_end_date)
    if end <= start:
        raise AutonomousParameterEvolutionBlocked(
            "Research validation period is empty"
        )
    midpoint = start + timedelta(days=(end - start).days // 2)
    required_days = int(settings.research_walk_forward_train_days) + int(
        settings.research_walk_forward_test_days
    ) * int(settings.research_challenger_min_windows)
    for label, (left, right) in {
        "discovery": (start, midpoint),
        "holdout": (midpoint, end),
    }.items():
        if (right - left).days < required_days:
            raise AutonomousParameterEvolutionBlocked(
                f"{label} half is shorter than the minimum walk-forward "
                f"evidence span ({required_days} days)"
            )
    return {
        "discovery": {
            "evaluation_start": start.isoformat(timespec="seconds"),
            "evaluation_end": midpoint.isoformat(timespec="seconds"),
        },
        "holdout": {
            "evaluation_start": midpoint.isoformat(timespec="seconds"),
            "evaluation_end": end.isoformat(timespec="seconds"),
        },
    }


def _autonomous_block(candidate: dict[str, Any]) -> dict[str, Any]:
    hypothesis = (
        candidate.get("hypothesis")
        if isinstance(candidate.get("hypothesis"), dict)
        else {}
    )
    block = hypothesis.get("autonomous_evolution")
    if not isinstance(block, dict):
        raise AutonomousParameterEvolutionBlocked(
            "Candidate has no autonomous evolution provenance"
        )
    if block.get("version") != AUTONOMOUS_EVOLUTION_VERSION:
        raise AutonomousParameterEvolutionBlocked(
            "Unsupported autonomous evolution version"
        )
    return block


def build_parameter_evolution_plan(
    *,
    candidate: dict[str, Any],
    settings: Settings,
    evolution_run_id: str | None = None,
) -> dict[str, Any]:
    if str(candidate.get("origin_type") or "") != "post_trade":
        raise AutonomousParameterEvolutionBlocked(
            "Parameter evolution only accepts post_trade candidates"
        )
    if str(candidate.get("status") or "") not in {"draft", "walk_forward"}:
        raise AutonomousParameterEvolutionBlocked(
            "Parameter evolution candidate is not in a runnable state"
        )
    block = _autonomous_block(candidate)
    lineage = str(candidate.get("lineage") or "").strip()
    parent_block = (
        block.get("parent") if isinstance(block.get("parent"), dict) else {}
    )
    if not lineage or lineage != str(parent_block.get("lineage") or ""):
        raise AutonomousParameterEvolutionBlocked(
            "Candidate lineage does not match its frozen parent"
        )

    # The parent is either the seed baseline or a versioned legacy runtime
    # parent. Both are rebuilt here from code constants (seed genome, legacy
    # key list, documented runtime defaults) and must reproduce the frozen
    # fingerprint; a parent that cannot be rebuilt is never replayed.
    resolved = rebuild_parent_from_block(
        lineage=lineage, parent_block=parent_block
    )
    if resolved.baseline is None or resolved.blockers:
        raise AutonomousParameterEvolutionBlocked(
            "Parent is not a runtime-faithful seed or legacy runtime baseline: "
            + ", ".join(resolved.blockers or ("parent_unresolved",))
        )
    baseline = resolved.baseline
    parent_genome = deepcopy(baseline.genome)
    parent_fingerprint = genome_fingerprint(parent_genome)
    if (
        parent_fingerprint != str(parent_block.get("genome_fingerprint") or "")
        or genome_fingerprint(parent_block.get("genome") or {})
        != parent_fingerprint
    ):
        # The canonical parent changed after the hypothesis was formed.
        raise AutonomousParameterEvolutionBlocked(
            "Parent genome drifted from the frozen hypothesis parent"
        )

    mutation_kind = str(block.get("mutation_kind") or "")
    parameter = str(block.get("parameter") or "").strip()
    direction = str(block.get("direction") or "").strip()
    variants: list[dict[str, Any]] = []
    sweep_metadata: dict[str, Any]

    if mutation_kind == MUTATION_KIND_NUMERIC:
        if parameter in HISTORICALLY_UNRECONSTRUCTABLE_PARAMETERS:
            raise AutonomousParameterEvolutionBlocked(
                f"{parameter} is not historically reconstructable"
            )
        parent_value = _get_path(parent_genome, parameter)
        integer = isinstance(parent_value, int) and not isinstance(
            parent_value,
            bool,
        )
        sweep = numeric_sweep_values(
            parameter=parameter,
            baseline=_decimal(parent_value),
            direction=direction,
            integer=integer,
        )
        sweep_metadata = {
            "mutation_kind": mutation_kind,
            "parameter": parameter,
            "direction": direction,
            "parent_value": number_string(_decimal(parent_value)),
            "step": sweep["step"],
            "registry_policy": sweep["policy"],
            "values": [number_string(value) for value in sweep["values"]],
        }
        for value in sweep["values"]:
            child = deepcopy(parent_genome)
            _set_path(
                child,
                parameter,
                int(value) if integer else float(value),
            )
            variants.append(
                {
                    "value": number_string(value),
                    "parent_value": number_string(_decimal(parent_value)),
                    "genome": child,
                }
            )
    elif mutation_kind == MUTATION_KIND_CATEGORICAL:
        if parameter != "score_normalization_policy" or (
            direction != SCORE_NORMALIZATION_ACTIVE_V2
        ):
            raise AutonomousParameterEvolutionBlocked(
                "Unsupported categorical autonomous candidate"
            )
        parent_policy = str(
            parent_genome.get("score_normalization_policy")
            or SCORE_NORMALIZATION_LEGACY_V1
        )
        if parent_policy != SCORE_NORMALIZATION_LEGACY_V1:
            raise AutonomousParameterEvolutionBlocked(
                "Parent is not on legacy-retained-v1 normalization"
            )
        contract = SEED_GENOME_CAPABILITY_CONTRACTS.get(lineage) or {}
        required = set(contract.get("required") or [])
        if not required or not required.issubset(
            HISTORICALLY_RECONSTRUCTABLE_COMPONENTS
        ):
            raise AutonomousParameterEvolutionBlocked(
                "Historical replay cannot satisfy the required-component "
                "contract under active-contributors-v2"
            )
        child = deepcopy(parent_genome)
        # Seeds omit the key (legacy default). Setting it is the one
        # categorical change; required-component-gate-v1 is always enforced
        # under v2 both at runtime and in faithful replay.
        child["score_normalization_policy"] = SCORE_NORMALIZATION_ACTIVE_V2
        variants.append(
            {
                "value": SCORE_NORMALIZATION_ACTIVE_V2,
                "parent_value": parent_policy,
                "genome": child,
            }
        )
        sweep_metadata = {
            "mutation_kind": mutation_kind,
            "parameter": parameter,
            "direction": direction,
            "parent_value": parent_policy,
            "values": [SCORE_NORMALIZATION_ACTIVE_V2],
            "required_component_gate": "required-component-gate-v1",
            "required_components": sorted(required),
        }
    else:
        raise AutonomousParameterEvolutionBlocked(
            f"Unsupported mutation kind={mutation_kind or 'missing'}"
        )

    for item in variants:
        changed = changed_leaf_paths(parent_genome, item["genome"])
        if changed != [parameter]:
            raise AutonomousParameterEvolutionBlocked(
                "Each child must change exactly one parameter; "
                f"changed={changed}"
            )
        if any(path in AUTONOMOUS_FORBIDDEN_PARAMETERS for path in changed):
            raise AutonomousParameterEvolutionBlocked(
                "Risk parameter mutation is forbidden"
            )
        item["genome_fingerprint"] = genome_fingerprint(item["genome"])
        item["strategy_version"] = variant_strategy_version(
            lineage,
            item["genome_fingerprint"],
        )
        item["variant_key"] = item["genome_fingerprint"][:16]
        item["mutation"] = {
            "parameter": parameter,
            "parent_value": item["parent_value"],
            "child_value": item["value"],
            "changed_paths": changed,
        }
    if genome_fingerprint(parent_genome) != parent_fingerprint:
        raise AutonomousParameterEvolutionBlocked(
            "Parent genome was mutated while building children"
        )

    try:
        plan_settings = settings_for_retry_plan(
            block=block, settings=settings, lineage=lineage,
            parent_fingerprint=parent_fingerprint,
        )
    except (ValueError, TypeError) as exc:
        raise AutonomousParameterEvolutionBlocked(
            f"Unverifiable advisor retry: {exc}"
        ) from exc
    plan_settings, loss_only_budget = _bounded_loss_only_settings(
        plan_settings, block,
    )
    if loss_only_budget is not None:
        # The existing hypothesis identity covers the whole lineage, so keep
        # cross-symbol confirmation. Do not cherry-pick the triggering symbol.
        observed_direction = str(block.get("direction") or "")
        parent_value = _decimal(_get_path(parent_genome, parameter))
        variants = [
            item for item in variants
            if (
                _decimal(item["value"]) > parent_value
                if observed_direction == "increase"
                else _decimal(item["value"]) < parent_value
            )
        ][:LOSS_ONLY_MAX_VARIANTS]
        if not variants:
            raise AutonomousParameterEvolutionBlocked(
                "loss_only_no_in_bounds_observed_direction_variant"
            )
        sweep_metadata = {
            **sweep_metadata,
            "values": [item["value"] for item in variants],
            "budget_selection_rule": "first_in_bounds_observed_direction_variant",
        }
    symbols = list(dict.fromkeys(plan_settings.market_data_symbol_list))
    if not symbols:
        raise AutonomousParameterEvolutionBlocked(
            "Parameter evolution requires explicit symbols"
        )
    periods = _periods(plan_settings)
    protocols = {
        stage: {
            symbol: build_historical_validation_protocol(
                settings=plan_settings,
                symbol=symbol,
                evaluation_start=period["evaluation_start"],
                evaluation_end=period["evaluation_end"],
            )
            for symbol in symbols
        }
        for stage, period in periods.items()
    }
    core = {
        "protocol_version": PARAMETER_PROTOCOL_VERSION,
        "candidate_id": str(candidate["id"]),
        "hypothesis_identity_fingerprint": block.get(
            "hypothesis_identity_fingerprint"
        ),
        "lineage": lineage,
        "strategy_type": baseline.strategy_type,
        "parent": {
            "source": baseline.source,
            "genome": parent_genome,
            "genome_fingerprint": parent_fingerprint,
            "strategy_version": lineage,
            **({"legacy": deepcopy(resolved.legacy)} if resolved.legacy else {}),
        },
        "mutation": sweep_metadata,
        **({"research_budget": loss_only_budget} if loss_only_budget else {}),
        **(
            {"research_trigger": block["evidence"]["research_trigger"]}
            if isinstance(block.get("evidence"), dict)
            and block["evidence"].get("research_trigger")
            else {}
        ),
        "variants": [
            {
                key: deepcopy(item[key])
                for key in (
                    "variant_key",
                    "value",
                    "genome",
                    "genome_fingerprint",
                    "strategy_version",
                    "mutation",
                )
            }
            for item in variants
        ],
        "symbols": symbols,
        "periods": periods,
        "validation_protocols": protocols,
        "execution_protocol": build_walk_forward_execution_protocol(
            settings
        ),
        "backtest_mode": BacktestMode.FAITHFUL.value,
        "selection_trial_count": len(variants),
        **({"advisor_retry": deepcopy(block["retry"])} if block.get("retry") else {}),
        "one_parameter_per_child": True,
        "same_costs_data_protocol_for_parent_and_child": True,
        "purged_walk_forward_required": True,
        "provider_calls_required": 0,
    }
    return {
        **core,
        "plan_fingerprint": canonical_fingerprint(core),
        "evolution_run_id": evolution_run_id,
        "authority": _authority(),
    }


def build_experiment_plan(
    *,
    plan: dict[str, Any],
    stage: str,
    symbol: str,
    variant: dict[str, Any] | None,
    selection_trial_count: int,
) -> dict[str, Any]:
    """Experiment identity is execution semantics only (no candidate id).

    Identical genome + protocol + costs + trial count reuse one persisted
    experiment across candidates, so the parent baseline is never re-run.
    """

    protocol = deepcopy(plan["validation_protocols"][stage][symbol])
    if variant is None:
        genome = deepcopy(plan["parent"]["genome"])
        fingerprint = plan["parent"]["genome_fingerprint"]
        strategy_version = str(plan["parent"]["strategy_version"])
        role = "parent"
    else:
        genome = deepcopy(variant["genome"])
        fingerprint = variant["genome_fingerprint"]
        strategy_version = str(variant["strategy_version"])
        role = "child"
    if genome_fingerprint(genome) != fingerprint:
        raise AutonomousParameterEvolutionBlocked(
            "Experiment genome does not match its frozen fingerprint"
        )
    identity = {
        "identity_version": PARAMETER_EXPERIMENT_IDENTITY_VERSION,
        "lineage": plan["lineage"],
        "strategy_version": strategy_version,
        "genome_fingerprint": fingerprint,
        "validation_protocol": protocol,
        "execution_protocol": deepcopy(plan["execution_protocol"]),
        "backtest_mode": plan["backtest_mode"],
        "selection_trial_count": int(selection_trial_count),
    }
    experiment_fingerprint = canonical_fingerprint(identity)
    config_snapshot = {
        "experiment_identity": identity,
        "experiment_fingerprint": experiment_fingerprint,
        "genome": genome,
        "genome_fingerprint": fingerprint,
        "validation_protocol": protocol,
        "execution_protocol": deepcopy(plan["execution_protocol"]),
        "backtest_mode": plan["backtest_mode"],
        "stage": stage,
        "role": role,
        "source_plan_fingerprint": plan["plan_fingerprint"],
        "source_candidate_id": plan["candidate_id"],
        "source_evolution_run_id": plan.get("evolution_run_id"),
        "mutation": deepcopy(variant["mutation"]) if variant else None,
        "project_knowledge_on_completion": False,
        "execution_authority": False,
        "live_authority": False,
    }
    return {
        "candidate_id": None,
        "name": (
            f"Autonomous {plan['lineage']} {stage} {role} "
            f"{fingerprint[:12]} {symbol}"
        ),
        "experiment_type": EXPERIMENT_TYPE,
        "symbol": symbol,
        "lineage": plan["lineage"],
        "strategy_type": plan["strategy_type"],
        "mode": plan["backtest_mode"],
        "evaluation_start": datetime.fromisoformat(
            protocol["evaluation_start"]
        ),
        "evaluation_end": datetime.fromisoformat(protocol["evaluation_end"]),
        "train_days": int(protocol["train_days"]),
        "test_days": int(protocol["test_days"]),
        "purge_minutes": int(protocol["purge_minutes"]),
        "embargo_days": int(protocol["embargo_days"]),
        "benchmark_interval_minutes": int(
            protocol["benchmark_interval_minutes"]
        ),
        "benchmark_sma_lookback": int(protocol["benchmark_sma_lookback"]),
        "structure_cache_mode": str(protocol["structure_cache_mode"]),
        "strategy_version": strategy_version,
        "config_snapshot": config_snapshot,
        "experiment_fingerprint": experiment_fingerprint,
    }


async def _run_experiment(
    *,
    plan: dict[str, Any],
    stage: str,
    symbol: str,
    variant: dict[str, Any] | None,
    selection_trial_count: int,
    settings: Settings,
    research_results_repository: Any,
    executor: Callable[..., Awaitable[dict[str, Any]]],
) -> dict[str, Any]:
    experiment_plan = build_experiment_plan(
        plan=plan,
        stage=stage,
        symbol=symbol,
        variant=variant,
        selection_trial_count=selection_trial_count,
    )
    protocol = experiment_plan["config_snapshot"]["validation_protocol"]
    kwargs = {
        "settings": settings,
        "symbol": symbol,
        "lineage": plan["lineage"],
        "genome": deepcopy(experiment_plan["config_snapshot"]["genome"]),
        "evaluation_start": experiment_plan["evaluation_start"],
        "evaluation_end": experiment_plan["evaluation_end"],
        "train_days": int(protocol["train_days"]),
        "test_days": int(protocol["test_days"]),
        "purge_minutes": int(protocol["purge_minutes"]),
        "embargo_days": int(protocol["embargo_days"]),
        "benchmark_interval_minutes": int(
            protocol["benchmark_interval_minutes"]
        ),
        "benchmark_sma_lookback": int(protocol["benchmark_sma_lookback"]),
        "structure_cache_mode": str(protocol["structure_cache_mode"]),
        "execution_protocol": deepcopy(plan["execution_protocol"]),
        "backtest_mode": BacktestMode.FAITHFUL,
        "workers": max(
            1,
            min(
                int(settings.research_walk_forward_workers),
                LOSS_ONLY_MAX_WORKERS if plan.get("research_budget") else 3,
            ),
        ),
        "selection_trial_count": int(selection_trial_count),
    }
    report = await execute_persisted_experiment_plan(
        plan=experiment_plan,
        research_results_repository=research_results_repository,
        executor=executor,
        execution_kwargs=kwargs,
    )
    summary = report.get("summary") if isinstance(report, dict) else None
    if not isinstance(summary, dict) or not summary:
        raise AutonomousParameterEvolutionBlocked(
            f"{stage} {symbol} experiment returned no walk-forward summary"
        )
    compact = compact_walk_forward_summary(summary)
    persisted = (
        report.get("persisted_experiment")
        if isinstance(report.get("persisted_experiment"), dict)
        else {}
    )
    return {
        "experiment_id": persisted.get("experiment_id"),
        "experiment_fingerprint": experiment_plan["experiment_fingerprint"],
        "reused": bool(persisted.get("reused")),
        "strategy_version": experiment_plan["strategy_version"],
        "genome_fingerprint": experiment_plan["config_snapshot"][
            "genome_fingerprint"
        ],
        "summary": compact,
        "summary_fingerprint": canonical_fingerprint(compact),
    }


def _symbol_delta(
    parent: dict[str, Any],
    child: dict[str, Any],
) -> dict[str, Any]:
    try:
        rows = paired_window_deltas(
            parent_summary=parent["summary"],
            child_summary=child["summary"],
        )
    except HistoricalParentChildComparisonError as exc:
        return {"integrity_error": str(exc), "paired_windows": 0}
    deltas = [row["child_minus_parent_return_pct"] for row in rows]
    mean = sum(deltas, Decimal("0")) / Decimal(len(deltas))
    return {
        "integrity_error": None,
        "paired_windows": len(rows),
        "mean_child_minus_parent_return_pct": str(mean),
        "positive": mean > 0,
        "windows": [
            {
                "index": row["index"],
                "regime": row["regime"],
                "child_minus_parent_return_pct": str(
                    row["child_minus_parent_return_pct"]
                ),
                "child_return_pct": str(row["child_return_pct"]),
            }
            for row in rows
        ],
    }


def _window_loss_share(summary: dict[str, Any]) -> Decimal | None:
    windows = [item for item in summary.get("windows") or [] if isinstance(item, dict)]
    values = []
    for item in windows:
        value = (item.get("strategy") or {}).get("return_pct")
        try:
            values.append(Decimal(str(value)))
        except (InvalidOperation, ValueError, TypeError):
            return None
    if not values:
        return None
    return Decimal(sum(1 for value in values if value < 0)) / Decimal(len(values))


def economic_risk_check(
    parent: dict[str, Any],
    child: dict[str, Any],
) -> dict[str, Any]:
    """Child vs parent on drawdown-adjusted return and loss-window share.

    ``parent``/``child`` are experiment results with a compact walk-forward
    ``summary``. Missing risk metrics fail closed (``passed`` false with
    ``risk_metrics_missing``).
    """

    def metrics(result: dict[str, Any]) -> dict[str, Any]:
        summary = result.get("summary") or {}
        strategy = summary.get("strategy") or {}
        try:
            mean = Decimal(str(strategy.get("mean_return_pct")))
            drawdown = Decimal(str(strategy.get("worst_max_drawdown_pct")))
        except (InvalidOperation, ValueError, TypeError):
            return {"available": False}
        if not mean.is_finite() or not drawdown.is_finite():
            return {"available": False}
        loss_share = _window_loss_share(summary)
        risk_adjusted = mean / max(abs(drawdown), ECONOMIC_DRAWDOWN_FLOOR_PCT)
        return {
            "available": loss_share is not None,
            "mean_return_pct": mean,
            "worst_max_drawdown_pct": abs(drawdown),
            "risk_adjusted_return": risk_adjusted,
            "loss_window_share": loss_share,
        }

    parent_metrics = metrics(parent)
    child_metrics = metrics(child)
    if not parent_metrics["available"] or not child_metrics["available"]:
        return {
            "policy_version": ECONOMIC_RISK_POLICY_VERSION,
            "passed": False,
            "reason": "risk_metrics_missing",
            "parent": {k: str(v) if isinstance(v, Decimal) else v for k, v in parent_metrics.items()},
            "child": {k: str(v) if isinstance(v, Decimal) else v for k, v in child_metrics.items()},
        }
    checks = {
        "risk_adjusted_return_not_worse": (
            child_metrics["risk_adjusted_return"] >= parent_metrics["risk_adjusted_return"]
        ),
        "loss_window_share_not_worse": (
            child_metrics["loss_window_share"] <= parent_metrics["loss_window_share"]
        ),
    }
    failed = sorted(name for name, passed in checks.items() if not passed)
    return {
        "policy_version": ECONOMIC_RISK_POLICY_VERSION,
        "passed": not failed,
        "reason": None if not failed else ",".join(failed),
        "checks": checks,
        "parent": {k: str(v) for k, v in parent_metrics.items() if k != "available"},
        "child": {k: str(v) for k, v in child_metrics.items() if k != "available"},
        "deltas": {
            "mean_return_pct": str(child_metrics["mean_return_pct"] - parent_metrics["mean_return_pct"]),
            "worst_max_drawdown_pct": str(
                child_metrics["worst_max_drawdown_pct"] - parent_metrics["worst_max_drawdown_pct"]
            ),
            "risk_adjusted_return": str(
                child_metrics["risk_adjusted_return"] - parent_metrics["risk_adjusted_return"]
            ),
            "loss_window_share": str(
                child_metrics["loss_window_share"] - parent_metrics["loss_window_share"]
            ),
        },
        "drawdown_floor_pct": str(ECONOMIC_DRAWDOWN_FLOOR_PCT),
    }


def _eligibility(
    *,
    stage_results: dict[str, dict[str, Any]],
    variant_key: str,
    settings: Settings,
) -> dict[str, Any]:
    return challenger_eligibility(
        per_symbol={
            symbol: {"walk_forward": results[variant_key]["summary"]}
            for symbol, results in stage_results.items()
            if variant_key in results
        },
        settings=settings,
    )


def select_discovery_winner(
    *,
    plan: dict[str, Any],
    discovery: dict[str, dict[str, Any]],
    settings: Settings,
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for variant in plan["variants"]:
        key = variant["variant_key"]
        per_symbol = {
            symbol: _symbol_delta(
                discovery[symbol][BASELINE_VARIANT_KEY],
                discovery[symbol][key],
            )
            for symbol in plan["symbols"]
        }
        eligibility = _eligibility(
            stage_results=discovery,
            variant_key=key,
            settings=settings,
        )
        integrity = sorted(
            f"{symbol}:{item['integrity_error']}"
            for symbol, item in per_symbol.items()
            if item.get("integrity_error")
        )
        risk = {
            symbol: economic_risk_check(
                discovery[symbol][BASELINE_VARIANT_KEY],
                discovery[symbol][key],
            )
            for symbol in plan["symbols"]
        }
        risk_ok = all(item["passed"] for item in risk.values())
        means = [
            Decimal(item["mean_child_minus_parent_return_pct"])
            for item in per_symbol.values()
            if not item.get("integrity_error")
        ]
        all_positive = (
            not integrity
            and len(means) == len(plan["symbols"])
            and all(value > 0 for value in means)
        )
        rows.append(
            {
                "variant_key": key,
                "value": variant["value"],
                "genome_fingerprint": variant["genome_fingerprint"],
                "per_symbol": {
                    symbol: {
                        k: v for k, v in item.items() if k != "windows"
                    }
                    for symbol, item in per_symbol.items()
                },
                "child_challenger_gate": eligibility,
                "integrity_reasons": integrity,
                "beats_parent_on_every_symbol": all_positive,
                "risk_adjusted_not_worse_on_every_symbol": risk_ok,
                "economic_risk_check": risk,
                "worst_symbol_mean_delta_pct": (
                    str(min(means)) if means else None
                ),
                "qualified": bool(
                    all_positive and risk_ok and eligibility.get("eligible") is True
                ),
            }
        )

    def distance(row: dict[str, Any]) -> Decimal:
        try:
            return abs(
                Decimal(row["value"])
                - Decimal(plan["mutation"]["parent_value"])
            )
        except (InvalidOperation, ValueError):
            return Decimal("0")

    qualified = [row for row in rows if row["qualified"]]
    # Conservative and deterministic: best worst-symbol improvement, then
    # the smallest move away from the parent, then the value string.
    qualified.sort(
        key=lambda row: (
            -Decimal(row["worst_symbol_mean_delta_pct"]),
            distance(row),
            str(row["value"]),
        )
    )
    selected = qualified[0] if qualified else None
    core = {
        "plan_fingerprint": plan["plan_fingerprint"],
        "selection_rule": (
            "max_worst_symbol_paired_delta_then_min_distance_then_value"
        ),
        "selection_trial_count": len(rows),
        "rows": rows,
        "selected_variant_key": selected["variant_key"] if selected else None,
        "all_integrity_failed": bool(rows)
        and all(row["integrity_reasons"] for row in rows),
    }
    return {**core, "selection_fingerprint": canonical_fingerprint(core)}


def compare_holdout(
    *,
    plan: dict[str, Any],
    selection: dict[str, Any],
    discovery: dict[str, dict[str, Any]],
    holdout: dict[str, dict[str, Any]],
    settings: Settings,
) -> dict[str, Any]:
    key = str(selection.get("selected_variant_key") or "")
    variant = next(
        (item for item in plan["variants"] if item["variant_key"] == key),
        None,
    )
    integrity: list[str] = []
    per_symbol: dict[str, Any] = {}
    regime_rows: dict[str, list[Decimal]] = {}
    eligibility: dict[str, Any] = {}
    economic_risk: dict[str, Any] = {}

    if variant is None:
        classification = (
            "INCONCLUSIVE"
            if selection.get("all_integrity_failed")
            else "FAILED_SUCCESS_CRITERIA"
        )
        decision = (
            "RESEARCH_REVIEW_REQUIRED"
            if classification == "INCONCLUSIVE"
            else "NO_CHILD_CLEARED_DISCOVERY"
        )
    else:
        for symbol in plan["symbols"]:
            item = _symbol_delta(
                holdout[symbol][BASELINE_VARIANT_KEY],
                holdout[symbol][key],
            )
            if item.get("integrity_error"):
                integrity.append(f"{symbol}:{item['integrity_error']}")
            per_symbol[symbol] = {
                k: v for k, v in item.items() if k != "windows"
            }
            per_symbol[symbol]["parent_summary_fingerprint"] = holdout[
                symbol
            ][BASELINE_VARIANT_KEY]["summary_fingerprint"]
            per_symbol[symbol]["child_summary_fingerprint"] = holdout[
                symbol
            ][key]["summary_fingerprint"]
            for stage_results in (discovery, holdout):
                stage_item = _symbol_delta(
                    stage_results[symbol][BASELINE_VARIANT_KEY],
                    stage_results[symbol][key],
                )
                for window in stage_item.get("windows") or []:
                    regime_rows.setdefault(
                        str(window["regime"] or "unlabeled"),
                        [],
                    ).append(
                        Decimal(window["child_minus_parent_return_pct"])
                    )
        eligibility = _eligibility(
            stage_results=holdout,
            variant_key=key,
            settings=settings,
        )
        economic_risk = {
            symbol: economic_risk_check(
                holdout[symbol][BASELINE_VARIANT_KEY],
                holdout[symbol][key],
            )
            for symbol in plan["symbols"]
        }
        risk_missing = any(
            item.get("reason") == "risk_metrics_missing" for item in economic_risk.values()
        )
        risk_ok = all(item["passed"] for item in economic_risk.values())
        checks = eligibility.get("checks") or {}
        adequate = bool(
            (checks.get("minimum_windows") or {}).get("passed")
            and (checks.get("minimum_trades") or {}).get("passed")
        )
        every_symbol_positive = bool(per_symbol) and all(
            bool(item.get("positive")) for item in per_symbol.values()
        )
        # For all-loser triggers, a child that merely loses less than its
        # parent is not a proven trading edge. The no-trade alternative has
        # zero net return and must be beaten on each separate symbol.
        no_trade_beaten = True
        if plan.get("research_trigger") in {
            "loss_only_cost_aware_entry_quality_v1",
            "loss_only_cost_aware_profit_giveback_v1",
            "loss_dominant_cost_aware_entry_quality_v1",
            "loss_dominant_cost_aware_profit_giveback_v1",
        }:
            try:
                no_trade_beaten = all(
                    Decimal(str(
                        holdout[symbol][key]["summary"]["strategy"]["mean_return_pct"]
                    )).is_finite()
                    and Decimal(str(
                        holdout[symbol][key]["summary"]["strategy"]["mean_return_pct"]
                    )) > 0
                    for symbol in plan["symbols"]
                )
            except (KeyError, TypeError, ValueError, InvalidOperation):
                no_trade_beaten = False
        if integrity or risk_missing:
            classification = "INCONCLUSIVE"
            decision = "RESEARCH_REVIEW_REQUIRED"
        elif not adequate:
            classification = "INCONCLUSIVE"
            decision = "INSUFFICIENT_EVIDENCE"
        elif not no_trade_beaten:
            classification = "FAILED_SUCCESS_CRITERIA"
            decision = "LOSS_ONLY_CHILD_NOT_PROFITABLE_VS_NO_TRADE"
        elif eligibility.get("eligible") is True and every_symbol_positive and risk_ok:
            classification = "SUCCESS"
            decision = "CHILD_CONFIRMED_ON_HOLDOUT_AGAINST_PARENT"
        elif eligibility.get("eligible") is True and every_symbol_positive:
            # Higher return bought with disproportionate drawdown or more
            # losing windows is not an improvement.
            classification = "FAILED_SUCCESS_CRITERIA"
            decision = "CHILD_NOT_BETTER_RISK_ADJUSTED"
        else:
            classification = "FAILED_SUCCESS_CRITERIA"
            decision = "CHILD_DID_NOT_CONFIRM_ON_HOLDOUT"

    regime_paired_deltas = {
        regime: {
            "paired_windows": len(values),
            "mean_child_minus_parent_return_pct": str(
                sum(values, Decimal("0")) / Decimal(len(values))
            ),
        }
        for regime, values in sorted(regime_rows.items())
        if values
    }
    core = {
        "comparison_version": PARAMETER_COMPARISON_VERSION,
        "comparison_policy_version": PARAMETER_COMPARISON_POLICY_VERSION,
        "plan_fingerprint": plan["plan_fingerprint"],
        "selection_fingerprint": selection.get("selection_fingerprint"),
        "selected_variant_key": key or None,
        "child_genome_fingerprint": (
            variant["genome_fingerprint"] if variant else None
        ),
        "child_strategy_version": (
            variant["strategy_version"] if variant else None
        ),
        "mutation": deepcopy(variant["mutation"]) if variant else None,
        "classification": classification,
        "decision": decision,
        "holdout_per_symbol": per_symbol,
        "holdout_child_challenger_gate": eligibility,
        "holdout_economic_risk_check": economic_risk,
        "regime_paired_deltas": regime_paired_deltas,
        "integrity_reasons": sorted(set(integrity)),
        "selection_trial_count": int(selection.get("selection_trial_count") or 0),
    }
    return {
        **core,
        "comparison_fingerprint": canonical_fingerprint(core),
        "next_stage": (
            "evidence_policy" if classification == "SUCCESS" else "stop"
        ),
        "authority": _authority(),
        "warnings": [
            "SUCCESS is historical research evidence only. It does not "
            "create a Strategy Version or Challenger by itself and never "
            "grants PAPER or LIVE authority.",
            "Discovery selection never sees the holdout half.",
        ],
    }


def build_validation_summary(
    *,
    plan: dict[str, Any],
    comparison: dict[str, Any],
    discovery: dict[str, dict[str, Any]],
    holdout: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    key = str(comparison.get("selected_variant_key") or "")
    success = comparison.get("classification") == "SUCCESS"
    return {
        "validation_version": PARAMETER_VALIDATION_VERSION,
        "final_status": "validated" if success else "rejected",
        "classification": comparison.get("classification"),
        "decision": comparison.get("decision"),
        "strategy_version": comparison.get("child_strategy_version"),
        "challenger_eligibility": comparison.get(
            "holdout_child_challenger_gate"
        )
        or {"eligible": False, "reason": "no_child_selected", "checks": {}},
        "per_symbol": (
            {
                symbol: {"walk_forward": holdout[symbol][key]["summary"]}
                for symbol in plan["symbols"]
                if key and key in holdout.get(symbol, {})
            }
            if key
            else {}
        ),
        "discovery_per_symbol": (
            {
                symbol: {"walk_forward": discovery[symbol][key]["summary"]}
                for symbol in plan["symbols"]
                if key and key in discovery.get(symbol, {})
            }
            if key
            else {}
        ),
        "comparison_fingerprint": comparison.get("comparison_fingerprint"),
        "plan_fingerprint": plan["plan_fingerprint"],
        "paper_promotion_allowed": False,
        "live_authority": False,
    }


async def connect_evidence_policy(
    *,
    plan: dict[str, Any],
    comparison: dict[str, Any],
    discovery: dict[str, dict[str, Any]],
    holdout: dict[str, dict[str, Any]],
    research_results_repository: Any,
    learning_repository: Any,
    evidence_repository: Any,
) -> dict[str, Any]:
    """Feed the selected child's experiments into canonical Evidence Policy.

    Uses the existing Historical Validation Adapter (idempotent per
    experiment) and Evidence Policy v1 (idempotent per evidence set). The
    primary analysis is the holdout run of the first symbol; the discovery
    half is non-overlapping same-symbol replication and the other symbols
    are cross-symbol confirmation. No threshold is changed or bypassed.
    """

    key = str(comparison.get("selected_variant_key") or "")
    analyses: dict[str, dict[str, str]] = {}
    try:
        for symbol in plan["symbols"]:
            for stage, results in (("holdout", holdout), ("discovery", discovery)):
                experiment_id = results[symbol][key].get("experiment_id")
                if not experiment_id:
                    raise AutonomousParameterEvolutionBlocked(
                        f"{stage} {symbol} child experiment has no id"
                    )
                adapted = await run_historical_validation_adapter(
                    experiment_id=UUID(str(experiment_id)),
                    research_repository=research_results_repository,
                    learning_repository=learning_repository,
                )
                analyses.setdefault(symbol, {})[stage] = str(
                    adapted["run_id"]
                )
        primary_symbol = plan["symbols"][0]
        primary = analyses[primary_symbol]["holdout"]
        result = await evaluate_learning_evidence_policy(
            learning_analysis_run_id=UUID(primary),
            learning_repository=learning_repository,
        )
        evaluation_id, created = await evidence_repository.save_evaluation(
            result=result
        )
    except Exception as exc:
        return {
            "status": "UNAVAILABLE",
            "error": f"{type(exc).__name__}: {str(exc)[:500]}",
            "analysis_run_ids": analyses,
            "lineage": plan["lineage"],
            "strategy_version": comparison.get("child_strategy_version"),
        }
    return {
        "status": str(result.get("status") or ""),
        "evaluation_id": str(evaluation_id),
        "created": bool(created),
        "evidence_policy_version": result.get("evidence_policy_version"),
        "evidence_set_fingerprint": result.get("evidence_set_fingerprint"),
        "primary_analysis_run_id": primary,
        "analysis_run_ids": analyses,
        "lineage": result.get("lineage"),
        "strategy_version": result.get("strategy_version"),
    }


async def run_parameter_evolution(
    *,
    evolution_run: dict[str, Any],
    settings: Settings,
    worker_id: str,
    evolution_repository: Any,
    candidate_repository: Any,
    research_results_repository: Any,
    learning_repository: Any,
    evidence_repository: Any,
    executor: Callable[..., Awaitable[dict[str, Any]]] = execute_walk_forward,
) -> dict[str, Any]:
    run_id = UUID(str(evolution_run["id"]))
    lease_minutes = int(settings.research_worker_lease_minutes)
    candidate_id = evolution_run.get("source_candidate_id")
    if not candidate_id:
        raise AutonomousParameterEvolutionBlocked(
            "Parameter evolution run has no source candidate"
        )
    candidate = await candidate_repository.get_candidate(
        candidate_id=UUID(str(candidate_id))
    )
    if candidate is None:
        raise AutonomousParameterEvolutionBlocked(
            "Parameter evolution candidate disappeared"
        )
    block = _autonomous_block(candidate)
    if str(block.get("hypothesis_identity_fingerprint") or "") != str(
        evolution_run.get("hypothesis_identity_fingerprint") or ""
    ):
        raise AutonomousParameterEvolutionBlocked(
            "Queued hypothesis identity does not match the candidate"
        )

    plan = build_parameter_evolution_plan(
        candidate=candidate,
        settings=settings,
        evolution_run_id=str(run_id),
    )
    await evolution_repository.save_artifact(
        run_id=run_id,
        worker_id=worker_id,
        stage="p1_plan",
        artifact_key="p1_plan",
        artifact=plan,
        lease_minutes=lease_minutes,
    )
    if plan.get("research_budget"):
        # Read-only, fail-closed audit before running any costly discovery or
        # holdout replay. Natural missing no-trade 1m rows are permitted only
        # when conservation against Kraken 5m is independently established.
        integrity = await run_loss_history_preflight(
            plan=plan,
            database_url=settings.database_url,
        )
        await evolution_repository.save_artifact(
            run_id=run_id,
            worker_id=worker_id,
            stage="p1_historical_integrity",
            artifact_key="p1_historical_integrity",
            artifact=integrity,
            lease_minutes=lease_minutes,
        )
        if integrity["status"] != "ready":
            raise AutonomousParameterEvolutionBlocked(
                "loss_only_historical_integrity_blocked: "
                + ", ".join(integrity.get("blockers") or ["unknown"])
            )
    if str(candidate.get("status") or "") == "draft":
        await candidate_repository.update_candidate_status(
            candidate_id=UUID(str(candidate["id"])),
            status="walk_forward",
        )

    # P2 discovery: symbols sequential (walk-forward worker cap is global).
    discovery: dict[str, dict[str, Any]] = {}
    for symbol in plan["symbols"]:
        discovery[symbol] = {
            BASELINE_VARIANT_KEY: await _run_experiment(
                plan=plan,
                stage="discovery",
                symbol=symbol,
                variant=None,
                selection_trial_count=1,
                settings=settings,
                research_results_repository=research_results_repository,
                executor=executor,
            )
        }
        for variant in plan["variants"]:
            discovery[symbol][variant["variant_key"]] = await _run_experiment(
                plan=plan,
                stage="discovery",
                symbol=symbol,
                variant=variant,
                selection_trial_count=plan["selection_trial_count"],
                settings=settings,
                research_results_repository=research_results_repository,
                executor=executor,
            )
    await evolution_repository.save_artifact(
        run_id=run_id,
        worker_id=worker_id,
        stage="p2_discovery",
        artifact_key="p2_discovery",
        artifact={"plan_fingerprint": plan["plan_fingerprint"], "results": discovery},
        lease_minutes=lease_minutes,
    )

    selection = select_discovery_winner(
        plan=plan,
        discovery=discovery,
        settings=settings,
    )
    await evolution_repository.save_artifact(
        run_id=run_id,
        worker_id=worker_id,
        stage="p3_selection",
        artifact_key="p3_selection",
        artifact=selection,
        lease_minutes=lease_minutes,
    )

    holdout: dict[str, dict[str, Any]] = {}
    selected_key = selection.get("selected_variant_key")
    if selected_key:
        selected = next(
            item
            for item in plan["variants"]
            if item["variant_key"] == selected_key
        )
        for symbol in plan["symbols"]:
            holdout[symbol] = {
                BASELINE_VARIANT_KEY: await _run_experiment(
                    plan=plan,
                    stage="holdout",
                    symbol=symbol,
                    variant=None,
                    selection_trial_count=1,
                    settings=settings,
                    research_results_repository=research_results_repository,
                    executor=executor,
                ),
                selected_key: await _run_experiment(
                    plan=plan,
                    stage="holdout",
                    symbol=symbol,
                    variant=selected,
                    selection_trial_count=1,
                    settings=settings,
                    research_results_repository=research_results_repository,
                    executor=executor,
                ),
            }
        await evolution_repository.save_artifact(
            run_id=run_id,
            worker_id=worker_id,
            stage="p4_holdout",
            artifact_key="p4_holdout",
            artifact={
                "plan_fingerprint": plan["plan_fingerprint"],
                "selected_variant_key": selected_key,
                "results": holdout,
            },
            lease_minutes=lease_minutes,
        )

    comparison = compare_holdout(
        plan=plan,
        selection=selection,
        discovery=discovery,
        holdout=holdout,
        settings=settings,
    )
    await evolution_repository.save_artifact(
        run_id=run_id,
        worker_id=worker_id,
        stage="p5_comparison",
        artifact_key="p5_comparison",
        artifact=comparison,
        lease_minutes=lease_minutes,
    )

    evidence: dict[str, Any] | None = None
    if comparison["classification"] == "SUCCESS":
        evidence = await connect_evidence_policy(
            plan=plan,
            comparison=comparison,
            discovery=discovery,
            holdout=holdout,
            research_results_repository=research_results_repository,
            learning_repository=learning_repository,
            evidence_repository=evidence_repository,
        )
        await evolution_repository.save_artifact(
            run_id=run_id,
            worker_id=worker_id,
            stage="p6_evidence_policy",
            artifact_key="p6_evidence_policy",
            artifact=evidence,
            lease_minutes=lease_minutes,
        )

    summary = build_validation_summary(
        plan=plan,
        comparison=comparison,
        discovery=discovery,
        holdout=holdout,
    )
    await candidate_repository.update_candidate_status(
        candidate_id=UUID(str(candidate["id"])),
        status=(
            "validated"
            if comparison["classification"] == "SUCCESS"
            else "rejected"
        ),
        validation_summary=summary,
    )
    await evolution_repository.complete(
        run_id=run_id,
        worker_id=worker_id,
        projection_run_id=None,
    )
    return {
        "evolution_run_id": str(run_id),
        "classification": comparison["classification"],
        "comparison": comparison,
        "evidence_policy": evidence,
        "authority": _authority(),
    }


__all__ = [
    "ECONOMIC_RISK_POLICY_VERSION",
    "economic_risk_check",
    "AutonomousParameterEvolutionBlocked",
    "BASELINE_VARIANT_KEY",
    "PARAMETER_COMPARISON_VERSION",
    "PARAMETER_PROTOCOL_VERSION",
    "PARAMETER_VALIDATION_VERSION",
    "build_experiment_plan",
    "build_parameter_evolution_plan",
    "build_validation_summary",
    "changed_leaf_paths",
    "compare_holdout",
    "connect_evidence_policy",
    "numeric_sweep_values",
    "run_parameter_evolution",
    "select_discovery_winner",
    "variant_strategy_version",
]
