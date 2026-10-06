from app.services.capability_operationalization import (
    build_capability_operationalization_decision,
)


def _row(
    *,
    gap_domain: str,
    gap_code: str,
    missing_requirements: list[dict] | None = None,
) -> dict:
    missing = missing_requirements or []
    return {
        "candidate_id": "11111111-1111-1111-1111-111111111111",
        "research_source_id": "22222222-2222-2222-2222-222222222222",
        "normalized_feature_key": "test_feature",
        "gap_domain": gap_domain,
        "gap_code": gap_code,
        "capability_observation_fingerprint": "observation-fingerprint",
        "capability_registry_fingerprint": "registry-fingerprint",
        "capability_ir": {
            "fingerprint": "ir-fingerprint",
            "target": {
                "feature_key": "test_feature",
                "mode": "derived_expression",
            },
            "missing_requirements": missing,
            "evaluated_requirements": missing,
        },
    }


def _target_requirement(
    *,
    auto_implementable: bool,
    structural_valid: bool = True,
) -> dict:
    return {
        "role": "target",
        "requirement_type": "capability",
        "requirement_key": "feature.test_feature",
        "available": False,
        "resolution": {
            "reason": "capability_not_available_in_context",
            "available": False,
            "capability": {
                "capability_type": "feature",
                "lifecycle": "proposed",
                "definition": {
                    "research_rule_compatible": True,
                    "feature_spec": {
                        "mode": "derived_expression",
                        "expression": {
                            "op": "gt",
                            "args": [
                                {"field": "candle_close"},
                                {"field": "nearest_resistance"},
                            ],
                        },
                    },
                },
                "verification": {
                    "structural_valid": structural_valid,
                    "auto_implementable": auto_implementable,
                    "arbitrary_code_allowed": False,
                },
            },
        },
    }


def test_pattern_definition_gap_is_never_auto_buildable() -> None:
    decision = build_capability_operationalization_decision(
        _row(
            gap_domain="external_gap",
            gap_code="PATTERN_DEFINITION_MISSING",
        )
    )

    assert decision["build_disposition"] == "CANNOT_BUILD"
    assert decision["next_action"] == (
        "DEFINE_DETERMINISTIC_CONCEPT"
    )
    assert decision["dependency_class"] == "DEFINITION"
    assert decision["auto_build_eligible"] is False
    assert decision["operator_required"] is True


def test_source_parameter_gap_routes_to_reextraction() -> None:
    decision = build_capability_operationalization_decision(
        _row(
            gap_domain="external_gap",
            gap_code="SOURCE_PARAMETER_MISSING",
        )
    )

    assert decision["build_disposition"] == "CANNOT_BUILD"
    assert decision["next_action"] == "REEXTRACT_SOURCE"
    assert decision["dependency_class"] == "SOURCE_PARAMETERS"
    assert decision["auto_build_eligible"] is False


def test_verified_target_with_existing_dependencies_is_auto_eligible() -> None:
    decision = build_capability_operationalization_decision(
        _row(
            gap_domain="external_gap",
            gap_code="CAPABILITY_MISSING",
            missing_requirements=[
                _target_requirement(auto_implementable=True)
            ],
        )
    )

    assert decision["build_disposition"] == "AUTO_BUILDABLE"
    assert decision["next_action"] == "GENERATE_RESEARCH_FEATURE"
    assert decision["dependency_class"] == "EXISTING_PRIMITIVES"
    assert decision["approval_class"] == "AUTO_ELIGIBLE"
    assert decision["auto_build_eligible"] is True
    assert decision["operator_required"] is False
    assert decision["authority"]["capability_building"] is False
    assert decision["authority"]["paper"] is False
    assert decision["authority"]["live"] is False


def test_invalid_target_spec_requires_operator_review() -> None:
    decision = build_capability_operationalization_decision(
        _row(
            gap_domain="external_gap",
            gap_code="CAPABILITY_MISSING",
            missing_requirements=[
                _target_requirement(
                    auto_implementable=False,
                    structural_valid=False,
                )
            ],
        )
    )

    assert decision["build_disposition"] == "NEEDS_APPROVAL"
    assert decision["next_action"] == "REVIEW_FEATURE_SPEC"
    assert decision["auto_build_eligible"] is False
    assert decision["operator_required"] is True


def test_missing_primitive_never_becomes_auto_buildable() -> None:
    primitive = {
        "role": "primitive",
        "requirement_type": "capability",
        "requirement_key": "feature.new_primitive",
        "available": False,
        "resolution": {
            "reason": "capability_not_registered",
            "available": False,
            "capability": None,
        },
    }
    decision = build_capability_operationalization_decision(
        _row(
            gap_domain="external_gap",
            gap_code="CAPABILITY_MISSING",
            missing_requirements=[
                _target_requirement(auto_implementable=True),
                primitive,
            ],
        )
    )

    assert decision["build_disposition"] == "NEEDS_APPROVAL"
    assert decision["next_action"] == "DESIGN_NEW_PRIMITIVE"
    assert decision["dependency_class"] == "NEW_PRIMITIVE"
    assert decision["auto_build_eligible"] is False


def test_internal_defect_routes_to_fix_without_build_authority() -> None:
    decision = build_capability_operationalization_decision(
        _row(
            gap_domain="internal_defect",
            gap_code="REGISTRY_DISCOVERY_FAILURE",
        )
    )

    assert decision["build_disposition"] == "INTERNAL_FIX"
    assert decision["next_action"] == "FIX_INTERNAL_DEFECT"
    assert decision["operator_required"] is True
    assert decision["authority"]["proposal_generation"] is False
    assert decision["authority"]["capability_building"] is False


def test_resolved_gap_is_no_action() -> None:
    decision = build_capability_operationalization_decision(
        _row(
            gap_domain="resolved",
            gap_code="RESOLVED",
        )
    )

    assert decision["build_disposition"] == "NO_ACTION"
    assert decision["next_action"] == "NONE"
    assert decision["dependency_class"] == "NONE"
    assert decision["auto_build_eligible"] is False
