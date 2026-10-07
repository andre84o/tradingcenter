from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

import pytest

from app.domain.models import TradeAction
from app.services.risk import RiskContext, evaluate_risk

from app.services.paper_experiments import (
    PaperExperimentError,
    authority_contract,
    build_experiment_definition,
    build_runtime_sizing_overlay,
    choose_variant,
    normalize_runtime_variants,
    validate_event_transition,
)


EXPERIMENT_ID = UUID("11111111-1111-4111-8111-111111111111")
AGENT_ID = UUID("22222222-2222-4222-8222-222222222222")


def _definition():
    return build_experiment_definition(
        experiment_key="entry-cash-pct-v1",
        name="Entry cash percentage v1",
        hypothesis="Treatment changes sizing economics.",
        assignment_salt="frozen-salt-v1",
        variants=[
            {
                "key": "treatment",
                "weight": 1,
                "parameters": {"entry_cash_pct": "0.10"},
            },
            {
                "key": "control",
                "weight": 1,
                "parameters": {"entry_cash_pct": "0.08"},
            },
        ],
        metrics_contract={
            "primary": "economic_pnl_after_entry_ai_cost_usd",
            "secondary": [
                "net_return_pct",
                "mfe_pct",
                "mae_pct",
            ],
        },
    )


def test_definition_is_canonical_and_has_zero_authority() -> None:
    first = _definition()
    second = build_experiment_definition(
        experiment_key="entry-cash-pct-v1",
        name="Entry cash percentage v1",
        hypothesis="Treatment changes sizing economics.",
        assignment_salt="frozen-salt-v1",
        variants=[
            {
                "key": "control",
                "weight": "1.0",
                "parameters": {"entry_cash_pct": "0.08"},
            },
            {
                "key": "treatment",
                "weight": "1.00",
                "parameters": {"entry_cash_pct": "0.10"},
            },
        ],
        metrics_contract={
            "primary": "economic_pnl_after_entry_ai_cost_usd",
            "secondary": [
                "net_return_pct",
                "mfe_pct",
                "mae_pct",
            ],
        },
    )

    assert first["definition_fingerprint"] == second["definition_fingerprint"]
    assert first["authority"] == authority_contract()
    assert not any(first["authority"].values())


def test_assignment_is_stable_for_same_agent() -> None:
    definition = _definition()
    first = choose_variant(
        experiment_id=EXPERIMENT_ID,
        definition_fingerprint=definition["definition_fingerprint"],
        assignment_salt=definition["assignment_salt"],
        agent_id=AGENT_ID,
        variants=definition["variants"],
    )
    second = choose_variant(
        experiment_id=EXPERIMENT_ID,
        definition_fingerprint=definition["definition_fingerprint"],
        assignment_salt=definition["assignment_salt"],
        agent_id=AGENT_ID,
        variants=list(reversed(definition["variants"])),
    )

    assert first == second
    assert first[0] in {"control", "treatment"}
    assert len(first[1]) == 64


def test_invalid_transition_fails_closed() -> None:
    with pytest.raises(PaperExperimentError):
        validate_event_transition(
            current_event="completed",
            next_event="started",
        )


def test_single_variant_is_rejected() -> None:
    with pytest.raises(PaperExperimentError):
        build_experiment_definition(
            experiment_key="bad",
            name="Bad",
            hypothesis="Not a comparison",
            assignment_salt="salt",
            variants=[{"key": "control", "weight": 1}],
        )


def test_variant_parameter_change_changes_definition_fingerprint() -> None:
    first = _definition()
    changed = build_experiment_definition(
        experiment_key="entry-cash-pct-v1",
        name="Entry cash percentage v1",
        hypothesis="Treatment changes sizing economics.",
        assignment_salt="frozen-salt-v1",
        variants=[
            {
                "key": "control",
                "weight": 1,
                "parameters": {"entry_cash_pct": "0.08"},
            },
            {
                "key": "treatment",
                "weight": 1,
                "parameters": {"entry_cash_pct": "0.09"},
            },
        ],
        metrics_contract={
            "primary": "economic_pnl_after_entry_ai_cost_usd",
            "secondary": [
                "net_return_pct",
                "mfe_pct",
                "mae_pct",
            ],
        },
    )

    assert (
        first["definition_fingerprint"]
        != changed["definition_fingerprint"]
    )
    treatment = next(
        item
        for item in first["variants"]
        if item["key"] == "treatment"
    )
    assert treatment["parameters"]["entry_cash_pct"] == "0.10"


def test_variant_parameters_must_be_object() -> None:
    with pytest.raises(PaperExperimentError):
        build_experiment_definition(
            experiment_key="invalid-parameters",
            name="Invalid parameters",
            hypothesis="Reject malformed variant metadata.",
            assignment_salt="frozen-salt-v1",
            variants=[
                {
                    "key": "control",
                    "weight": 1,
                    "parameters": [],
                },
                {"key": "treatment", "weight": 1},
            ],
        )



def _runtime_assignment(
    *,
    variant_key: str,
) -> dict:
    definition = _definition()
    return {
        "assignment_id": (
            "33333333-3333-4333-8333-333333333333"
        ),
        "experiment_id": str(EXPERIMENT_ID),
        "variant_key": variant_key,
        "definition_fingerprint": (
            definition["definition_fingerprint"]
        ),
        "variants": definition["variants"],
    }


