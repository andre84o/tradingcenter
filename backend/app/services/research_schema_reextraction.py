from __future__ import annotations

from typing import Any


REEXTRACTION_REASON_LEGACY_SCHEMA = "legacy_schema_detected"
REEXTRACTION_REASON_FEATURE_SPEC = "feature_spec_reextract"
INSUFFICIENT_SOURCE_EVIDENCE_REASON = "insufficient_source_evidence"

_RESOLVED_STATUSES = {
    "resolved_existing",
    "resolved_derived",
    "informational",
}


def has_legacy_extraction_schema(
    candidate: dict[str, Any],
    *,
    current_schema_version: str,
) -> bool:
    if str(candidate.get("status") or "") != "needs_feature":
        return False
    current = str(current_schema_version or "").strip()
    if not current:
        raise ValueError("current_schema_version is required")
    stored = str(
        candidate.get("extraction_schema_version") or ""
    ).strip()
    return stored != current


_HISTORY_FEATURE_MODES = {
    "stateful_sequence",
    "pattern_geometry",
    "contextual_boundary",
}
_SOURCE_GROUNDED_HISTORY_REASON = (
    "feature_engine_v2_requires_source_grounded_history_spec"
)


def _is_terminal_unimplemented_concept(
    row: dict[str, Any],
) -> bool:
    if str(row.get("status") or "") != "spec_ready":
        return False
    spec = row.get("spec")
    if not isinstance(spec, dict):
        return False
    verification = (
        spec.get("verification")
        if isinstance(spec.get("verification"), dict)
        else {}
    )
    return (
        str(spec.get("mode") or "") == "unimplemented_concept"
        and str(row.get("reason") or "")
        == "deterministic_semantics_not_yet_verified"
        and not bool(verification.get("auto_implementable"))
        and spec.get("history_spec") in (None, {}, [])
    )


def has_terminal_insufficient_source_evidence(
    *,
    extraction_schema_version: str | None,
    current_schema_version: str,
    resolutions: list[dict[str, Any]],
) -> bool:
    current = str(current_schema_version or "").strip()
    if not current:
        raise ValueError("current_schema_version is required")
    if str(extraction_schema_version or "").strip() != current:
        return False

    unresolved = [
        row
        for row in resolutions
        if isinstance(row, dict)
        and str(row.get("status") or "") not in _RESOLVED_STATUSES
    ]
    if not unresolved:
        return False

    return all(
        _is_terminal_unimplemented_concept(row)
        for row in unresolved
    )


def has_terminal_post_reextract_source_evidence_gap(
    *,
    extraction_schema_version: str | None,
    current_schema_version: str,
    completed_feature_reextract_attempts: int,
    resolutions: list[dict[str, Any]],
) -> bool:
    current = str(current_schema_version or "").strip()
    if not current:
        raise ValueError("current_schema_version is required")
    if str(extraction_schema_version or "").strip() != current:
        return False
    if int(completed_feature_reextract_attempts or 0) < 1:
        return False

    unresolved = [
        row
        for row in resolutions
        if isinstance(row, dict)
        and str(row.get("status") or "") not in _RESOLVED_STATUSES
    ]
    if not unresolved:
        return False

    for row in unresolved:
        status = str(row.get("status") or "")
        if status == "spec_ready":
            if not _is_terminal_unimplemented_concept(row):
                return False
            continue
        if status != "reextract_required":
            return False

        if str(row.get("reason") or "") != (
            _SOURCE_GROUNDED_HISTORY_REASON
        ):
            return False
        spec = row.get("spec")
        if not isinstance(spec, dict):
            return False
        if str(spec.get("mode") or "") not in _HISTORY_FEATURE_MODES:
            return False
        if spec.get("history_spec") not in (None, {}, []):
            return False

    return True


def should_force_provider_reextraction(
    queued_reextraction: dict[str, Any] | None,
) -> bool:
    if not isinstance(queued_reextraction, dict):
        return False
    return str(
        queued_reextraction.get("reason") or ""
    ).strip() == REEXTRACTION_REASON_FEATURE_SPEC
