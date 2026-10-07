from uuid import UUID

import pytest

from app.services.paper_experiments import (
    PaperExperimentError,
    authority_contract,
    build_experiment_definition,
    choose_variant,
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