def _risk_context(genome: dict) -> RiskContext:
    return RiskContext(
        agent_status="active",
        net_equity_usd=Decimal("100"),
        peak_net_equity_usd=Decimal("100"),
        cash_balance_usd=Decimal("100"),
        position_quantity=Decimal("0"),
        market_price_usd=Decimal("100"),
        last_trade_at=None,
        genome=genome,
        event_risk=Decimal("0"),
        critic_risk_level="low",
        critic_block_entry=False,
        critic_high_risk_size_multiplier=Decimal("0.5"),
        market_reference_age_seconds=Decimal("1"),
        entry_market_reference_max_age_seconds=Decimal("10"),
        market_reference_source="kraken_ws_v2",
    )


def test_runtime_variants_require_bounded_distinct_same_keys() -> None:
    normalized = normalize_runtime_variants(
        _definition()["variants"]
    )
    assert {
        item["parameters"]["entry_cash_pct"]
        for item in normalized
    } == {"0.08", "0.1"}

    with pytest.raises(
        PaperExperimentError,
        match="same parameter keys",
    ):
        normalize_runtime_variants(
            [
                {
                    "key": "control",
                    "weight": 1,
                    "parameters": {"entry_cash_pct": "0.08"},
                },
                {
                    "key": "treatment",
                    "weight": 1,
                    "parameters": {
                        "entry_cash_pct": "0.10",
                        "entry_threshold": "0.30",
                    },
                },
            ]
        )

    with pytest.raises(
        PaperExperimentError,
        match="between 0.05 and 0.10",
    ):
        normalize_runtime_variants(
            [
                {
                    "key": "control",
                    "weight": 1,
                    "parameters": {"entry_cash_pct": "0.08"},
                },
                {
                    "key": "treatment",
                    "weight": 1,
                    "parameters": {"entry_cash_pct": "0.20"},
                },
            ]
        )

    with pytest.raises(
        PaperExperimentError,
        match="different runtime parameter values",
    ):
        normalize_runtime_variants(
            [
                {
                    "key": "control",
                    "weight": 1,
                    "parameters": {"entry_cash_pct": "0.08"},
                },
                {
                    "key": "treatment",
                    "weight": 1,
                    "parameters": {"entry_cash_pct": "0.080"},
                },
            ]
        )


def test_control_and_treatment_change_actual_risk_sizing() -> None:
    base_genome = {
        "entry_cash_pct": "0.08",
        "risk_per_trade_pct": "1",
        "max_position_pct": "1",
        "stop_loss_pct": "0.01",
        "take_profit_rr": "2",
        "min_notional_usd": "1",
        "min_confidence": "0",
        "max_event_risk": "1",
        "max_drawdown_pct": "1",
        "cooldown_minutes": 0,
    }

    control = build_runtime_sizing_overlay(
        base_genome=base_genome,
        assignments=[
            _runtime_assignment(variant_key="control")
        ],
    )
    treatment = build_runtime_sizing_overlay(
        base_genome=base_genome,
        assignments=[
            _runtime_assignment(variant_key="treatment")
        ],
    )

    control_risk = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("1"),
        context=_risk_context(control["effective_genome"]),
        fee_bps=Decimal("0"),
        now=datetime(2026, 10, 7, tzinfo=timezone.utc),
    )
    treatment_risk = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("1"),
        context=_risk_context(treatment["effective_genome"]),
        fee_bps=Decimal("0"),
        now=datetime(2026, 10, 7, tzinfo=timezone.utc),
    )

    assert control["status"] == "applied"
    assert treatment["status"] == "applied"
    assert (
        control["effective_genome"]["entry_cash_pct"]
        == "0.08"
    )
    assert (
        treatment["effective_genome"]["entry_cash_pct"]
        == "0.1"
    )
    assert control_risk.approved_notional_usd == Decimal("8")
    assert treatment_risk.approved_notional_usd == Decimal("10")


def test_runtime_overlay_never_changes_champion_genome() -> None:
    base = {"entry_cash_pct": "0.08"}
    result = build_runtime_sizing_overlay(
        base_genome=base,
        assignments=[
            _runtime_assignment(variant_key="treatment")
        ],
        execution_role="champion",
    )

    assert result["status"] == "blocked"
    assert result["effective_genome"] == base
    assert result["applied_assignments"] == []
    assert (
        result["blocked_assignments"][0]["reason"]
        == "champion_strategy_immutable"
    )


def test_overlapping_running_experiments_fail_closed() -> None:
    first = _runtime_assignment(variant_key="control")
    second = {
        **_runtime_assignment(variant_key="treatment"),
        "assignment_id": (
            "44444444-4444-4444-8444-444444444444"
        ),
        "experiment_id": (
            "55555555-5555-4555-8555-555555555555"
        ),
    }
    base = {"entry_cash_pct": "0.07"}

    result = build_runtime_sizing_overlay(
        base_genome=base,
        assignments=[first, second],
    )

    assert result["status"] == "blocked"
    assert result["effective_genome"] == base
    assert result["applied_assignments"] == []
    assert {
        row["reason"]
        for row in result["blocked_assignments"]
    } == {"overlapping_runtime_parameter"}
