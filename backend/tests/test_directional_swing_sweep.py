from decimal import Decimal

import pytest

from app.services.directional_swing_policy import (
    get_directional_swing_profile,
)
from app.services.directional_swing_sweep import (
    ECONOMIC_ROOM_SWEEP_VERSION,
    build_economic_room_sweep_profiles,
)


def test_sweep_keeps_v11_baseline_exact_at_three_percent() -> None:
    base = get_directional_swing_profile("momentum-day")

    variants = build_economic_room_sweep_profiles(
        base_profile=base,
        targets=[Decimal("3.00")],
        friction_reference_pct=Decimal("0.90"),
    )

    assert len(variants) == 1
    assert variants[0]["sweep_version"] == (
        ECONOMIC_ROOM_SWEEP_VERSION
    )
    assert variants[0]["economic_room_target_pct"] == "3.00"
    assert variants[0]["minimum_net_profit_pct"] == "2.00"
    assert variants[0]["profile"] == base


def test_sweep_lowers_net_margin_only_as_needed_for_target() -> None:
    base = get_directional_swing_profile("momentum-day")

    variants = build_economic_room_sweep_profiles(
        base_profile=base,
        targets=[
            Decimal("2.00"),
            Decimal("2.50"),
            Decimal("3.00"),
        ],
        friction_reference_pct=Decimal("0.90"),
    )

    by_target = {
        row["economic_room_target_pct"]: row
        for row in variants
    }

    assert by_target["2.00"]["minimum_net_profit_pct"] == "1.10"
    assert by_target["2.50"]["minimum_net_profit_pct"] == "1.60"
    assert by_target["3.00"]["minimum_net_profit_pct"] == "2.00"

    assert by_target["2.00"]["profile"][
        "minimum_gross_room_pct"
    ] == "2.00"
    assert by_target["2.50"]["profile"][
        "minimum_gross_room_pct"
    ] == "2.50"


def test_sweep_targets_are_sorted_unique_and_above_friction() -> None:
    base = get_directional_swing_profile("momentum-day")

    variants = build_economic_room_sweep_profiles(
        base_profile=base,
        targets=[
            Decimal("2.50"),
            Decimal("2.00"),
            Decimal("2.50"),
        ],
        friction_reference_pct=Decimal("0.90"),
    )
    assert [
        row["economic_room_target_pct"]
        for row in variants
    ] == ["2.00", "2.50"]

    with pytest.raises(ValueError):
        build_economic_room_sweep_profiles(
            base_profile=base,
            targets=[Decimal("0.90")],
            friction_reference_pct=Decimal("0.90"),
        )
