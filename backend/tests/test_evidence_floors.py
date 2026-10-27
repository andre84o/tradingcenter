"""S2b: research gate thresholds are code; settings may only tighten them.

docs/self-improving-system-plan.md, "S2. Stäng sidodörrarna". A looser
value (environment or constructor) refuses to load; a tighter one loads;
the floors equal the defaults and the VPS values verified 2026-10-27.
"""
from decimal import Decimal

import pytest

from app.config import (
    EVIDENCE_MAXIMUMS,
    EVIDENCE_MINIMUMS,
    Settings,
    evidence_floor_violations,
)


def test_defaults_sit_exactly_on_the_floors():
    settings = Settings(_env_file=None)
    for name, floor in EVIDENCE_MINIMUMS.items():
        assert Decimal(str(getattr(settings, name))) == floor, name
    for name, ceiling in EVIDENCE_MAXIMUMS.items():
        assert Decimal(str(getattr(settings, name))) == ceiling, name


@pytest.mark.parametrize("name, looser", [
    ("research_challenger_min_windows", 3),
    ("research_challenger_min_trades", 9),
    ("research_challenger_min_sharpe", "0.49"),
    ("research_challenger_symbol_min_windows", 19),
    ("research_challenger_symbol_min_trades", 49),
    ("research_challenger_max_drawdown_pct", "20.01"),
    ("research_max_volume_participation_pct", "0.11"),
])
def test_a_looser_value_refuses_to_load(name, looser):
    with pytest.raises(ValueError, match="may only be tightened"):
        Settings(_env_file=None, **{name: looser})


def test_a_looser_value_from_the_environment_refuses_to_load(monkeypatch):
    monkeypatch.setenv("RESEARCH_CHALLENGER_MIN_TRADES", "5")
    with pytest.raises(ValueError, match="RESEARCH_CHALLENGER_MIN_TRADES=5 is below the floor 10"):
        Settings(_env_file=None)


def test_tighter_values_load():
    settings = Settings(
        _env_file=None,
        research_challenger_min_windows=8,
        research_challenger_min_trades=30,
        research_challenger_min_sharpe="0.8",
        research_challenger_max_drawdown_pct="15",
        research_max_volume_participation_pct="0.05",
    )
    assert settings.research_challenger_min_windows == 8
    assert evidence_floor_violations({"research_challenger_min_windows": 8}) == []


def test_vps_values_of_2026_10_27_load(monkeypatch):
    for key, value in {
        "RESEARCH_CHALLENGER_MIN_WINDOWS": "4",
        "RESEARCH_CHALLENGER_MIN_TRADES": "10",
        "RESEARCH_CHALLENGER_MAX_DRAWDOWN_PCT": "20",
        "RESEARCH_MAX_VOLUME_PARTICIPATION_PCT": "0.10",
    }.items():
        monkeypatch.setenv(key, value)
    Settings(_env_file=None)


def _d4_plan(windows, trades, drawdown):
    return {"criteria": {"success": {
        "minimum_windows": {"operator": ">=", "value": windows},
        "minimum_trades": {"operator": ">=", "value": trades},
        "worst_max_drawdown_pct": {"operator": "<=", "value": drawdown},
    }}}


def test_stored_d4_criteria_cannot_loosen_the_gate():
    from app.services.historical_parent_child_comparison import (
        HistoricalParentChildComparisonError,
        _criteria_settings,
    )

    at_floor = _criteria_settings(_d4_plan(4, 10, "20"))
    assert at_floor.research_challenger_min_windows == 4
    assert _criteria_settings(_d4_plan(6, 30, "15")).research_challenger_min_trades == 30
    for loose in (_d4_plan(1, 10, "20"), _d4_plan(4, 1, "20"), _d4_plan(4, 10, "40")):
        with pytest.raises(HistoricalParentChildComparisonError, match="evidence floors"):
            _criteria_settings(loose)
