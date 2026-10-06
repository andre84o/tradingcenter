from __future__ import annotations

from hashlib import sha256
import json
from typing import Any

from app.services.capability_registry import CapabilityRegistryView
from app.services.research_feature_builder import normalize_feature_key
from app.services.research_feature_engine import HISTORY_FEATURE_MODES


CAPABILITY_IR_VERSION = "capability-ir-v1"
CAPABILITY_REQUIREMENT_RESOLVER_VERSION = "capability-requirement-resolver-v1"
CAPABILITY_GAP_CLASSIFIER_VERSION = "capability-gap-classifier-v1"
CAPABILITY_GAP_OBSERVATION_POLICY_VERSION = "capability-gap-observation-v1"

_RESOLVED_FEATURE_STATUSES = {
    "resolved_existing",
    "resolved_derived",
    "informational",
}


def _fingerprint(value: Any) -> str:
    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        default=str,
    ).encode("utf-8")
    return sha256(encoded).hexdigest()


def _requirement(
    *,
    requirement_key: str,
    requirement_type: str,
    source: str,
    role: str,
) -> dict[str, Any]:
    return {
        "requirement_key": requirement_key,
        "requirement_type": requirement_type,
        "source": source,
        "role": role,
    }


def _source_grounded_history(spec: dict[str, Any]) -> bool:
    history_spec = (
        spec.get("history_spec")
        if isinstance(spec.get("history_spec"), dict)
        else {}
    )
    provenance = (
        history_spec.get("parameter_provenance")
        if isinstance(
            history_spec.get("parameter_provenance"),
            dict,
        )
        else {}
    )
    indexes = provenance.get("segment_indexes")
    return (
        str(provenance.get("source") or "") == "source_evidence"
        and isinstance(indexes, list)
        and bool(indexes)
    )


def derive_feature_capability_ir(
    resolution: dict[str, Any],
) -> dict[str, Any]:
    feature_key = normalize_feature_key(
        resolution.get("feature_key")
    )
    canonical = normalize_feature_key(
        resolution.get("canonical_feature")
        or feature_key
    )
    spec = (
        resolution.get("spec")
        if isinstance(resolution.get("spec"), dict)
        else {}
    )
    mode = str(spec.get("mode") or "").strip().lower()

    requirements: list[dict[str, Any]] = []
    if canonical:
        requirements.append(
            _requirement(
                requirement_key=f"feature.{canonical}",
                requirement_type="capability",
                source="resolution.canonical_feature",
                role="target",
            )
        )

    if mode == "derived_expression":
        requirements.append(
            _requirement(
                requirement_key="analysis.feature_dsl.derived_expression",
                requirement_type="capability",
                source="feature_spec.mode",
                role="compiler",
            )
        )
    elif mode in HISTORY_FEATURE_MODES:
        requirements.extend(
            [
                _requirement(
                    requirement_key=(
                        f"analysis.feature_engine.{mode}"
                    ),
                    requirement_type="capability",
                    source="feature_spec.mode",
                    role="compiler",
                ),
                _requirement(
                    requirement_key="execution.feature_history",
                    requirement_type="capability",
                    source="feature_spec.mode",
                    role="history_runtime",
                ),
            ]
        )

    for primitive in spec.get("primitive_features") or []:
        normalized = normalize_feature_key(primitive)
        if not normalized:
            continue
        requirements.append(
            _requirement(
                requirement_key=f"feature.{normalized}",
                requirement_type="capability",
                source="feature_spec.primitive_features",
                role="primitive",
            )
        )

    for context in spec.get("required_context") or []:
        normalized = normalize_feature_key(context)
        if not normalized:
            continue
        requirements.append(
            _requirement(
                requirement_key=f"parameter.{normalized}",
                requirement_type="parameter",
                source="feature_spec.required_context",
                role="source_parameter",
            )
        )

    if mode == "unimplemented_concept":
        requirements.append(
            _requirement(
                requirement_key=f"definition.{canonical or feature_key}",
                requirement_type="definition",
                source="feature_spec.mode",
                role="deterministic_definition",
            )
        )

    deduplicated = {
        (
            item["requirement_type"],
            item["requirement_key"],
            item["role"],
        ): item
        for item in requirements
    }
    normalized_requirements = sorted(
        deduplicated.values(),
        key=lambda item: (
            item["requirement_type"],
            item["requirement_key"],
            item["role"],
        ),
    )
    ir = {
        "ir_version": CAPABILITY_IR_VERSION,
        "resolver_version": CAPABILITY_REQUIREMENT_RESOLVER_VERSION,
        "target": {
            "feature_key": feature_key,
            "canonical_feature": canonical,
            "mode": mode or None,
            "builder_status": str(
                resolution.get("status") or ""
            ),
            "builder_reason": str(
                resolution.get("reason") or ""
            ),
        },
        "requirements": normalized_requirements,
        "source_grounding": {
            "history_parameters_source_grounded": (
                _source_grounded_history(spec)
            ),
            "source_evidence_count": len(
                resolution.get("source_evidence") or []
            ),
        },
    }
    ir["fingerprint"] = _fingerprint(ir)
    return ir


