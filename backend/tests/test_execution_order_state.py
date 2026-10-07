import pytest

from app.services.execution_order_state import (
    ExecutionOrderStateError,
    validate_execution_order_status_transition,
)


@pytest.mark.parametrize(
    ("current_status", "next_status"),
    [
        ("submitted", "partially_filled"),
        ("submitted", "filled"),
        ("submitted", "cancelled"),
        ("submitted", "rejected"),
        ("partially_filled", "partially_filled"),
        ("partially_filled", "filled"),
        ("partially_filled", "cancelled"),
        ("filled", "filled"),
    ],
)
def test_valid_execution_order_status_transitions(
    current_status: str,
    next_status: str,
) -> None:
    validate_execution_order_status_transition(
        current_status,
        next_status,
    )


@pytest.mark.parametrize(
    ("current_status", "next_status"),
    [
        ("filled", "submitted"),
        ("filled", "partially_filled"),
        ("cancelled", "filled"),
        ("rejected", "submitted"),
        ("partially_filled", "rejected"),
    ],
)
def test_invalid_execution_order_status_transitions_fail_closed(
    current_status: str,
    next_status: str,
) -> None:
    with pytest.raises(
        ExecutionOrderStateError,
        match="Invalid execution order status transition",
    ):
        validate_execution_order_status_transition(
            current_status,
            next_status,
        )
