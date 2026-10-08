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


# Autonomous Strategy Evolution uses an explicit, versioned allow-list on top
# of the canonical hard bounds above. The manual post-trade sweep policy and
# lifecycle mutation are unaffected by this layer.
AUTONOMOUS_PARAMETER_POLICY_VERSION = "autonomous-parameter-registry-v1"
AUTONOMOUS_MAX_SWEEP_VARIANTS = 4

# Capital-risk parameters belong to Risk Guard / sizing policy, not to
# strategy improvement. They can never be autonomously optimized.
AUTONOMOUS_FORBIDDEN_PARAMETERS: frozenset[str] = frozenset(
    {
        "risk_per_trade_pct",
        "entry_cash_pct",
        "max_position_pct",
        "max_drawdown_pct",
    }
)

_COMPONENT_WEIGHT_KEYS = ("quant", "news", "macro", "chief")


@dataclass(frozen=True)
class AutonomousSweepSpec:
    registry_key: str
    step_size: Decimal | None = None
    step_fraction: Decimal | None = None
    opposite_direction_steps: int = 1
    observed_direction_steps: int = 2


AUTONOMOUS_SWEEP_SPECS: dict[str, AutonomousSweepSpec] = {
    "entry_threshold": AutonomousSweepSpec(
        registry_key="entry_threshold",
        step_fraction=DEFAULT_MUTATION_RATE,
        observed_direction_steps=3,
    ),
    "exit_threshold": AutonomousSweepSpec(
        registry_key="exit_threshold",
        step_fraction=DEFAULT_MUTATION_RATE,
        observed_direction_steps=3,
    ),
    "min_confidence": AutonomousSweepSpec(
        registry_key="min_confidence",
        step_fraction=DEFAULT_MUTATION_RATE,
        observed_direction_steps=3,
    ),
    "stop_loss_pct": AutonomousSweepSpec(
        registry_key="stop_loss_pct",
        step_fraction=Decimal("0.10"),
    ),
    "take_profit_rr": AutonomousSweepSpec(
        registry_key="take_profit_rr",
        step_size=Decimal("0.2"),
    ),
    "cooldown_minutes": AutonomousSweepSpec(
        registry_key="cooldown_minutes",
        step_size=Decimal("5"),
    ),
    "weights.*": AutonomousSweepSpec(
        registry_key="weights.*",
        step_size=Decimal("0.10"),
    ),
    "timeframe_weights.*": AutonomousSweepSpec(
        registry_key="timeframe_weights.*",
        step_size=Decimal("0.05"),
    ),
}


def _autonomous_registry_key(name: str) -> str | None:
    normalized = str(name or "").strip()
    if not normalized:
        return None
    if normalized in AUTONOMOUS_FORBIDDEN_PARAMETERS:
        return None
    if normalized.startswith("weights."):
        suffix = normalized.split(".", 1)[1]
        return (
            "weights.*"
            if suffix in _COMPONENT_WEIGHT_KEYS
            else None
        )
    if normalized.startswith("timeframe_weights."):
        suffix = normalized.split(".", 1)[1]
        return (
            "timeframe_weights.*"
            if suffix.isdigit() and int(suffix) > 0
            else None
        )
    if "." in normalized or "*" in normalized:
        return None
    return normalized if normalized in AUTONOMOUS_SWEEP_SPECS else None


def is_autonomous_parameter_allowed(name: str) -> bool:
    return _autonomous_registry_key(name) is not None


def autonomous_sweep_policy(
    name: str,
) -> dict[str, Any] | None:
    """Return the bounded sweep policy for one autonomous parameter.

    Bounds always come from the canonical StrategyParameterSpec. Wildcard
    families resolve only for explicit runtime keys, so an autonomous sweep
    can never create a new component or timeframe key. Risk parameters are
    rejected regardless of any registry entry.
    """

    key = _autonomous_registry_key(name)
    if key is None:
        return None
    sweep = AUTONOMOUS_SWEEP_SPECS[key]
    spec = require_strategy_parameter_spec(sweep.registry_key)
    payload: dict[str, Any] = {
        "parameter": str(name).strip(),
        "registry_key": sweep.registry_key,
        "hard_min": spec.hard_min,
        "hard_max": spec.hard_max,
        "opposite_direction_steps": sweep.opposite_direction_steps,
        "observed_direction_steps": sweep.observed_direction_steps,
        "max_variants": AUTONOMOUS_MAX_SWEEP_VARIANTS,
        "basis": AUTONOMOUS_PARAMETER_POLICY_VERSION,
    }
    if sweep.step_size is not None:
        payload["step_size"] = sweep.step_size
    elif sweep.step_fraction is not None:
        payload["step_fraction"] = sweep.step_fraction
    else:
        return None
    return payload


__all__ = [
    "AUTONOMOUS_FORBIDDEN_PARAMETERS",
    "AUTONOMOUS_MAX_SWEEP_VARIANTS",
    "AUTONOMOUS_PARAMETER_POLICY_VERSION",
    "AUTONOMOUS_SWEEP_SPECS",
    "AutonomousSweepSpec",
    "DEFAULT_MUTATION_RATE",
    "LIFECYCLE_MUTATION_PARAMETERS",
    "STRATEGY_PARAMETER_SPECS",
    "StrategyParameterSpec",
    "autonomous_sweep_policy",
    "is_autonomous_parameter_allowed",
    "parameter_sweep_policy",
    "require_strategy_parameter_spec",
    "strategy_parameter_spec",
]