def _evaluate_requirement(
    requirement: dict[str, Any],
    *,
    registry: CapabilityRegistryView,
    source_grounded_history: bool,
) -> dict[str, Any]:
    requirement_type = str(
        requirement.get("requirement_type") or ""
    )
    requirement_key = str(
        requirement.get("requirement_key") or ""
    )
    if requirement_type == "capability":
        resolved = registry.resolve_requirement(
            requirement_key,
            context="research",
        )
        return {
            **requirement,
            "available": bool(resolved["available"]),
            "resolution": resolved,
        }
    if requirement_type == "parameter":
        return {
            **requirement,
            "available": source_grounded_history,
            "resolution": {
                "source": (
                    "source_evidence"
                    if source_grounded_history
                    else None
                ),
            },
        }
    if requirement_type == "definition":
        return {
            **requirement,
            "available": False,
            "resolution": {
                "reason": "deterministic_definition_missing",
            },
        }
    return {
        **requirement,
        "available": False,
        "resolution": {
            "reason": "unknown_requirement_type",
        },
    }


def build_capability_gap_observation(
    *,
    candidate_id: str,
    source_id: str | None,
    resolution: dict[str, Any],
    registry_snapshot: dict[str, Any],
) -> dict[str, Any]:
    ir = derive_feature_capability_ir(resolution)
    registry = CapabilityRegistryView(registry_snapshot)
    source_grounded_history = bool(
        ir["source_grounding"][
            "history_parameters_source_grounded"
        ]
    )
    evaluated = [
        _evaluate_requirement(
            requirement,
            registry=registry,
            source_grounded_history=source_grounded_history,
        )
        for requirement in ir["requirements"]
    ]
    missing = [
        item
        for item in evaluated
        if not item["available"]
    ]
    status = str(resolution.get("status") or "")
    reason = str(resolution.get("reason") or "")

    target_requirement = next(
        (
            item
            for item in evaluated
            if item.get("role") == "target"
        ),
        None,
    )
    target_available = bool(
        target_requirement
        and target_requirement.get("available")
    )

    missing_types = {
        str(item.get("requirement_type") or "")
        for item in missing
    }
    missing_keys = {
        str(item.get("requirement_key") or "")
        for item in missing
    }

    if not missing and status in _RESOLVED_FEATURE_STATUSES:
        gap_domain = "resolved"
        gap_code = "RESOLVED"
        event_type = "resolved"
    elif reason == (
        "feature_support_exists_but_original_rule_definition_"
        "was_not_preserved"
    ):
        gap_domain = "internal_defect"
        gap_code = "RESOLVER_MAPPING_FAILURE"
        event_type = "internal_defect"
    elif (
        target_available
        and status not in _RESOLVED_FEATURE_STATUSES
    ):
        gap_domain = "internal_defect"
        gap_code = "REGISTRY_DISCOVERY_FAILURE"
        event_type = "internal_defect"
    elif any(
        key.startswith("analysis.feature_engine.")
        or key == "execution.feature_history"
        for key in missing_keys
    ) and str(ir["target"].get("mode") or "") in HISTORY_FEATURE_MODES:
        gap_domain = "internal_defect"
        gap_code = "CAPABILITY_METADATA_STALE"
        event_type = "internal_defect"
    elif "parameter" in missing_types:
        gap_domain = "external_gap"
        gap_code = "SOURCE_PARAMETER_MISSING"
        event_type = "observed"
    elif "definition" in missing_types:
        gap_domain = "external_gap"
        gap_code = "PATTERN_DEFINITION_MISSING"
        event_type = "observed"
    elif "capability" in missing_types:
        gap_domain = "external_gap"
        gap_code = "CAPABILITY_MISSING"
        event_type = "observed"
    else:
        gap_domain = "internal_defect"
        gap_code = "RESOLVER_MAPPING_FAILURE"
        event_type = "internal_defect"

    missing_fingerprint = _fingerprint(
        [
            {
                "requirement_type": item["requirement_type"],
                "requirement_key": item["requirement_key"],
                "role": item["role"],
            }
            for item in missing
        ]
    )
    observation = {
        "observation_policy_version": (
            CAPABILITY_GAP_OBSERVATION_POLICY_VERSION
        ),
        "classifier_version": CAPABILITY_GAP_CLASSIFIER_VERSION,
        "candidate_id": str(candidate_id),
        "source_id": (
            str(source_id)
            if source_id is not None
            else None
        ),
        "feature_key": str(
            resolution.get("feature_key") or ""
        ),
        "gap_domain": gap_domain,
        "gap_code": gap_code,
        "event_type": event_type,
        "capability_ir": {
            **ir,
            "evaluated_requirements": evaluated,
            "missing_requirements": missing,
            "missing_requirements_fingerprint": (
                missing_fingerprint
            ),
        },
        "registry_fingerprint": registry.registry_fingerprint,
        "authority": {
            "proposal_generation": False,
            "capability_building": False,
            "paper": False,
            "live": False,
        },
    }
    observation["observation_fingerprint"] = _fingerprint(
        {
            "candidate_id": observation["candidate_id"],
            "source_id": observation["source_id"],
            "feature_key": observation["feature_key"],
            "gap_domain": gap_domain,
            "gap_code": gap_code,
            "capability_ir_fingerprint": ir["fingerprint"],
            "missing_requirements_fingerprint": missing_fingerprint,
            "registry_fingerprint": registry.registry_fingerprint,
        }
    )
    return observation


