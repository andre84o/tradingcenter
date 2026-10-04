import copy
import hashlib
from decimal import Decimal
from typing import Any

DEATH_MULTIPLIER = Decimal("0.25")
CLONE_MULTIPLIER = Decimal("3.00")
DEFAULT_MUTATION_RATE = Decimal("0.05")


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

    ranges = {
        "entry_threshold": (Decimal("0.05"), Decimal("0.95")),
        "exit_threshold": (Decimal("0.05"), Decimal("0.95")),
        "min_confidence": (Decimal("0.05"), Decimal("0.95")),
        "risk_per_trade_pct": (Decimal("0.001"), Decimal("0.05")),
        "entry_cash_pct": (Decimal("0.05"), Decimal("0.10")),
        "max_position_pct": (Decimal("0.05"), Decimal("0.75")),
        "stop_loss_pct": (Decimal("0.005"), Decimal("0.15")),
        "take_profit_rr": (Decimal("1.0"), Decimal("5.0")),
        "max_drawdown_pct": (Decimal("0.05"), Decimal("0.50")),
    }

    for key, (lower, upper) in ranges.items():
        if key in result:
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
                lower=Decimal("0.10"),
                upper=Decimal("3.00"),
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
                        lower=Decimal("0.01"),
                        upper=Decimal("1.00"),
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
        result["cooldown_minutes"] = int(
            max(Decimal("5"), min(Decimal("240"), cooldown_value))
        )

    result["mutation_rate"] = float(mutation_rate)
    result["parent_generation"] = child_generation - 1
    return result
