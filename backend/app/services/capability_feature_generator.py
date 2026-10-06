from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from typing import Any

from app.services.capability_approval import (
    CAPABILITY_APPROVAL_GATE_VERSION,
    CAPABILITY_APPROVAL_REQUEST_VERSION,
    build_capability_approval_request,
)
from app.services.capability_operationalization import (
    CAPABILITY_OPERATIONALIZATION_POLICY_VERSION,
)
from app.services.research_feature_builder import (
    FEATURE_REGISTRY_VERSION,
    normalize_feature_key,
    verify_feature_spec,
)


CAPABILITY_FEATURE_GENERATOR_VERSION = (
    "capability-feature-generator-v1"
)
CAPABILITY_FEATURE_ARTIFACT_VERSION = (
    "research-feature-implementation-v1"
)


class CapabilityFeatureGeneratorError(RuntimeError):
    pass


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


def _validate_gate_contract(
    request: dict[str, Any],
) -> dict[str, Any]:
    if str(request.get("gate_version") or "") != (
        CAPABILITY_APPROVAL_GATE_VERSION
    ):
        raise CapabilityFeatureGeneratorError(
            "Unsupported B2 gate version"
        )
    if str(request.get("request_version") or "") != (
        CAPABILITY_APPROVAL_REQUEST_VERSION
    ):
        raise CapabilityFeatureGeneratorError(
            "Unsupported B2 request version"
        )
    if str(request.get("status") or "") != "AUTO_APPROVED":
        raise CapabilityFeatureGeneratorError(
            "B3 requires AUTO_APPROVED B2 request"
        )
    if str(request.get("approval_mode") or "") != "AUTO_POLICY":
        raise CapabilityFeatureGeneratorError(
            "B3 requires AUTO_POLICY approval mode"
        )
    if not bool(request.get("generator_eligible")):
        raise CapabilityFeatureGeneratorError(
            "B2 request is not generator eligible"
        )
    if not bool(request.get("next_stage_authorized")):
        raise CapabilityFeatureGeneratorError(
            "B2 request does not authorize next stage"
        )
    if str(request.get("requested_action") or "") != (
        "GENERATE_RESEARCH_FEATURE"
    ):
        raise CapabilityFeatureGeneratorError(
            "B2 request does not target research feature generation"
        )
    if str(request.get("build_disposition") or "") != "AUTO_BUILDABLE":
        raise CapabilityFeatureGeneratorError(
            "B2 request is not AUTO_BUILDABLE"
        )

    authority = _as_dict(request.get("authority"))
    if not authority:
        raise CapabilityFeatureGeneratorError(
            "B2 request authority is missing"
        )
    if authority.get("generator_handoff_eligible") is not True:
        raise CapabilityFeatureGeneratorError(
            "B2 generator handoff is not authorized"
        )
    for key in (
        "capability_building",
        "strategy_mutation",
        "risk_guard_mutation",
        "paper",
        "live",
    ):
        if bool(authority.get(key)):
            raise CapabilityFeatureGeneratorError(
                f"Unsafe B2 downstream authority: {key}"
            )

    decision = _as_dict(request.get("decision_snapshot"))
    if not decision:
        raise CapabilityFeatureGeneratorError(
            "B2 request has no B1 decision snapshot"
        )
    reconstructed = build_capability_approval_request(
        deepcopy(decision)
    )
    if str(reconstructed.get("request_fingerprint") or "") != str(
        request.get("request_fingerprint") or ""
    ):
        raise CapabilityFeatureGeneratorError(
            "B2 request fingerprint does not match decision snapshot"
        )
    if str(decision.get("policy_version") or "") != (
        CAPABILITY_OPERATIONALIZATION_POLICY_VERSION
    ):
        raise CapabilityFeatureGeneratorError(
            "Unsupported B1 policy version"
        )
    if str(decision.get("decision_fingerprint") or "") != str(
        request.get("decision_fingerprint") or ""
    ):
        raise CapabilityFeatureGeneratorError(
            "B1/B2 decision fingerprint mismatch"
        )
    if str(decision.get("build_disposition") or "") != "AUTO_BUILDABLE":
        raise CapabilityFeatureGeneratorError(
            "B1 decision is not AUTO_BUILDABLE"
        )
    if str(decision.get("next_action") or "") != (
        "GENERATE_RESEARCH_FEATURE"
    ):
        raise CapabilityFeatureGeneratorError(
            "B1 decision does not authorize feature generation"
        )
    if not bool(decision.get("auto_build_eligible")):
        raise CapabilityFeatureGeneratorError(
            "B1 decision is not auto-build eligible"
        )
    if bool(decision.get("operator_required")):
        raise CapabilityFeatureGeneratorError(
            "Operator-required B1 decision cannot enter B3"
        )
    if str(decision.get("approval_class") or "") != "AUTO_ELIGIBLE":
        raise CapabilityFeatureGeneratorError(
            "B1 approval class is not AUTO_ELIGIBLE"
        )

    decision_authority = _as_dict(decision.get("authority"))
    if decision_authority.get("policy_decision_generation") is not True:
        raise CapabilityFeatureGeneratorError(
            "B1 decision authority is incomplete"
        )
    for key in (
        "proposal_generation",
        "capability_building",
        "strategy_mutation",
        "risk_guard_mutation",
        "paper",
        "live",
    ):
        if bool(decision_authority.get(key)):
            raise CapabilityFeatureGeneratorError(
                f"Unsafe B1 downstream authority: {key}"
            )
    return decision


