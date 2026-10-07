import copy
import hashlib
from decimal import Decimal
from typing import Any

from app.services.strategy_parameter_registry import (
    DEFAULT_MUTATION_RATE,
    LIFECYCLE_MUTATION_PARAMETERS,
    require_strategy_parameter_spec,
)

DEATH_MULTIPLIER = Decimal("0.50")
CLONE_MULTIPLIER = Decimal("3.00")


def lifecycle_state(
    *,
    birth_capital_usd: Decimal,
    net_equity_usd: Decimal,
) -> str:
    if net_equity_usd <= birth_capital_usd * DEATH_MULTIPLIER:
        return "dead"
    if net_equity_usd >= birth_capital_usd * CLONE_MULTIPLIER:
        return "reproduce"
    return "active"


def _direction(seed: str, key: str) -> Decimal:
    digest = hashlib.sha256(f"{seed}:{key}".encode("utf-8")).digest()
    return Decimal("1") if digest[0] % 2 == 0 else Decimal("-1")


def _mutate_number(
    value: Any,
    *,
    seed: str,
    key: str,
    rate: Decimal,
    lower: Decimal,
    upper: Decimal,
) -> float:
    current = Decimal(str(value))
    mutated = current * (Decimal("1") + _direction(seed, key) * rate)
    mutated = max(lower, min(upper, mutated))
    return float(mutated)


def mutate_genome(
    genome: dict[str, Any],
    *,
    parent_id: str,
    child_generation: int,
    mutation_rate: Decimal = DEFAULT_MUTATION_RATE,
) -> dict[str, Any]:
    result = copy.deepcopy(genome)
    seed = f"{parent_id}:{child_generation}"

    for key in LIFECYCLE_MUTATION_PARAMETERS:
        if key not in result:
            continue
        spec = require_strategy_parameter_spec(key)
        lower, upper = spec.mutation_bounds()
        result[key] = _mutate_number(
            result[key],
            seed=seed,
            key=key,
            rate=mutation_rate,
            lower=lower,
            upper=upper,
        )

    weights = result.get("weights")
    if isinstance(weights, dict):
        for key, value in list(weights.items()):
            weights[key] = _mutate_number(
                value,
                seed=seed,
                key=f"weights.{key}",
                rate=mutation_rate,
                lower=require_strategy_parameter_spec(
                    "weights.*"
                ).hard_min,
                upper=require_strategy_parameter_spec(
                    "weights.*"
                ).hard_max,
            )

    timeframe_weights = result.get("timeframe_weights")
    if isinstance(timeframe_weights, dict) and timeframe_weights:
        total = Decimal("0")
        mutated_weights: dict[str, Decimal] = {}
        for key, value in timeframe_weights.items():
            mutated = Decimal(
                str(
                    _mutate_number(
                        value,
                        seed=seed,
                        key=f"timeframe_weights.{key}",
                        rate=mutation_rate,
                        lower=require_strategy_parameter_spec(
                            "timeframe_weights.*"
                        ).hard_min,
                        upper=require_strategy_parameter_spec(
                            "timeframe_weights.*"
                        ).hard_max,
                    )
                )
            )
            mutated_weights[str(key)] = mutated
            total += mutated

        if total > 0:
            result["timeframe_weights"] = {
                key: float(value / total)
                for key, value in mutated_weights.items()
            }

    cooldown = result.get("cooldown_minutes")
    if cooldown is not None:
        cooldown_value = Decimal(str(cooldown))
        cooldown_value *= (
            Decimal("1")
            + _direction(seed, "cooldown_minutes") * mutation_rate
        )
        cooldown_spec = require_strategy_parameter_spec(
            "cooldown_minutes"
        )
        result["cooldown_minutes"] = int(
            max(
                cooldown_spec.hard_min,
                min(cooldown_spec.hard_max, cooldown_value),
            )
        )

    result["mutation_rate"] = float(mutation_rate)
    result["parent_generation"] = child_generation - 1
    return result
