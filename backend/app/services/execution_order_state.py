from __future__ import annotations


ORDER_STATUSES = frozenset(
    {
        "submitted",
        "partially_filled",
        "filled",
        "cancelled",
        "rejected",
    }
)

TERMINAL_ORDER_STATUSES = frozenset(
    {
        "filled",
        "cancelled",
        "rejected",
    }
)

_ALLOWED_TRANSITIONS = {
    "submitted": frozenset(
        {
            "partially_filled",
            "filled",
            "cancelled",
            "rejected",
        }
    ),
    "partially_filled": frozenset(
        {
            "filled",
            "cancelled",
        }
    ),
    "filled": frozenset(),
    "cancelled": frozenset(),
    "rejected": frozenset(),
}


class ExecutionOrderStateError(ValueError):
    pass


def validate_execution_order_status_transition(
    current_status: str,
    next_status: str,
) -> None:
    current = str(current_status).strip().lower()
    new = str(next_status).strip().lower()

    if current not in ORDER_STATUSES:
        raise ExecutionOrderStateError(
            f"Unknown current execution order status: {current or '<empty>'}"
        )
    if new not in ORDER_STATUSES:
        raise ExecutionOrderStateError(
            f"Unknown next execution order status: {new or '<empty>'}"
        )

    # Repeated exchange notifications are harmless. External event identity
    # remains responsible for deduplicating the append-only event itself.
    if current == new:
        return

    if new not in _ALLOWED_TRANSITIONS[current]:
        raise ExecutionOrderStateError(
            "Invalid execution order status transition: "
            f"{current} -> {new}"
        )


__all__ = [
    "ExecutionOrderStateError",
    "ORDER_STATUSES",
    "TERMINAL_ORDER_STATUSES",
    "validate_execution_order_status_transition",
]