def _target_capability(
    decision: dict[str, Any],
) -> dict[str, Any]:
    capability_ir = _as_dict(decision.get("capability_ir"))
    missing = [
        item
        for item in _as_list(
            capability_ir.get("missing_requirements")
        )
        if isinstance(item, dict)
    ]
    if len(missing) != 1:
        raise CapabilityFeatureGeneratorError(
            "B3 requires exactly one missing target capability"
        )
    target = missing[0]
    if str(target.get("role") or "") != "target":
        raise CapabilityFeatureGeneratorError(
            "B3 missing requirement is not the target feature"
        )
    resolution = _as_dict(target.get("resolution"))
    capability = _as_dict(resolution.get("capability"))
    if not capability:
        raise CapabilityFeatureGeneratorError(
            "B3 target capability definition is missing"
        )
    if str(capability.get("capability_type") or "") != "feature":
        raise CapabilityFeatureGeneratorError(
            "B3 can only generate research features"
        )
    if str(capability.get("lifecycle") or "") not in {
        "proposed",
        "verified",
    }:
        raise CapabilityFeatureGeneratorError(
            "Unsupported target capability lifecycle"
        )
    return capability


def build_capability_feature_generation(
    request: dict[str, Any],
) -> dict[str, Any]:
    decision = _validate_gate_contract(request)
    target_capability = _target_capability(decision)

    request_feature = normalize_feature_key(
        request.get("normalized_feature_key")
        or request.get("feature_key")
    )
    decision_feature = normalize_feature_key(
        decision.get("normalized_feature_key")
        or decision.get("feature_key")
    )
    definition = _as_dict(target_capability.get("definition"))
    source_spec = _as_dict(definition.get("feature_spec"))
    source_feature = normalize_feature_key(
        source_spec.get("feature_key")
        or definition.get("feature_key")
    )
    if not request_feature:
        raise CapabilityFeatureGeneratorError(
            "B3 feature key is missing"
        )
    if {
        request_feature,
        decision_feature,
        source_feature,
    } != {request_feature}:
        raise CapabilityFeatureGeneratorError(
            "Feature key mismatch across B1/B2/target spec"
        )
    if not bool(definition.get("research_rule_compatible")):
        raise CapabilityFeatureGeneratorError(
            "Target feature is not research-rule compatible"
        )

    target_verification = _as_dict(
        target_capability.get("verification")
    )
    if not bool(target_verification.get("structural_valid")):
        raise CapabilityFeatureGeneratorError(
            "Target capability is not structurally valid"
        )
    if not bool(target_verification.get("auto_implementable")):
        raise CapabilityFeatureGeneratorError(
            "Target capability is not auto implementable"
        )
    if bool(target_verification.get("arbitrary_code_allowed")):
        raise CapabilityFeatureGeneratorError(
            "Arbitrary-code feature generation is forbidden"
        )

    verified_spec = verify_feature_spec(
        deepcopy(source_spec)
    )
    verification = _as_dict(
        verified_spec.get("verification")
    )
    if not bool(verification.get("structural_valid")):
        raise CapabilityFeatureGeneratorError(
            "Current Feature Engine rejects target spec"
        )
    if not bool(verification.get("auto_implementable")):
        raise CapabilityFeatureGeneratorError(
            "Current Feature Engine cannot auto-implement target spec"
        )
    if bool(verification.get("arbitrary_code_allowed")):
        raise CapabilityFeatureGeneratorError(
            "Current verifier permits unexpected arbitrary code"
        )
    if _as_list(verified_spec.get("required_context")):
        raise CapabilityFeatureGeneratorError(
            "Target spec still has unresolved required context"
        )
    if normalize_feature_key(
        verified_spec.get("feature_key")
    ) != request_feature:
        raise CapabilityFeatureGeneratorError(
            "Verified spec changed feature identity"
        )

    provenance = _as_dict(
        target_capability.get("provenance")
    )
    source_registry_fingerprint = str(
        provenance.get("source_fingerprint") or ""
    ).strip()
    if not source_registry_fingerprint:
        raise CapabilityFeatureGeneratorError(
            "Target capability lacks source registry fingerprint"
        )

    feature_version = str(
        verified_spec.get("feature_version")
        or target_capability.get("capability_version")
        or FEATURE_REGISTRY_VERSION
    ).strip()
    if feature_version != FEATURE_REGISTRY_VERSION:
        raise CapabilityFeatureGeneratorError(
            "B3 v1 supports only current research feature registry version"
        )

    registry_verification = {
        **verification,
        "status": "verified",
        "generated_by": CAPABILITY_FEATURE_GENERATOR_VERSION,
        "research_only": True,
        "execution_authority": False,
        "arbitrary_code_allowed": False,
    }
    registry_entry_core = {
        "feature_key": request_feature,
        "feature_version": feature_version,
        "feature_kind": "derived",
        "status": "verified",
        "spec": verified_spec,
        "verification": registry_verification,
    }
    registry_fingerprint = _fingerprint(
        registry_entry_core
    )
    registry_entry = {
        **registry_entry_core,
        "fingerprint": registry_fingerprint,
    }

    request_fingerprint = str(
        request.get("request_fingerprint") or ""
    ).strip()
    decision_fingerprint = str(
        request.get("decision_fingerprint") or ""
    ).strip()
    if not request_fingerprint or not decision_fingerprint:
        raise CapabilityFeatureGeneratorError(
            "B3 provenance fingerprints are missing"
        )

    generation_core = {
        "generator_version": CAPABILITY_FEATURE_GENERATOR_VERSION,
        "artifact_version": CAPABILITY_FEATURE_ARTIFACT_VERSION,
        "request_fingerprint": request_fingerprint,
        "decision_fingerprint": decision_fingerprint,
        "candidate_id": str(request.get("candidate_id") or ""),
        "source_id": (
            str(request.get("research_source_id"))
            if request.get("research_source_id") is not None
            else (
                str(request.get("source_id"))
                if request.get("source_id") is not None
                else None
            )
        ),
        "feature_key": request_feature,
        "feature_version": feature_version,
        "feature_kind": "derived",
        "status": "GENERATED_VERIFIED",
        "source_registry_fingerprint": source_registry_fingerprint,
        "generated_registry_fingerprint": registry_fingerprint,
        "implementation_spec": verified_spec,
        "verification": registry_verification,
        "registry_entry": registry_entry,
        "provenance": {
            "b2_gate_version": CAPABILITY_APPROVAL_GATE_VERSION,
            "b2_request_fingerprint": request_fingerprint,
            "b1_policy_version": (
                CAPABILITY_OPERATIONALIZATION_POLICY_VERSION
            ),
            "b1_decision_fingerprint": decision_fingerprint,
            "source_capability_key": str(
                target_capability.get("capability_key") or ""
            ),
            "source_capability_version": str(
                target_capability.get("capability_version") or ""
            ),
            "source_registry_fingerprint": source_registry_fingerprint,
            "observation_fingerprint": str(
                decision.get("observation_fingerprint") or ""
            ),
            "capability_registry_fingerprint": str(
                decision.get("registry_fingerprint") or ""
            ),
        },
        "authority": {
            "research_feature_generation": True,
            "research_feature_registry_mutation": True,
            "candidate_mutation": False,
            "strategy_mutation": False,
            "automatic_validation": False,
            "risk_guard_mutation": False,
            "paper": False,
            "live": False,
        },
    }
    generation_fingerprint = _fingerprint(
        {
            "generator_version": generation_core["generator_version"],
            "artifact_version": generation_core["artifact_version"],
            "request_fingerprint": request_fingerprint,
            "decision_fingerprint": decision_fingerprint,
            "feature_key": request_feature,
            "feature_version": feature_version,
            "source_registry_fingerprint": source_registry_fingerprint,
            "generated_registry_fingerprint": registry_fingerprint,
        }
    )
    return {
        **generation_core,
        "generation_fingerprint": generation_fingerprint,
    }


def build_capability_feature_generations(
    requests: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return [
        build_capability_feature_generation(request)
        for request in requests
        if isinstance(request, dict)
    ]
