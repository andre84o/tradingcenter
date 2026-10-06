from __future__ import annotations

from hashlib import sha256
import json
from typing import Any


CAPABILITY_OPERATIONALIZATION_POLICY_VERSION = (
    "capability-operationalization-policy-v1"
)
CAPABILITY_OPERATIONALIZATION_DECISION_VERSION = (
    "capability-operationalization-decision-v1"
)

_AUTO_BUILD_DISPOSITION = "AUTO_BUILDABLE"
_NEEDS_APPROVAL_DISPOSITION = "NEEDS_APPROVAL"
_CANNOT_BUILD_DISPOSITION = "CANNOT_BUILD"
_INTERNAL_FIX_DISPOSITION = "INTERNAL_FIX"
_NO_ACTION_DISPOSITION = "NO_ACTION"


def _fingerprint(value: Any) -> str:
    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        default=str,
    ).encode("utf-8")
    return sha256(encoded).hexdigest()


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _capability_from_requirement(
    requirement: dict[str, Any],
) -> dict[str, Any] | None:
    resolution = _as_dict(requirement.get("resolution"))
    capability = resolution.get("capability")
    return capability if isinstance(capability, dict) else None


def _is_external_data_requirement(
    requirement: dict[str, Any],
) -> bool:
    key = str(requirement.get("requirement_key") or "")
    capability = _capability_from_requirement(requirement) or {}
    capability_type = str(
        capability.get("capability_type") or ""
    )
    return (
        key.startswith("data_source.")
        or key.startswith("data_field.")
        or capability_type in {"data_source", "data_field"}
    )


def _target_auto_build_eligible(
    requirement: dict[str, Any],
) -> bool:
    capability = _capability_from_requirement(requirement)
    if capability is None:
        return False

    definition = _as_dict(capability.get("definition"))
    verification = _as_dict(capability.get("verification"))
    feature_spec = _as_dict(definition.get("feature_spec"))

    return (
        str(capability.get("capability_type") or "") == "feature"
        and str(requirement.get("role") or "") == "target"
        and bool(feature_spec)
        and bool(verification.get("structural_valid"))
        and bool(verification.get("auto_implementable"))
        and not bool(verification.get("arbitrary_code_allowed"))
        and bool(definition.get("research_rule_compatible"))
    )


def _base_decision(
    row: dict[str, Any],
) -> dict[str, Any]:
    capability_ir = _as_dict(row.get("capability_ir"))
    candidate_id = str(row.get("candidate_id") or "")
    source_id = (
        str(row.get("research_source_id"))
        if row.get("research_source_id") is not None
        else None
    )
    feature_key = str(
        row.get("normalized_feature_key")
        or _as_dict(capability_ir.get("target")).get("feature_key")
        or ""
    )
    observation_fingerprint = str(
        row.get("capability_observation_fingerprint") or ""
    )
    if not observation_fingerprint:
        observation_fingerprint = _fingerprint(
            {
                "candidate_id": candidate_id,
                "source_id": source_id,
                "feature_key": feature_key,
                "capability_ir_fingerprint": capability_ir.get(
                    "fingerprint"
                ),
                "registry_fingerprint": row.get(
                    "capability_registry_fingerprint"
                ),
            }
        )

    return {
        "decision_version": (
            CAPABILITY_OPERATIONALIZATION_DECISION_VERSION
        ),
        "policy_version": CAPABILITY_OPERATIONALIZATION_POLICY_VERSION,
        "candidate_id": candidate_id,
        "source_id": source_id,
        "feature_key": feature_key,
        "gap_domain": str(row.get("gap_domain") or ""),
        "gap_code": str(row.get("gap_code") or ""),
        "observation_fingerprint": observation_fingerprint,
        "registry_fingerprint": str(
            row.get("capability_registry_fingerprint") or ""
        ),
        "capability_ir": capability_ir,
        "authority": {
            "policy_decision_generation": True,
            "proposal_generation": False,
            "capability_building": False,
            "strategy_mutation": False,
            "risk_guard_mutation": False,
            "paper": False,
            "live": False,
        },
    }


