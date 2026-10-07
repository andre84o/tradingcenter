from decimal import Decimal

from app.services.lifecycle import mutate_genome
from app.services.post_trade_parameter_policy import parameter_sweep_policy
from app.services.strategy_parameter_registry import (
    DEFAULT_MUTATION_RATE,
    require_strategy_parameter_spec,
)


def test_lifecycle_and_experiment_share_threshold_bounds() -> None:
    spec = require_strategy_parameter_spec("entry_threshold")
    policy = parameter_sweep_policy("entry_threshold")

    assert policy is not None
    assert policy["hard_min"] == spec.hard_min == Decimal("0.05")
    assert policy["hard_max"] == spec.hard_max == Decimal("0.95")
    assert (
        policy["step_fraction"]
        == spec.mutation_fraction
        == DEFAULT_MUTATION_RATE
    )


def test_mutation_uses_registry_entry_cash_bounds() -> None:
    spec = require_strategy_parameter_spec("entry_cash_pct")
    mutated = mutate_genome(
        {"entry_cash_pct": 0.10},
        parent_id="registry-parent",
        child_generation=1,
        mutation_rate=Decimal("0.50"),
    )

    value = Decimal(str(mutated["entry_cash_pct"]))
    assert spec.hard_min <= value <= spec.hard_max


def test_trend_pullback_sweep_uses_registry_step() -> None:
    spec = require_strategy_parameter_spec(
        "trend_pullback.min_support_strength"
    )
    policy = parameter_sweep_policy(
        "trend_pullback.min_support_strength"
    )

    assert policy is not None
    assert policy["step_size"] == spec.optimization_step == Decimal("5")
    assert policy["hard_min"] == spec.hard_min == Decimal("0")
    assert policy["hard_max"] == spec.hard_max == Decimal("100")
