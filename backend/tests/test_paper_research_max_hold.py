"""PAPER Champion activation honours research_max_hold_minutes (rule spec).

Decision 2026-10-20: PAPER runs trend-following v3's validated exits. Step
one is the 90-day maximum hold; the ATR entry stop and the chandelier trail
are refused at activation until PAPER executes them.
"""

import importlib.util
from pathlib import Path

import pytest

from app.services.paper_activation import (
    champion_max_holding_minutes,
    paper_runtime_compatibility,
)

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "run_trend_following_candidates.py"
)


def _trend_v3_genome() -> dict:
    spec = importlib.util.spec_from_file_location("tf_candidates", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    (candidate,) = module.build_candidates("trend-following-candidates-v3")
    return candidate["genome"]


def _hold(genome: dict, style: str = "swing") -> int:
    return champion_max_holding_minutes(
        genome=genome,
        trading_style=style,
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )


def _without_atr_fields(genome: dict) -> dict:
    return {
        key: value
        for key, value in genome.items()
        if key not in {"research_entry_risk", "research_exit_policy"}
    }


def test_rule_spec_champion_holds_for_the_validated_90_days():
    assert _hold(_trend_v3_genome()) == 90 * 24 * 60


def test_genomes_without_the_field_keep_the_previous_hold():
    genome = _without_atr_fields(_trend_v3_genome())
    del genome["research_max_hold_minutes"]

    assert _hold(genome) == 4320
    assert _hold(genome, style="day") == 1080
    assert _hold({**genome, "max_holding_minutes": 600}) == 600
    weighted = {"strategy_type": "weighted_signal_v1"}
    assert _hold(weighted) == 4320
    # A weighted genome's research field never reaches PAPER.
    assert _hold({**weighted, "research_max_hold_minutes": 129600}) == 4320


@pytest.mark.parametrize("value", [0, -1, "129600", 129601, True])
def test_invalid_research_hold_fails_closed(value):
    genome = {**_trend_v3_genome(), "research_max_hold_minutes": value}

    with pytest.raises(ValueError, match="research_max_hold_minutes"):
        _hold(genome)
    compatible, reasons = paper_runtime_compatibility(
        genome=genome, strategy_type="research_rule_spec_v1"
    )
    assert compatible is False
    assert "invalid_research_max_hold_minutes" in reasons


def test_atr_exit_fields_are_refused_until_paper_executes_them():
    compatible, reasons = paper_runtime_compatibility(
        genome=_trend_v3_genome(), strategy_type="research_rule_spec_v1"
    )

    assert compatible is False
    assert reasons == [
        "research_entry_risk_not_paper_supported",
        "research_exit_policy_not_paper_supported",
    ]


def test_max_hold_alone_is_paper_compatible():
    compatible, reasons = paper_runtime_compatibility(
        genome=_without_atr_fields(_trend_v3_genome()),
        strategy_type="research_rule_spec_v1",
    )

    assert (compatible, reasons) == (True, [])


def test_research_hold_on_a_weighted_genome_is_refused():
    compatible, reasons = paper_runtime_compatibility(
        genome={
            "strategy_type": "weighted_signal_v1",
            "research_max_hold_minutes": 129600,
        },
        strategy_type="weighted_signal_v1",
    )

    assert compatible is False
    assert reasons == ["research_max_hold_minutes_not_paper_supported"]
