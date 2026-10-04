from decimal import Decimal

from app.services.lifecycle import lifecycle_state, mutate_genome


def test_lifecycle_state_uses_net_equity_thresholds() -> None:
    assert lifecycle_state(
        birth_capital_usd=Decimal("100"),
        net_equity_usd=Decimal("50"),
    ) == "dead"
    assert lifecycle_state(
        birth_capital_usd=Decimal("100"),
        net_equity_usd=Decimal("299.99"),
    ) == "active"
    assert lifecycle_state(
        birth_capital_usd=Decimal("100"),
        net_equity_usd=Decimal("300"),
    ) == "reproduce"


def test_mutation_is_deterministic_and_bounded() -> None:
    genome = {
        "entry_threshold": 0.30,
        "risk_per_trade_pct": 0.01,
        "entry_cash_pct": 0.08,
        "weights": {"quant": 1.0, "news": 1.0},
        "timeframe_weights": {
            "1": 0.4,
            "5": 0.3,
            "15": 0.2,
            "60": 0.1,
        },
        "cooldown_minutes": 30,
    }

    first = mutate_genome(
        genome,
        parent_id="parent-1",
        child_generation=1,
    )
    second = mutate_genome(
        genome,
        parent_id="parent-1",
        child_generation=1,
    )

    assert first == second
    assert first != genome
    assert 0.05 <= first["entry_threshold"] <= 0.95
    assert 0.001 <= first["risk_per_trade_pct"] <= 0.05
    assert first["entry_cash_pct"] in {0.076, 0.084}
    assert 0.05 <= first["entry_cash_pct"] <= 0.10
    assert abs(sum(first["timeframe_weights"].values()) - 1.0) < 1e-9


def test_mutation_does_not_add_entry_cash_pct_to_legacy_genome() -> None:
    genome = {
        "entry_threshold": 0.30,
        "risk_per_trade_pct": 0.01,
    }

    mutated = mutate_genome(
        genome,
        parent_id="legacy-parent",
        child_generation=1,
    )

    assert "entry_cash_pct" not in mutated