def build_capability_gap_observations(
    *,
    candidate_id: str,
    source_id: str | None,
    resolutions: list[dict[str, Any]],
    registry_snapshot: dict[str, Any],
) -> list[dict[str, Any]]:
    return [
        build_capability_gap_observation(
            candidate_id=candidate_id,
            source_id=source_id,
            resolution=resolution,
            registry_snapshot=registry_snapshot,
        )
        for resolution in resolutions
        if isinstance(resolution, dict)
        and str(resolution.get("feature_key") or "").strip()
    ]


def build_capability_gap_backfill_observations(
    *,
    rows: list[dict[str, Any]],
    registry_snapshot: dict[str, Any],
) -> list[dict[str, Any]]:
    observations: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        stored_resolution = (
            row.get("resolution")
            if isinstance(row.get("resolution"), dict)
            else {}
        )
        normalized_feature_key = str(
            row.get("normalized_feature_key")
            or stored_resolution.get("feature_key")
            or ""
        ).strip()
        if not normalized_feature_key:
            continue
        resolution = {
            **stored_resolution,
            "feature_key": normalized_feature_key,
            "original_feature": str(
                row.get("feature_key")
                or stored_resolution.get("original_feature")
                or normalized_feature_key
            ),
            "status": str(
                stored_resolution.get("status")
                or row.get("status")
                or ""
            ),
            "source_evidence": (
                row.get("source_evidence")
                if isinstance(row.get("source_evidence"), list)
                else (
                    stored_resolution.get("source_evidence")
                    if isinstance(
                        stored_resolution.get("source_evidence"),
                        list,
                    )
                    else []
                )
            ),
        }
        observations.append(
            build_capability_gap_observation(
                candidate_id=str(row.get("candidate_id") or ""),
                source_id=(
                    str(row.get("research_source_id"))
                    if row.get("research_source_id") is not None
                    else None
                ),
                resolution=resolution,
                registry_snapshot=registry_snapshot,
            )
        )
    return observations


