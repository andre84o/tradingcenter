from __future__ import annotations

from copy import deepcopy
from datetime import datetime, time, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from typing import Any
from uuid import UUID

from app.config import Settings
from app.services.post_trade_parameter_policy import (
    decimal_parameter_value,
    parameter_sweep_policy,
)
from app.services.strategy_baseline import get_strategy_baseline
from app.services.walk_forward_runner import (
    build_walk_forward_execution_protocol,
)


EXPERIMENT_POLICY_VERSION = "post-trade-parameter-sweep-v2"
GENERATION_MODE = "deterministic"
BENCHMARK_INTERVAL_MINUTES = 240
BENCHMARK_SMA_LOOKBACK = 20
STRUCTURE_CACHE_MODE = "require"


class PostTradeExperimentPolicyError(RuntimeError):
    pass


def _decimal(value: Any) -> Decimal:
    if value is None or isinstance(value, bool):
        raise PostTradeExperimentPolicyError(
            f"Expected finite numeric value, got {value!r}"
        )
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise PostTradeExperimentPolicyError(
            f"Expected finite numeric value, got {value!r}"
        ) from exc
    if not parsed.is_finite():
        raise PostTradeExperimentPolicyError(
            f"Expected finite numeric value, got {value!r}"
        )
    return parsed


