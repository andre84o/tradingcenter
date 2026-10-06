from copy import deepcopy

from app.config import Settings
from app.services.capability_registry import (
    CapabilityRegistryView,
    build_capability_registry,
)
from app.services.capability_requirements import (
    build_capability_gap_observation,
    build_capability_gap_backfill_observations,
    build_observation_exit_report,
    derive_feature_capability_ir,
)


def _registry() -> dict:
    return build_capability_registry(
        settings=Settings(),
        historical_coverage=[],
    )


def _triangle_resolution() -> dict:
    return {
        "feature_key": "symmetrical_triangle_upper_boundary",
        "canonical_feature": "symmetrical_triangle_upper_boundary",
        "status": "reextract_required",
        "reason": (
            "feature_engine_v2_requires_source_grounded_history_spec"
        ),
        "spec": {
            "feature_key": "symmetrical_triangle_upper_boundary",
            "mode": "pattern_geometry",
            "value_type": "number",
            "primitive_features": [
                "swing_high",
                "previous_swing_high",
                "candle_close",
            ],
            "required_context": [
                "pivot_timestamps",
                "minimum_pivot_count",
                "line_fit_policy",
            ],
            "history_spec": None,
        },
        "source_evidence": [],
    }


def test_requirement_resolver_derives_dependencies_from_typed_spec() -> None:
    ir = derive_feature_capability_ir(
        _triangle_resolution()
    )
    keys = {
        item["requirement_key"]
        for item in ir["requirements"]
    }

    assert "feature.symmetrical_triangle_upper_boundary" in keys
    assert "feature.swing_high" in keys
    assert "feature.previous_swing_high" in keys
    assert "feature.candle_close" in keys
    assert "analysis.feature_engine.pattern_geometry" in keys
    assert "execution.feature_history" in keys
    assert "parameter.pivot_timestamps" in keys
    assert "parameter.minimum_pivot_count" in keys
    assert "parameter.line_fit_policy" in keys


def test_registry_view_is_machine_readable_and_fail_closed() -> None:
    view = CapabilityRegistryView(_registry())

    found = view.resolve_requirement(
        "feature.rsi_14",
        context="research",
    )
    missing = view.resolve_requirement(
        "feature.super_magic_triangle_fit",
        context="research",
    )

    assert found["available"] is True
    assert found["capability"]["capability_key"] == "feature.rsi_14"
    assert missing == {
        "requirement_key": "feature.super_magic_triangle_fit",
        "available": False,
        "reason": "capability_not_registered",
        "capability": None,
    }


def test_triangle_without_source_parameters_is_external_gap() -> None:
    observation = build_capability_gap_observation(
        candidate_id="candidate-1",
        source_id="source-1",
        resolution=_triangle_resolution(),
        registry_snapshot=_registry(),
    )

    assert observation["gap_domain"] == "external_gap"
    assert observation["gap_code"] == "SOURCE_PARAMETER_MISSING"
    assert observation["authority"] == {
        "proposal_generation": False,
        "capability_building": False,
        "paper": False,
        "live": False,
    }
    assert any(
        item["requirement_key"] == "parameter.pivot_timestamps"
        for item in observation["capability_ir"][
            "missing_requirements"
        ]
    )


def test_existing_capability_not_discovered_is_internal_defect() -> None:
    resolution = {
        "feature_key": "rsi_14",
        "canonical_feature": "rsi_14",
        "status": "spec_ready",
        "reason": "deterministic_semantics_not_yet_verified",
        "spec": {
            "feature_key": "rsi_14",
            "mode": "unimplemented_concept",
            "required_context": [],
            "primitive_features": [],
        },
        "source_evidence": [],
    }

    observation = build_capability_gap_observation(
        candidate_id="candidate-2",
        source_id="source-2",
        resolution=resolution,
        registry_snapshot=_registry(),
    )

    assert observation["gap_domain"] == "internal_defect"
    assert observation["gap_code"] == "REGISTRY_DISCOVERY_FAILURE"


def test_lost_rule_mapping_is_internal_defect() -> None:
    resolution = {
        "feature_key": "rsi_14",
        "canonical_feature": "rsi_14",
        "status": "reextract_required",
        "reason": (
            "feature_support_exists_but_original_rule_definition_"
            "was_not_preserved"
        ),
        "source_evidence": [],
    }

    observation = build_capability_gap_observation(
        candidate_id="candidate-3",
        source_id="source-3",
        resolution=resolution,
        registry_snapshot=_registry(),
    )

    assert observation["gap_domain"] == "internal_defect"
    assert observation["gap_code"] == "RESOLVER_MAPPING_FAILURE"


