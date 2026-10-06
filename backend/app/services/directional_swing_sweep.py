from __future__ import annotations

from copy import deepcopy
from decimal import Decimal
from typing import Any, Iterable


ECONOMIC_ROOM_SWEEP_VERSION = "economic-room-sweep-v1"


def _d(value: Any) -> Decimal:
    return Decimal(str(value))


def normalize_economic_room_targets(
    values: Iterable[Decimal],
) -> list[Decimal]:
    targets = sorted(set(_d(value) for value in values))
    if not targets:
        raise ValueError(
            "At least one economic-room target is required"
        )
    if any(value <= 0 for value in targets):
        raise ValueError(
            "Economic-room targets must be positive"
        )
    return targets


def build_economic_room_sweep_profiles(
    *,
    base_profile: dict[str, Any],
    targets: Iterable[Decimal],
    friction_reference_pct: Decimal,
) -> list[dict[str, Any]]:
    friction = _d(friction_reference_pct)
    if friction < 0:
        raise ValueError(
            "friction_reference_pct must be non-negative"
        )

    base_net_profit = _d(
        base_profile["minimum_net_profit_pct"]
    )
    variants: list[dict[str, Any]] = []

    for target in normalize_economic_room_targets(targets):
        if target <= friction:
            raise ValueError(
                "Economic-room target must exceed modeled "
                "round-trip friction"
            )

        profile = deepcopy(base_profile)
        derived_net_profit = min(
            base_net_profit,
            max(Decimal("0"), target - friction),
        )
        profile["minimum_gross_room_pct"] = str(target)
        profile["minimum_net_profit_pct"] = str(
            derived_net_profit
        )
        variants.append(
            {
                "sweep_version": ECONOMIC_ROOM_SWEEP_VERSION,
                "economic_room_target_pct": str(target),
                "friction_reference_pct": str(friction),
                "minimum_net_profit_pct": str(
                    derived_net_profit
                ),
                "profile": profile,
            }
        )

    return variants