def _number_string(value: Any) -> str:
    parsed = _decimal(value)
    if parsed == 0:
        return "0"
    normalized = parsed.normalize()
    rendered = format(normalized, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered or "0"


def _utc_iso(value: Any) -> str:
    if isinstance(value, datetime):
        parsed = value
    else:
        raw = str(value).strip()
        try:
            if len(raw) == 10:
                parsed = datetime.combine(
                    datetime.fromisoformat(raw).date(),
                    time.min,
                    tzinfo=timezone.utc,
                )
            else:
                parsed = datetime.fromisoformat(
                    raw.replace("Z", "+00:00")
                )
        except ValueError as exc:
            raise PostTradeExperimentPolicyError(
                f"Invalid timestamp: {value!r}"
            ) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    parsed = parsed.astimezone(timezone.utc)
    return parsed.isoformat(timespec="seconds")


def _normalize_symbol(value: Any) -> str:
    symbol = str(value or "").strip().upper()
    if not symbol or "/" not in symbol:
        raise PostTradeExperimentPolicyError(
            "Experiment symbol must use normalized BASE/QUOTE form"
        )
    base, quote = symbol.split("/", 1)
    if not base or not quote:
        raise PostTradeExperimentPolicyError(
            "Experiment symbol must use normalized BASE/QUOTE form"
        )
    return f"{base}/{quote}"


def _canonical_value(value: Any) -> Any:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return _utc_iso(value)
    if isinstance(value, (int, float, Decimal)):
        return _number_string(value)
    if isinstance(value, dict):
        return {
            str(key): _canonical_value(item)
            for key, item in sorted(
                value.items(),
                key=lambda pair: str(pair[0]),
            )
        }
    if isinstance(value, (list, tuple)):
        return [_canonical_value(item) for item in value]
    return str(value)


def canonical_json_bytes(payload: dict[str, Any]) -> bytes:
    normalized = _canonical_value(payload)
    return json.dumps(
        normalized,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def fingerprint_payload(payload: dict[str, Any]) -> str:
    return sha256(canonical_json_bytes(payload)).hexdigest()


def _get_path(payload: dict[str, Any], path: str) -> Any:
    current: Any = payload
    for key in path.split("."):
        if not isinstance(current, dict) or key not in current:
            raise PostTradeExperimentPolicyError(
                f"Baseline genome is missing parameter {path}"
            )
        current = current[key]
    return current


def _set_path(
    payload: dict[str, Any],
    path: str,
    value: Decimal,
) -> None:
    keys = path.split(".")
    current: Any = payload
    for key in keys[:-1]:
        if not isinstance(current, dict) or key not in current:
            raise PostTradeExperimentPolicyError(
                f"Variant genome is missing parameter {path}"
            )
        current = current[key]
    if not isinstance(current, dict):
        raise PostTradeExperimentPolicyError(
            f"Variant genome cannot set parameter {path}"
        )
    current[keys[-1]] = float(value)


def _sweep_values(
    *,
    baseline: Decimal,
    direction: str,
    parameter: str,
) -> tuple[Decimal, Decimal, list[Decimal], Decimal]:
    policy = parameter_sweep_policy(parameter)
    if policy is None:
        raise PostTradeExperimentPolicyError(
            f"No deterministic experiment policy for parameter={parameter}"
        )
    if direction not in {"higher_in_wins", "lower_in_wins"}:
        raise PostTradeExperimentPolicyError(
            f"Unsupported hypothesis direction={direction or 'missing'}"
        )

    if policy.get("step_size") is not None:
        step = _decimal(policy["step_size"])
    else:
        step_fraction = _decimal(policy.get("step_fraction"))
        step = baseline * step_fraction
    if step <= 0:
        raise PostTradeExperimentPolicyError(
            f"Experiment step must be positive for parameter={parameter}"
        )
    hard_min = _decimal(policy["hard_min"])
    hard_max = _decimal(policy["hard_max"])
    opposite_steps = int(policy["opposite_direction_steps"])
    observed_steps = int(policy["observed_direction_steps"])

    if direction == "higher_in_wins":
        lower = baseline - step * opposite_steps
        upper = baseline + step * observed_steps
    else:
        lower = baseline - step * observed_steps
        upper = baseline + step * opposite_steps

    lower = max(hard_min, lower)
    upper = min(hard_max, upper)
    if lower > baseline or upper < baseline:
        raise PostTradeExperimentPolicyError(
            "Baseline falls outside deterministic experiment range"
        )

    values: list[Decimal] = []
    current = lower
    while current <= upper:
        values.append(current)
        current += step
    if baseline not in values:
        values.append(baseline)
    values = sorted(set(values))
    return lower, upper, values, step


def _validation_protocol(
    *,
    settings: Settings,
    symbol: str,
) -> dict[str, Any]:
    return {
        "symbol": _normalize_symbol(symbol),
        "evaluation_start": _utc_iso(
            settings.research_validation_start_date
        ),
        "evaluation_end": _utc_iso(
            settings.research_validation_end_date
        ),
        "train_days": int(
            settings.research_walk_forward_train_days
        ),
        "test_days": int(
            settings.research_walk_forward_test_days
        ),
        "purge_minutes": int(
            settings.research_walk_forward_purge_minutes
        ),
        "embargo_days": int(
            settings.research_walk_forward_embargo_days
        ),
        "benchmark_interval_minutes": BENCHMARK_INTERVAL_MINUTES,
        "benchmark_sma_lookback": BENCHMARK_SMA_LOOKBACK,
        "structure_cache_mode": STRUCTURE_CACHE_MODE,
    }


def build_post_trade_experiment_plans(
    *,
    candidate: dict[str, Any],
    settings: Settings,
    symbol: str | None = None,
) -> list[dict[str, Any]]:
    if str(candidate.get("origin_type") or "") != "post_trade":
        raise PostTradeExperimentPolicyError(
            "Experiment Policy v1 only accepts post_trade candidates"
        )
    if str(candidate.get("status") or "") != "draft":
        raise PostTradeExperimentPolicyError(
            "Experiment Policy v1 only accepts draft candidates"
        )

    candidate_id = UUID(str(candidate["id"]))
    lineage = str(candidate.get("lineage") or "").strip()
    if not lineage:
        raise PostTradeExperimentPolicyError(
            "Post-trade candidate is missing lineage"
        )

    hypothesis = (
        dict(candidate.get("hypothesis"))
        if isinstance(candidate.get("hypothesis"), dict)
        else {}
    )
    suggested = (
        dict(hypothesis.get("suggested_experiment"))
        if isinstance(hypothesis.get("suggested_experiment"), dict)
        else {}
    )
    parameter = str(suggested.get("parameter") or "").strip()
    direction = str(hypothesis.get("direction") or "").strip()
    if not parameter:
        raise PostTradeExperimentPolicyError(
            "Post-trade candidate has no mapped experiment parameter"
        )

    baseline = get_strategy_baseline(lineage)
    if baseline is None:
        raise PostTradeExperimentPolicyError(
            f"No strategy baseline genome for lineage={lineage}"
        )
    baseline_snapshot = deepcopy(baseline.genome)
    strategy_type = baseline.strategy_type

    baseline_value = decimal_parameter_value(
        baseline_snapshot,
        parameter,
    )
    if baseline_value is None:
        raise PostTradeExperimentPolicyError(
            f"Baseline genome has no numeric parameter {parameter}"
        )
    if parameter_sweep_policy(parameter) is None:
        raise PostTradeExperimentPolicyError(
            f"No deterministic experiment policy for parameter={parameter}"
        )
    baseline_number = _decimal(baseline_value)
    genome_fingerprint = fingerprint_payload(baseline_snapshot)
    lower, upper, sweep, step = _sweep_values(
        baseline=baseline_number,
        direction=direction,
        parameter=parameter,
    )

    evidence = (
        dict(candidate.get("evidence"))
        if isinstance(candidate.get("evidence"), dict)
        else {}
    )
    target_symbol = symbol or evidence.get("symbol")
    protocol = _validation_protocol(
        settings=settings,
        symbol=str(target_symbol or ""),
    )
    execution_protocol = (
        build_walk_forward_execution_protocol(settings)
    )

    sweep_strings = [_number_string(value) for value in sweep]
    baseline_string = _number_string(baseline_number)
    allowed_range = [
        _number_string(lower),
        _number_string(upper),
    ]
    step_size = _number_string(step)
    experiment_mode = (
        "faithful"
        if baseline.source == "seed"
        else "research"
    )

    plans: list[dict[str, Any]] = []
    for value in sweep:
        variant_genome = deepcopy(baseline_snapshot)
        _set_path(variant_genome, parameter, value)
        variant_genome_fingerprint = fingerprint_payload(
            variant_genome
        )

        identity = {
            "candidate_id": str(candidate_id),
            "experiment_policy_version": EXPERIMENT_POLICY_VERSION,
            "genome_fingerprint": genome_fingerprint,
            "variant_genome_fingerprint": (
                variant_genome_fingerprint
            ),
            "parameter": parameter,
            "baseline": baseline_string,
            "sweep": sweep_strings,
            "variant_value": _number_string(value),
            "backtest_mode": experiment_mode,
            "execution_protocol": execution_protocol,
            **protocol,
        }
        experiment_fingerprint = fingerprint_payload(identity)

        config_snapshot = {
            "experiment_policy_version": EXPERIMENT_POLICY_VERSION,
            "source_candidate_id": str(candidate_id),
            "parameter": parameter,
            "baseline": baseline_string,
            "baseline_source": {
                "lineage": lineage,
                "source": baseline.source,
                "strategy_type": strategy_type,
                "genome_fingerprint": genome_fingerprint,
            },
            "baseline_genome_snapshot": baseline_snapshot,
            "variant_value": _number_string(value),
            "variant_genome_fingerprint": (
                variant_genome_fingerprint
            ),
            "genome": variant_genome,
            "allowed_range": allowed_range,
            "step_size": step_size,
            "sweep": sweep_strings,
            "validation_protocol": protocol,
            "backtest_mode": experiment_mode,
            "execution_protocol": execution_protocol,
            "generation_mode": GENERATION_MODE,
            "experiment_identity": identity,
            "experiment_fingerprint": experiment_fingerprint,
        }

        plans.append(
            {
                "candidate_id": candidate_id,
                "name": (
                    f"{lineage} {parameter}="
                    f"{_number_string(value)} "
                    f"{protocol['symbol']}"
                ),
                "experiment_type": "walk_forward",
                "symbol": protocol["symbol"],
                "lineage": lineage,
                "strategy_type": strategy_type,
                "mode": experiment_mode,
                "evaluation_start": datetime.fromisoformat(
                    protocol["evaluation_start"]
                ),
                "evaluation_end": datetime.fromisoformat(
                    protocol["evaluation_end"]
                ),
                "train_days": protocol["train_days"],
                "test_days": protocol["test_days"],
                "purge_minutes": protocol["purge_minutes"],
                "embargo_days": protocol["embargo_days"],
                "benchmark_interval_minutes": (
                    protocol["benchmark_interval_minutes"]
                ),
                "benchmark_sma_lookback": (
                    protocol["benchmark_sma_lookback"]
                ),
                "structure_cache_mode": (
                    protocol["structure_cache_mode"]
                ),
                "strategy_version": lineage,
                "config_snapshot": config_snapshot,
                "experiment_fingerprint": experiment_fingerprint,
                "variant_value": _number_string(value),
            }
        )

    return plans