def build_capability_operationalization_decision(
    row: dict[str, Any],
) -> dict[str, Any]:
    decision = _base_decision(row)
    gap_domain = decision["gap_domain"]
    gap_code = decision["gap_code"]
    capability_ir = decision["capability_ir"]
    missing = [
        item
        for item in _as_list(
            capability_ir.get("missing_requirements")
        )
        if isinstance(item, dict)
    ]

    disposition: str
    next_action: str
    dependency_class: str
    approval_class: str
    auto_build_eligible = False
    operator_required = False
    reason_codes: list[str] = []

    if gap_domain == "resolved" or gap_code == "RESOLVED":
        disposition = _NO_ACTION_DISPOSITION
        next_action = "NONE"
        dependency_class = "NONE"
        approval_class = "NOT_APPLICABLE"
        reason_codes.append("already_resolved")
    elif gap_domain == "internal_defect":
        disposition = _INTERNAL_FIX_DISPOSITION
        next_action = "FIX_INTERNAL_DEFECT"
        dependency_class = "INTERNAL_DEFECT"
        approval_class = "INTERNAL_FIX_REQUIRED"
        operator_required = True
        reason_codes.append(
            f"internal_defect:{gap_code or 'unknown'}"
        )
    elif gap_domain != "external_gap":
        disposition = _CANNOT_BUILD_DISPOSITION
        next_action = "OPERATOR_REVIEW"
        dependency_class = "UNSUPPORTED"
        approval_class = "BLOCKED"
        operator_required = True
        reason_codes.append("unsupported_gap_domain")
    elif gap_code == "PATTERN_DEFINITION_MISSING":
        disposition = _CANNOT_BUILD_DISPOSITION
        next_action = "DEFINE_DETERMINISTIC_CONCEPT"
        dependency_class = "DEFINITION"
        approval_class = "OPERATOR_REQUIRED"
        operator_required = True
        reason_codes.append("deterministic_definition_missing")
    elif gap_code == "SOURCE_PARAMETER_MISSING":
        disposition = _CANNOT_BUILD_DISPOSITION
        next_action = "REEXTRACT_SOURCE"
        dependency_class = "SOURCE_PARAMETERS"
        approval_class = "REEXTRACTION_REQUIRED"
        reason_codes.append("source_parameters_not_grounded")
    elif gap_code == "CAPABILITY_MISSING":
        target_missing = next(
            (
                item
                for item in missing
                if str(item.get("role") or "") == "target"
            ),
            None,
        )
        non_target_missing = [
            item
            for item in missing
            if item is not target_missing
        ]
        primitive_missing = any(
            str(item.get("role") or "") == "primitive"
            for item in non_target_missing
        )
        external_data_missing = any(
            _is_external_data_requirement(item)
            for item in missing
        )

        if external_data_missing:
            disposition = _NEEDS_APPROVAL_DISPOSITION
            next_action = "CONNECT_EXTERNAL_DATA"
            dependency_class = "EXTERNAL_DATA"
            approval_class = "OPERATOR_REQUIRED"
            operator_required = True
            reason_codes.append("external_data_dependency")
        elif primitive_missing:
            disposition = _NEEDS_APPROVAL_DISPOSITION
            next_action = "DESIGN_NEW_PRIMITIVE"
            dependency_class = "NEW_PRIMITIVE"
            approval_class = "OPERATOR_REQUIRED"
            operator_required = True
            reason_codes.append("missing_primitive_dependency")
        elif (
            target_missing is not None
            and not non_target_missing
            and _target_auto_build_eligible(target_missing)
        ):
            disposition = _AUTO_BUILD_DISPOSITION
            next_action = "GENERATE_RESEARCH_FEATURE"
            dependency_class = "EXISTING_PRIMITIVES"
            approval_class = "AUTO_ELIGIBLE"
            auto_build_eligible = True
            reason_codes.append(
                "verified_research_only_spec_with_existing_dependencies"
            )
        elif target_missing is not None:
            disposition = _NEEDS_APPROVAL_DISPOSITION
            next_action = "REVIEW_FEATURE_SPEC"
            dependency_class = "EXISTING_PRIMITIVES"
            approval_class = "OPERATOR_REQUIRED"
            operator_required = True
            reason_codes.append("target_spec_requires_operator_review")
        else:
            disposition = _NEEDS_APPROVAL_DISPOSITION
            next_action = "DEFINE_CAPABILITY"
            dependency_class = "NEW_PRIMITIVE"
            approval_class = "OPERATOR_REQUIRED"
            operator_required = True
            reason_codes.append("missing_capability_definition")
    else:
        disposition = _CANNOT_BUILD_DISPOSITION
        next_action = "OPERATOR_REVIEW"
        dependency_class = "UNSUPPORTED"
        approval_class = "BLOCKED"
        operator_required = True
        reason_codes.append("unsupported_gap_code")

    decision.update(
        {
            "build_disposition": disposition,
            "next_action": next_action,
            "dependency_class": dependency_class,
            "approval_class": approval_class,
            "auto_build_eligible": auto_build_eligible,
            "operator_required": operator_required,
            "rationale": {
                "reason_codes": reason_codes,
                "missing_requirement_count": len(missing),
                "missing_requirement_keys": [
                    str(item.get("requirement_key") or "")
                    for item in missing
                ],
                "policy_guards": {
                    "requires_deterministic_spec_for_auto_build": True,
                    "requires_existing_dependencies_for_auto_build": True,
                    "arbitrary_code_allowed": False,
                    "external_data_auto_connection_allowed": False,
                    "source_parameter_invention_allowed": False,
                    "paper_or_live_authority_granted": False,
                },
            },
        }
    )
    decision["decision_fingerprint"] = _fingerprint(
        {
            "policy_version": decision["policy_version"],
            "candidate_id": decision["candidate_id"],
            "source_id": decision["source_id"],
            "feature_key": decision["feature_key"],
            "observation_fingerprint": decision[
                "observation_fingerprint"
            ],
            "registry_fingerprint": decision[
                "registry_fingerprint"
            ],
            "gap_domain": gap_domain,
            "gap_code": gap_code,
            "build_disposition": disposition,
            "next_action": next_action,
            "dependency_class": dependency_class,
            "approval_class": approval_class,
            "auto_build_eligible": auto_build_eligible,
        }
    )
    return decision


def build_capability_operationalization_decisions(
    rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return [
        build_capability_operationalization_decision(row)
        for row in rows
        if isinstance(row, dict)
        and str(row.get("normalized_feature_key") or "").strip()
    ]
