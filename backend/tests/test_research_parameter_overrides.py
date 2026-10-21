"""Allow-listed parameter changes for approved research reruns."""

import importlib.util
import json
from pathlib import Path

import pytest

from app.services.research_parameter_overrides import (
    OVERRIDES_ENV,
    ParameterOverrideError,
    apply_overrides,
    current_values,
    derive_candidate,
    normalize_overrides,
    overrides_from_env,
)

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bt2 = _load("run_breakout_trend_v2_candidates")
trend = _load("run_trend_following_candidates")


def _bt2_a():
    return next(c for c in bt2.build_candidates() if c["label"] == "A")


def test_current_values_list_only_parameters_the_genome_has():
    values = current_values(_bt2_a()["genome"])
    assert {k: str(v) for k, v in values.items()} == {
        "stop_min_distance_atr": "1.0",
        "stop_max_distance_atr": "3.5",
        "stop_buffer_atr": "0.5",
        "trail_atr_multiple": "3.0",
        "trail_activation_r": "1.0",
        "max_hold_days": "30",
        "volume_ratio_min": "1.0",
    }
    v3 = current_values(trend.build_candidates()[0]["genome"])
    assert "atr_stop_multiple" in v3 and "stop_min_distance_atr" not in v3


@pytest.mark.parametrize(
    "overrides",
    [{}, {"risk_per_trade_pct": 0.05}, {"stop_min_distance_atr": 0.1},
     {"trail_atr_multiple": "x"}, {"max_hold_days": True}, None],
)
def test_unknown_or_out_of_bounds_changes_fail_closed(overrides):
    with pytest.raises(ParameterOverrideError):
        normalize_overrides(overrides)


def test_apply_changes_a_copy_and_fails_on_missing_parameters():
    candidate = _bt2_a()
    genome = apply_overrides(candidate["genome"], {"stop_min_distance_atr": 0.6})
    assert genome["research_entry_risk"]["min_distance_atr"] == 0.6
    assert candidate["genome"]["research_entry_risk"]["min_distance_atr"] == 1.0
    assert apply_overrides(candidate["genome"], {"max_hold_days": 10})[
        "research_max_hold_minutes"
    ] == 14400
    volume = apply_overrides(candidate["genome"], {"volume_ratio_min": 1.5})
    assert [r["value"] for r in volume["rule_spec"]["entry_rules"]
            if r["feature"] == "volume_ratio_20"] == [1.5]
    with pytest.raises(ParameterOverrideError, match="not used"):
        apply_overrides(candidate["genome"], {"atr_stop_multiple": 2})
    with pytest.raises(ParameterOverrideError, match="above"):
        apply_overrides(candidate["genome"], {"stop_max_distance_atr": 0.8})


def test_derived_candidate_has_its_own_id_and_provenance():
    candidate = _bt2_a()
    derived = derive_candidate(candidate, {"stop_min_distance_atr": "0.60"})
    assert derived["id"] != candidate["id"]
    assert derived["fingerprint"] != candidate["fingerprint"]
    assert derived["label"] == candidate["label"]
    assert derived["lineage"] == candidate["lineage"]
    overrides = derived["evidence"]["provenance"]["parameter_overrides"]
    assert overrides["overrides"] == {"stop_min_distance_atr": "0.6"}
    assert overrides["base_candidate_id"] == str(candidate["id"])
    # Deterministic and independent of value spelling.
    assert derive_candidate(candidate, {"stop_min_distance_atr": 0.6})["id"] == derived["id"]


def test_runner_selection_applies_overrides_only_from_the_environment(monkeypatch):
    frozen = bt2.step5b._selected(bt2.build_candidates(), "A")
    monkeypatch.setenv(OVERRIDES_ENV, json.dumps({"stop_min_distance_atr": 0.6}))
    assert overrides_from_env() == {"stop_min_distance_atr": "0.6"}
    derived = bt2.step5b._selected(bt2.build_candidates(), "A")
    assert derived[0]["id"] != frozen[0]["id"]
    assert derived[0]["genome"]["research_entry_risk"]["min_distance_atr"] == 0.6
    monkeypatch.delenv(OVERRIDES_ENV)
    assert bt2.step5b._selected(bt2.build_candidates(), "A")[0]["id"] == frozen[0]["id"]