def build_observation_exit_report(
    rows: list[dict[str, Any]],
    *,
    human_audit_passed: bool = False,
) -> dict[str, Any]:
    classified_domains = {
        "external_gap",
        "internal_defect",
        "resolved",
    }
    total = len(rows)
    sources = {
        str(row.get("research_source_id") or "")
        for row in rows
        if str(row.get("research_source_id") or "")
    }
    families = {
        str(
            (
                row.get("capability_ir")
                if isinstance(row.get("capability_ir"), dict)
                else {}
            )
            .get("target", {})
            .get("mode")
            or "unknown"
        )
        for row in rows
    }
    internal_count = sum(
        str(row.get("gap_domain") or "")
        == "internal_defect"
        for row in rows
    )
    classified_count = sum(
        str(row.get("gap_domain") or "")
        in classified_domains
        for row in rows
    )
    internal_rate = (
        internal_count / total
        if total
        else 1.0
    )
    classified_rate = (
        classified_count / total
        if total
        else 0.0
    )

    ordered = sorted(
        rows,
        key=lambda row: str(
            row.get("first_seen_at") or ""
        ),
    )
    recent = ordered[-15:]
    prior_codes = {
        str(row.get("gap_code") or "")
        for row in ordered[:-15]
        if str(row.get("gap_code") or "")
    }
    recent_codes = [
        str(row.get("gap_code") or "")
        for row in recent
        if str(row.get("gap_code") or "")
    ]
    new_recent = sum(
        code not in prior_codes
        for code in recent_codes
    )
    new_gap_class_rate = (
        new_recent / len(recent_codes)
        if len(ordered) >= 30 and recent_codes
        else 1.0
    )

    automated_criteria = {
        "minimum_gap_count": total >= 30,
        "minimum_source_count": len(sources) >= 5,
        "minimum_concept_family_count": len(families) >= 3,
        "internal_defect_rate_below_10pct": internal_rate < 0.10,
        "classified_rate_at_least_95pct": classified_rate >= 0.95,
        "new_gap_class_rate_below_10pct": new_gap_class_rate < 0.10,
    }
    automated_ready = all(automated_criteria.values())
    return {
        "report_version": "capability-gap-observation-exit-v1",
        "sample": {
            "gap_count": total,
            "source_count": len(sources),
            "concept_family_count": len(families),
        },
        "quality": {
            "internal_defect_count": internal_count,
            "internal_defect_rate": internal_rate,
            "classified_count": classified_count,
            "classified_rate": classified_rate,
            "new_gap_class_rate_last_15": new_gap_class_rate,
        },
        "criteria": {
            **automated_criteria,
            "human_audit_20_passed": bool(human_audit_passed),
        },
        "automated_ready_for_human_audit": automated_ready,
        "observation_phase_complete": (
            automated_ready
            and bool(human_audit_passed)
        ),
        "next_stage": (
            "operationalization_generator_design"
            if automated_ready and human_audit_passed
            else "continue_observation_or_fix_internal_defects"
        ),
        "authority": {
            "proposal_generation": False,
            "capability_building": False,
            "paper": False,
            "live": False,
        },
    }
