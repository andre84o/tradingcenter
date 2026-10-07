from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any


DEFAULT_MUTATION_RATE = Decimal("0.05")


@dataclass(frozen=True)
class StrategyParameterSpec:
    name: str
    hard_min: Decimal
    hard_max: Decimal
    mutation_fraction: Decimal | None = DEFAULT_MUTATION_RATE
    optimizable: bool = False
    optimization_step: Decimal | None = None
    opposite_direction_steps: int = 1
    observed_direction_steps: int = 3
    basis: str = "strategy-parameter-registry-v1"

    def mutation_bounds(self) -> tuple[Decimal, Decimal]:
        return self.hard_min, self.hard_max

    def sweep_policy(self) -> dict[str, Any] | None:
        if not self.optimizable:
            return None
        payload: dict[str, Any] = {
            "hard_min": self.hard_min,
            "hard_max": self.hard_max,
            "opposite_direction_steps": self.opposite_direction_steps,
            "observed_direction_steps": self.observed_direction_steps,
            "basis": self.basis,
        }
        if self.optimization_step is not None:
            payload["step_size"] = self.optimization_step
        elif self.mutation_fraction is not None:
            payload["step_fraction"] = self.mutation_fraction
        else:
            return None
        return payload


STRATEGY_PARAMETER_SPECS: dict[str, StrategyParameterSpec] = {
    "entry_threshold": StrategyParameterSpec(
        name="entry_threshold",
        hard_min=Decimal("0.05"),
        hard_max=Decimal("0.95"),
        optimizable=True,
        basis="lifecycle-default-mutation-v1",
    ),
    "exit_threshold": StrategyParameterSpec(
        name="exit_threshold",
        hard_min=Decimal("0.05"),
        hard_max=Decimal("0.95"),
    ),
    "min_confidence": StrategyParameterSpec(
        name="min_confidence",
        hard_min=Decimal("0.05"),
        hard_max=Decimal("0.95"),
        optimizable=True,
        basis="lifecycle-default-mutation-v1",
    ),
    "risk_per_trade_pct": StrategyParameterSpec(
        name="risk_per_trade_pct",
        hard_min=Decimal("0.001"),
        hard_max=Decimal("0.05"),
    ),
    "entry_cash_pct": StrategyParameterSpec(
        name="entry_cash_pct",
        hard_min=Decimal("0.05"),
        hard_max=Decimal("0.10"),
    ),
    "max_position_pct": StrategyParameterSpec(
        name="max_position_pct",
        hard_min=Decimal("0.05"),
        hard_max=Decimal("0.75"),
    ),
    "stop_loss_pct": StrategyParameterSpec(
        name="stop_loss_pct",
        hard_min=Decimal("0.005"),
        hard_max=Decimal("0.15"),
    ),
    "take_profit_rr": StrategyParameterSpec(
        name="take_profit_rr",
        hard_min=Decimal("1.0"),
        hard_max=Decimal("5.0"),
    ),
    "max_drawdown_pct": StrategyParameterSpec(
        name="max_drawdown_pct",
        hard_min=Decimal("0.05"),
        hard_max=Decimal("0.50"),
    ),
    "cooldown_minutes": StrategyParameterSpec(
        name="cooldown_minutes",
        hard_min=Decimal("5"),
        hard_max=Decimal("240"),
    ),
    "weights.*": StrategyParameterSpec(
        name="weights.*",
        hard_min=Decimal("0.10"),
        hard_max=Decimal("3.00"),
    ),
    "timeframe_weights.*": StrategyParameterSpec(
        name="timeframe_weights.*",
        hard_min=Decimal("0.01"),
        hard_max=Decimal("1.00"),
    ),
    "trend_pullback.min_support_strength": StrategyParameterSpec(
        name="trend_pullback.min_support_strength",
        hard_min=Decimal("0"),
        hard_max=Decimal("100"),
        mutation_fraction=None,
        optimizable=True,
        optimization_step=Decimal("5"),
        basis="trend-pullback-policy-v1",
    ),
}


LIFECYCLE_MUTATION_PARAMETERS: tuple[str, ...] = (
    "entry_threshold",
    "exit_threshold",
    "min_confidence",
    "risk_per_trade_pct",
    "entry_cash_pct",
    "max_position_pct",
    "stop_loss_pct",
    "take_profit_rr",
    "max_drawdown_pct",
)


def strategy_parameter_spec(
    name: str,
) -> StrategyParameterSpec | None:
    return STRATEGY_PARAMETER_SPECS.get(str(name).strip())


def require_strategy_parameter_spec(
    name: str,
) -> StrategyParameterSpec:
    spec = strategy_parameter_spec(name)
    if spec is None:
        raise KeyError(f"Unknown strategy parameter: {name}")
    return spec


def parameter_sweep_policy(
    name: str,
) -> dict[str, Any] | None:
    spec = strategy_parameter_spec(name)
    return spec.sweep_policy() if spec is not None else None


__all__ = [
    "DEFAULT_MUTATION_RATE",
    "LIFECYCLE_MUTATION_PARAMETERS",
    "STRATEGY_PARAMETER_SPECS",
    "StrategyParameterSpec",
    "parameter_sweep_policy",
    "require_strategy_parameter_spec",
    "strategy_parameter_spec",
]