def test_source_grounded_history_satisfies_parameter_requirements() -> None:
    resolution = _triangle_resolution()
    resolution["spec"]["history_spec"] = {
        "lookback_bars": 20,
        "parameter_provenance": {
            "source": "source_evidence",
            "segment_indexes": [2],
        },
        "expression": {
            "slope": {
                "field": "high",
                "lookback": 20,
                "offset": 0,
            }
        },
    }
    ir = derive_feature_capability_ir(resolution)

    assert ir["source_grounding"][
        "history_parameters_source_grounded"
    ] is True


def _observation_row(
    *,
    index: int,
    source: int,
    mode: str,
    gap_domain: str = "external_gap",
    gap_code: str = "SOURCE_PARAMETER_MISSING",
) -> dict:
    return {
        "research_source_id": f"source-{source}",
        "gap_domain": gap_domain,
        "gap_code": gap_code,
        "first_seen_at": f"2026-10-06T00:{index:02d}:00+00:00",
        "capability_ir": {
            "target": {
                "mode": mode,
            }
        },
    }


def test_observation_exit_report_requires_real_diversity_and_human_audit() -> None:
    modes = [
        "pattern_geometry",
        "stateful_sequence",
        "derived_expression",
    ]
    rows = [
        _observation_row(
            index=index,
            source=index % 5,
            mode=modes[index % len(modes)],
        )
        for index in range(30)
    ]

    report = build_observation_exit_report(
        rows,
        human_audit_passed=False,
    )
    assert report["automated_ready_for_human_audit"] is True
    assert report["observation_phase_complete"] is False

    audited = build_observation_exit_report(
        rows,
        human_audit_passed=True,
    )
    assert audited["observation_phase_complete"] is True
    assert audited["next_stage"] == (
        "operationalization_generator_design"
    )


def test_observation_exit_report_blocks_internal_defect_heavy_sample() -> None:
    rows = [
        _observation_row(
            index=index,
            source=index % 5,
            mode=(
                "pattern_geometry"
                if index % 3 == 0
                else (
                    "stateful_sequence"
                    if index % 3 == 1
                    else "derived_expression"
                )
            ),
        )
        for index in range(30)
    ]
    for index in range(4):
        rows[index] = {
            **deepcopy(rows[index]),
            "gap_domain": "internal_defect",
            "gap_code": "REGISTRY_DISCOVERY_FAILURE",
        }

    report = build_observation_exit_report(
        rows,
        human_audit_passed=True,
    )

    assert report["criteria"][
        "internal_defect_rate_below_10pct"
    ] is False
    assert report["observation_phase_complete"] is False


def test_backfill_observations_reclassify_stored_legacy_gap() -> None:
    stored = _triangle_resolution()
    stored.pop("feature_key")
    stored.pop("source_evidence")

    observations = build_capability_gap_backfill_observations(
        rows=[
            {
                "candidate_id": "candidate-legacy",
                "research_source_id": "source-legacy",
                "feature_key": "Symmetrical Triangle Upper Boundary",
                "normalized_feature_key": (
                    "symmetrical_triangle_upper_boundary"
                ),
                "status": "reextract_required",
                "resolution": stored,
                "source_evidence": [],
            }
        ],
        registry_snapshot=_registry(),
    )

    assert len(observations) == 1
    observation = observations[0]
    assert observation["candidate_id"] == "candidate-legacy"
    assert observation["source_id"] == "source-legacy"
    assert observation["feature_key"] == (
        "symmetrical_triangle_upper_boundary"
    )
    assert observation["gap_domain"] == "external_gap"
    assert observation["gap_code"] == "SOURCE_PARAMETER_MISSING"
    assert observation["authority"]["paper"] is False
    assert observation["authority"]["live"] is False


def test_backfill_observations_can_mark_existing_native_gap_resolved() -> None:
    observations = build_capability_gap_backfill_observations(
        rows=[
            {
                "candidate_id": "candidate-native",
                "research_source_id": "source-native",
                "feature_key": "RSI 14",
                "normalized_feature_key": "rsi_14",
                "status": "resolved_existing",
                "resolution": {
                    "canonical_feature": "rsi_14",
                    "reason": "native_feature",
                },
                "source_evidence": [],
            }
        ],
        registry_snapshot=_registry(),
    )

    assert len(observations) == 1
    assert observations[0]["gap_domain"] == "resolved"
    assert observations[0]["gap_code"] == "RESOLVED"
