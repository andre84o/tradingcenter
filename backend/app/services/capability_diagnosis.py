"""Deterministic first diagnosis of one Capability Center case.

A case is one candidate's capability gap (one ``research_feature_gaps`` row)
together with the evidence the existing pipeline already stores about it:
the A3 gap observation, the latest B1 policy decision, the latest B2 approval
request and its remediation events, the B3 generation, the latest schema
re-extraction of the candidate, the source's research job and the current
Research Feature Registry entry.

This module only classifies what that evidence shows. It never calls an AI,
never writes to the database and grants no authority. Observed facts are
kept apart from hypotheses, and every cause carries a certainty:

- ``verified``: the stored evidence states the cause directly;
- ``probable``: the evidence fits the cause but another explanation remains;
- ``unknown``: the evidence does not explain the cause.

The workflow status reports only what the evidence proves. A case is
``in_progress`` only while a persisted job for it is queued or leased; an
approval, an AUTO_BUILDABLE policy decision or a recorded need never counts
as work in progress.

The plain-language texts are rendered by the dashboard from the codes
returned here (``app/i18n/dashboard/learning.ts``), in Swedish and English.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from typing import Any


CAPABILITY_DIAGNOSIS_VERSION = "capability-diagnosis-v1"

# A case not re-observed for this long is marked stale (old evidence).
STALE_AFTER = timedelta(days=14)

PROBLEM_CLASSES = (
    "code_defect",
    "missing_capability",
    "missing_definition",
    "incomplete_research_input",
    "missing_external_data",
    "registry_mapping",
    "stale_metadata",
    "insufficient_test_history",
    "unknown",
    "resolved",
)

CERTAINTIES = ("verified", "probable", "unknown")

# Workflow statuses in the order the dashboard surfaces them first. The
# repair statuses come from the AI code repair jobs
# (capability_repair.py) and are merged in by the dashboard builder.
WORKFLOW_STATUSES = (
    "failed",
    "blocked",
    "awaiting_approval",
    "needs_definition",
    "needs_external_development",
    "repair_offered",
    "repair_approved",
    "repair_running",
    "pr_created",
    "awaiting_merge",
    "awaiting_deploy",
    "awaiting_verification",
    "approved_waiting",
    "queued",
    "in_progress",
    "awaiting_automatic_step",
    "waiting_manual_step",
    "new",
    "closed_no_action",
    "resolved_verified",
)
_STATUS_RANK = {status: index for index, status in enumerate(WORKFLOW_STATUSES)}

# Overview groups (the dashboard's summary tiles).
OVERVIEW_BUCKETS = {
    "new": ("new", "waiting_manual_step", "awaiting_automatic_step"),
    "needs_you": (
        "awaiting_approval",
        "needs_definition",
        "needs_external_development",
        "repair_offered",
    ),
    "working": (
        "in_progress",
        "queued",
        "approved_waiting",
        "repair_approved",
        "repair_running",
    ),
    "pr": (
        "pr_created",
        "awaiting_merge",
        "awaiting_deploy",
        "awaiting_verification",
    ),
    "blocked": ("blocked", "failed"),
    "resolved": ("resolved_verified",),
    "closed": ("closed_no_action",),
}
BUCKET_OF_STATUS = {
    status: bucket
    for bucket, statuses in OVERVIEW_BUCKETS.items()
    for status in statuses
}

# Where each gap code is assigned. A reference names the classifier that
# recorded the case, never a claimed bug location.
CLASSIFIER_REF = {
    "path": "backend/app/services/capability_requirements.py",
    "function": "build_capability_gap_observation",
}

_RULE_NOT_PRESERVED = (
    "feature_support_exists_but_original_rule_definition_was_not_preserved"
)
_UNVERIFIED_SEMANTICS = "deterministic_semantics_not_yet_verified"
_SOURCE_GROUNDED_HISTORY_REASON = (
    "feature_engine_v2_requires_source_grounded_history_spec"
)
_ACTIVE_JOB_STATUSES = {
    "queued",
    "downloading",
    "ready_for_analysis",
    "transcribing",
    "detecting_scenes",
    "analyzing_visuals",
    "extracting_rules",
    "backtesting",
    "validating",
}
_TERMINAL_CANDIDATE_STATUSES = {"rejected", "archived", "failed"}

# Short-side parking (app.services.research_direction): a short or
# ambiguous research candidate is parked as needs_feature with the feature
# gap ``short_side_execution``. Its own gap row is a known external
# capability gap (short execution + a short-capable backtest adapter), never
# a defect and never auto-repaired. Its other feature gaps wait behind it.
SHORT_SIDE_GAP_CODE = "SHORT_SIDE_EXECUTION_MISSING"
SHORT_SIDE_FEATURE = "short_side_execution"
SHORT_SIDE_CAUSE = "short_side_execution_missing"


def _text(value: Any) -> str:
    return str(value or "").strip()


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


def _time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = _text(value)
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _iso(value: Any) -> str | None:
    parsed = _time(value)
    return parsed.isoformat() if parsed else (_text(value) or None)


def _after(left: Any, right: Any) -> bool:
    a, b = _time(left), _time(right)
    return a is not None and b is not None and a > b


def _missing(row: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "key": _text(item.get("key") or item.get("requirement_key")),
            "type": _text(item.get("type") or item.get("requirement_type")),
            "role": _text(item.get("role")),
            "reason": _text(item.get("reason")) or None,
        }
        for item in _as_list(row.get("missing_requirements"))
        if isinstance(item, dict)
    ]


def _builder(row: dict[str, Any]) -> tuple[str, str]:
    target = _as_dict(row.get("ir_target"))
    status = _text(target.get("builder_status")) or _text(row.get("gap_status"))
    reason = _text(target.get("builder_reason")) or _text(
        _as_dict(row.get("resolution")).get("reason")
    )
    return status, reason


def classify_problem(row: dict[str, Any]) -> dict[str, Any]:
    """Problem class, cause, certainty and hypotheses from stored evidence."""
    domain = _text(row.get("gap_domain"))
    code = _text(row.get("gap_code"))
    builder_status, builder_reason = _builder(row)
    missing = _missing(row)
    missing_roles = {item["role"] for item in missing}
    missing_keys = [item["key"] for item in missing]
    registry_status = _text(row.get("registry_status"))

    hypotheses: list[dict[str, str]] = []

    if domain == "resolved" or code == "RESOLVED":
        return {
            "class": "resolved",
            "cause_code": "gap_resolved",
            "certainty": "verified",
            "hypotheses": [],
        }

    if code == SHORT_SIDE_GAP_CODE:
        return {
            "class": "missing_capability",
            "cause_code": SHORT_SIDE_CAUSE,
            "certainty": "verified",
            "hypotheses": [],
        }

    if code == "PATTERN_DEFINITION_MISSING":
        return {
            "class": "missing_definition",
            "cause_code": "deterministic_definition_missing",
            "certainty": "verified",
            "hypotheses": [],
        }

    if code == "SOURCE_PARAMETER_MISSING":
        return {
            "class": "incomplete_research_input",
            "cause_code": "source_parameters_not_grounded",
            "certainty": "verified",
            "hypotheses": [],
        }

    if code == "CAPABILITY_MISSING":
        external = any(
            key.startswith(("data_source.", "data_field."))
            for key in missing_keys
        )
        if external:
            return {
                "class": "missing_external_data",
                "cause_code": "external_data_not_connected",
                "certainty": "verified",
                "hypotheses": [],
            }
        if "primitive" in missing_roles:
            return {
                "class": "missing_capability",
                "cause_code": "primitive_missing",
                "certainty": "verified",
                "hypotheses": [],
            }
        if (
            builder_status == "reextract_required"
            and builder_reason == _SOURCE_GROUNDED_HISTORY_REASON
        ):
            # The history DSL exists; the candidate still lacks a verified
            # source-grounded sequence. This is not proof of missing code.
            return {
                "class": "incomplete_research_input",
                "cause_code": "source_parameters_not_grounded",
                "certainty": "verified",
                "hypotheses": [],
            }
        disposition = _text(row.get("build_disposition"))
        return {
            "class": "missing_capability",
            "cause_code": (
                "feature_auto_buildable"
                if disposition == "AUTO_BUILDABLE"
                else "feature_missing"
            ),
            "certainty": "verified",
            "hypotheses": [],
        }

    if code == "CAPABILITY_METADATA_STALE":
        return {
            "class": "stale_metadata",
            "cause_code": "feature_engine_capability_not_registered",
            "certainty": "verified",
            "hypotheses": [
                {
                    "code": "registry_snapshot_older_than_code",
                    "certainty": "probable",
                },
            ],
        }

    if code == "RESOLVER_MAPPING_FAILURE" and (
        builder_reason == _RULE_NOT_PRESERVED
    ):
        # The feature itself is supported; the rule that used it was not
        # carried into the extracted rule spec. That is missing research
        # input until shown otherwise, not a proven code defect.
        return {
            "class": "incomplete_research_input",
            "cause_code": "rule_definition_not_preserved",
            "certainty": "verified",
            "hypotheses": [
                {"code": "extraction_dropped_rule", "certainty": "probable"},
                {"code": "source_has_no_executable_rule", "certainty": "probable"},
            ],
        }

    if code == "REGISTRY_DISCOVERY_FAILURE":
        # The Capability Registry lists the target as available while the
        # Feature Builder did not resolve it for this candidate.
        stale_resolution = registry_status == "verified" and _after(
            row.get("registry_updated_at"), row.get("last_seen_at")
        )
        if stale_resolution:
            return {
                "class": "stale_metadata",
                "cause_code": "resolution_older_than_registry",
                "certainty": "verified",
                "hypotheses": [],
            }
        if builder_reason == _UNVERIFIED_SEMANTICS:
            hypotheses = [
                {
                    "code": "builder_reverification_stricter_than_registry",
                    "certainty": "probable",
                },
                {"code": "resolution_older_than_registry", "certainty": "probable"},
            ]
        else:
            hypotheses = [
                {"code": "builder_registry_lookup_mismatch", "certainty": "probable"},
            ]
        return {
            "class": "registry_mapping",
            "cause_code": "builder_registry_disagreement",
            "certainty": "probable",
            "hypotheses": hypotheses,
        }

    if domain == "internal_defect":
        return {
            "class": "unknown",
            "cause_code": "unclassified_resolver_state",
            "certainty": "unknown",
            "hypotheses": [
                {"code": "possible_code_defect", "certainty": "unknown"},
            ],
        }

    return {
        "class": "unknown",
        "cause_code": "unsupported_gap_code",
        "certainty": "unknown",
        "hypotheses": [],
    }


def _facts(row: dict[str, Any], *, now: datetime) -> list[dict[str, Any]]:
    """Observed facts only; every value comes from a stored column."""
    builder_status, builder_reason = _builder(row)
    facts: list[dict[str, Any]] = [
        {"code": "gap_code", "value": _text(row.get("gap_code")) or None},
        {"code": "gap_domain", "value": _text(row.get("gap_domain")) or None},
        {"code": "builder_status", "value": builder_status or None},
        {"code": "builder_reason", "value": builder_reason or None},
        {"code": "last_seen_at", "value": _iso(row.get("last_seen_at"))},
        {"code": "candidate_status", "value": _text(row.get("candidate_status")) or None},
    ]
    missing = _missing(row)
    if missing:
        facts.append(
            {
                "code": "missing_requirements",
                "value": [item["key"] for item in missing],
            }
        )
    if _text(row.get("registry_status")):
        facts.append(
            {
                "code": "registry_entry",
                "value": {
                    "status": _text(row.get("registry_status")),
                    "kind": _text(row.get("registry_kind")) or None,
                    "updated_at": _iso(row.get("registry_updated_at")),
                },
            }
        )
    observed = _text(row.get("capability_registry_fingerprint"))
    current = _text(row.get("current_registry_fingerprint"))
    if observed and current:
        facts.append(
            {
                "code": "observed_with_current_registry",
                "value": observed == current,
            }
        )
    rejection = _text(row.get("candidate_rejection_reason"))
    if rejection:
        facts.append({"code": "candidate_rejection_reason", "value": rejection})
    if _text(row.get("reextraction_status")):
        facts.append(
            {
                "code": "latest_reextraction",
                "value": {
                    "id": row.get("reextraction_id"),
                    "status": _text(row.get("reextraction_status")),
                    "attempt": row.get("reextraction_attempt"),
                    "error": _text(row.get("reextraction_error")) or None,
                },
            }
        )
    if _text(row.get("job_error")):
        facts.append({"code": "research_job_error", "value": _text(row.get("job_error"))})
    facts.append({"code": "paper_live_impact", "value": "none"})
    return [fact for fact in facts if fact.get("value") not in (None, "", [])]


def _active_job(row: dict[str, Any], *, now: datetime) -> dict[str, Any] | None:
    """A queued or leased persisted job for this case, or None."""
    if _text(row.get("reextraction_status")) == "queued":
        return {
            "kind": "schema_reextraction",
            "id": str(row.get("reextraction_id")),
            "status": "queued",
            "leased": False,
            "since": _iso(row.get("reextraction_created_at")),
        }
    status = _text(row.get("job_status"))
    if status in _ACTIVE_JOB_STATUSES:
        lease = _time(row.get("job_lease_until"))
        leased = bool(lease and lease > now and _text(row.get("job_worker_id")))
        return {
            "kind": "research_job",
            "id": _text(row.get("job_id")) or None,
            "status": status,
            "stage": _text(row.get("job_stage")) or None,
            "leased": leased,
            "worker_id": _text(row.get("job_worker_id")) or None,
            "lease_until": _iso(row.get("job_lease_until")),
            "since": _iso(row.get("job_updated_at")),
        }
    return None


def _workflow(
    row: dict[str, Any],
    problem: dict[str, Any],
    *,
    now: datetime,
    max_reextraction_attempts: int,
) -> dict[str, Any]:
    """The status the stored evidence proves, who acts next, and why."""
    problem_class = problem["class"]
    decision_fp = _text(row.get("decision_fingerprint"))
    approval_status = _text(row.get("approval_status"))
    approval_current = bool(approval_status) and (
        not decision_fp
        or _text(row.get("approval_decision_fingerprint")) == decision_fp
    )
    remediation = _text(row.get("remediation_event_type"))
    reextraction = _text(row.get("reextraction_status"))
    attempts = row.get("reextraction_attempt")
    candidate_status = _text(row.get("candidate_status"))
    active = _active_job(row, now=now)

    def result(
        status: str,
        owner: str,
        waiting_on: str,
        *,
        script: str | None = None,
        automatic: bool = False,
        reason: str | None = None,
    ) -> dict[str, Any]:
        return {
            "status": status,
            "bucket": BUCKET_OF_STATUS[status],
            "owner": owner,
            "waiting_on": waiting_on,
            "script": script,
            "automatic": automatic,
            "reason": reason,
            "active_job": active,
            "attempts": int(attempts) if attempts is not None else None,
            "max_attempts": max_reextraction_attempts,
            "retries_enabled": automatic,
            "approval_current": approval_current if approval_status else None,
        }

    if problem_class == "resolved":
        return result("resolved_verified", "none", "nothing")

    if problem["cause_code"] == SHORT_SIDE_CAUSE:
        # Waits for a product decision and development (short execution
        # and a short-capable backtest adapter); no script or worker step.
        return result(
            "needs_external_development", "operator", "short_side_execution"
        )
    if _text(row.get("candidate_parked_feature")) == SHORT_SIDE_FEATURE:
        # Another gap of a candidate parked for its side: nothing to do
        # until short execution exists (as for a closed candidate).
        return result("closed_no_action", "none", "candidate_parked_short_side")

    if approval_current and approval_status == "OPERATOR_REJECTED":
        return result("closed_no_action", "none", "operator_rejected")

    if active is not None:
        if active["kind"] == "research_job" and active["leased"]:
            return result("in_progress", "research_worker", "job_running", automatic=True)
        return result("queued", "research_worker", "job_queued", automatic=True)

    if _text(row.get("generation_status")) == "GENERATED_VERIFIED":
        # The feature was built; only a fresh observation proves the gap
        # is gone for this candidate.
        return result("awaiting_verification", "research_worker", "reobservation")

    if remediation == "remediation_blocked":
        return result(
            "blocked",
            "operator",
            "remediation_blocked",
            reason=_text(row.get("remediation_reason")) or None,
        )
    if reextraction == "failed":
        return result("failed", "developer", "reextraction_failed")
    if remediation == "remediation_queued" and reextraction == "completed":
        if _after(row.get("last_seen_at"), row.get("reextraction_completed_at")):
            return result("blocked", "developer", "remediation_did_not_resolve")
        return result("awaiting_verification", "research_worker", "reobservation")

    if candidate_status in _TERMINAL_CANDIDATE_STATUSES:
        # A rejected or archived candidate is not tested any more: the gap
        # is closed history, not a blocked problem.
        return result("closed_no_action", "none", "candidate_terminal")

    if approval_current and approval_status == "OPERATOR_APPROVED":
        if _text(row.get("requested_action")) == "REVIEW_FEATURE_SPEC":
            return result(
                "approved_waiting",
                "research_worker",
                "remediation_pickup",
                automatic=True,
            )
        return result("blocked", "developer", "approved_action_has_no_automation")

    if approval_current and approval_status == "PENDING_OPERATOR_APPROVAL":
        return result(
            "awaiting_approval",
            "operator",
            "operator_approval",
            script="backend/scripts/review_capability_approval_request.py",
        )

    if problem_class == "missing_definition":
        return result("needs_definition", "developer", "deterministic_definition")
    if problem_class in {
        "registry_mapping",
        "unknown",
        "code_defect",
    } or problem["cause_code"] == "primitive_missing":
        return result("needs_external_development", "developer", "developer_investigation")
    if problem_class == "incomplete_research_input":
        exhausted = attempts is not None and int(attempts) >= max_reextraction_attempts
        if exhausted:
            return result("blocked", "operator", "reextraction_attempts_exhausted")
        return result(
            "awaiting_automatic_step",
            "research_worker",
            "feature_builder_reextraction",
            automatic=True,
        )
    if problem_class == "stale_metadata":
        return result(
            "waiting_manual_step",
            "operator",
            "reobservation_backfill",
            script="backend/scripts/backfill_capability_gaps.py",
        )

    if not decision_fp:
        return result(
            "new",
            "operator",
            "b1_policy_decision",
            script="backend/scripts/generate_capability_operationalization_decisions.py",
        )
    if not approval_status:
        return result(
            "waiting_manual_step",
            "operator",
            "b2_approval_request",
            script="backend/scripts/generate_capability_approval_requests.py",
        )
    if approval_status == "AUTO_APPROVED":
        return result(
            "waiting_manual_step",
            "operator",
            "b3_feature_generation",
            script="backend/scripts/generate_capability_features.py",
        )
    if problem_class == "missing_external_data":
        return result("needs_external_development", "operator", "external_data_source")
    return result("blocked", "developer", "policy_blocked")


def _severity(problem_class: str, workflow: dict[str, Any], stale: bool) -> str:
    if problem_class == "resolved" or workflow["status"] in {
        "resolved_verified",
        "closed_no_action",
    }:
        return "none"
    if stale:
        return "low"
    if problem_class in {"unknown", "code_defect", "registry_mapping"}:
        return "high"
    return "medium"


_ACTION_BY_CAUSE = {
    "deterministic_definition_missing": "define_concept",
    "source_parameters_not_grounded": "reextract_source",
    "external_data_not_connected": "approve_external_data_source",
    "primitive_missing": "design_new_primitive",
    "feature_auto_buildable": "run_feature_generator",
    "feature_missing": "review_feature_spec",
    "feature_engine_capability_not_registered": "refresh_registry_and_reobserve",
    "resolution_older_than_registry": "refresh_registry_and_reobserve",
    "rule_definition_not_preserved": "reextract_source",
    "builder_registry_disagreement": "investigate_builder_registry",
    "unclassified_resolver_state": "investigate_resolver",
    "unsupported_gap_code": "investigate_resolver",
    SHORT_SIDE_CAUSE: "build_short_side_execution",
    "gap_resolved": "none",
}

# Problems whose fix needs a human decision about trading semantics or an
# external dependency; an AI code agent must not guess them.
NEVER_AUTO_REPAIR_CLASSES = {
    "missing_definition",
    "missing_external_data",
    "incomplete_research_input",
    "insufficient_test_history",
    "resolved",
}
# Causes that are never auto-repaired whatever their class.
NEVER_AUTO_REPAIR_CAUSES = {SHORT_SIDE_CAUSE}


def _source_label(row: dict[str, Any]) -> str | None:
    for key in ("source_title", "original_filename", "candidate_title"):
        value = _text(row.get(key))
        if value:
            return value
    return None


def evidence_fingerprint(row: dict[str, Any], problem: dict[str, Any]) -> str:
    """Identity of the evidence behind a diagnosis, without case ids.

    Two candidates with the same feature, cause and evidence share it, so
    an AI analysis written for one is reused for the other. Any change in
    the evidence (new gap code, builder reason, missing requirements or
    registry state) produces a new fingerprint.
    """
    builder_status, builder_reason = _builder(row)
    return _fingerprint(
        {
            "version": CAPABILITY_DIAGNOSIS_VERSION,
            "feature_key": _text(
                row.get("normalized_feature_key") or row.get("feature_key")
            ),
            "class": problem["class"],
            "cause_code": problem["cause_code"],
            "gap_code": _text(row.get("gap_code")),
            "builder_status": builder_status,
            "builder_reason": builder_reason,
            "missing": sorted(item["key"] for item in _missing(row)),
            "registry_status": _text(row.get("registry_status")),
            "registry_kind": _text(row.get("registry_kind")),
        }
    )


def diagnose_capability_case(
    row: dict[str, Any],
    *,
    now: datetime | None = None,
    max_reextraction_attempts: int = 3,
) -> dict[str, Any]:
    """The deterministic diagnosis of one stored capability gap row."""
    moment = now or _time(row.get("observed_at")) or datetime.now(timezone.utc)
    problem = classify_problem(row)
    workflow = _workflow(
        row,
        problem,
        now=moment,
        max_reextraction_attempts=max_reextraction_attempts,
    )
    last_seen = _time(row.get("last_seen_at"))
    stale = bool(
        last_seen
        and moment - last_seen > STALE_AFTER
        and workflow["status"] not in {"resolved_verified", "closed_no_action"}
    )
    severity = _severity(problem["class"], workflow, stale)
    candidate_id = _text(row.get("candidate_id"))
    feature_key = _text(row.get("normalized_feature_key") or row.get("feature_key"))
    builder_status, builder_reason = _builder(row)
    action = _ACTION_BY_CAUSE.get(problem["cause_code"], "investigate_resolver")
    candidate_closed = workflow["waiting_on"] == "candidate_terminal"
    candidate_parked = workflow["waiting_on"] == "candidate_parked_short_side"
    if candidate_closed:
        action = "candidate_closed"
    elif candidate_parked:
        action = "candidate_parked_short_side"
    auto_repair_blocked = (
        problem["class"] in NEVER_AUTO_REPAIR_CLASSES
        or problem["cause_code"] in NEVER_AUTO_REPAIR_CAUSES
    )

    return {
        "id": f"case:{candidate_id}:{feature_key}",
        "diagnosis_version": CAPABILITY_DIAGNOSIS_VERSION,
        "candidate_id": candidate_id or None,
        "candidate_title": _text(row.get("candidate_title")) or None,
        "candidate_status": _text(row.get("candidate_status")) or None,
        "source_id": _text(row.get("research_source_id")) or None,
        "source_label": _source_label(row),
        "source_url": _text(row.get("source_url")) or None,
        "feature_key": feature_key,
        "problem": {
            **problem,
            "severity": severity,
            "impact_code": (
                "candidate_closed"
                if candidate_closed
                else "candidate_parked_short_side"
                if candidate_parked
                else "short_side_candidate_parked"
                if problem["cause_code"] == SHORT_SIDE_CAUSE
                else "none"
                if severity == "none"
                else "blocks_candidate_research_validation"
            ),
        },
        "facts": _facts(row, now=moment),
        "action": {
            "code": action,
            "auto_repair_allowed_by_class": not auto_repair_blocked,
            "prompt_recommended": problem["class"] not in {"resolved"},
        },
        "workflow": workflow,
        "verification_code": (
            "none" if problem["class"] == "resolved" else "gap_reobserved_resolved"
        ),
        "stale": stale,
        "first_seen_at": _iso(row.get("first_seen_at")),
        "last_seen_at": _iso(row.get("last_seen_at")),
        "updated_at": _iso(
            row.get("remediation_at")
            or row.get("generation_created_at")
            or row.get("reextraction_created_at")
            or row.get("approval_created_at")
            or row.get("decision_created_at")
            or row.get("last_seen_at")
        ),
        "evidence_fingerprint": evidence_fingerprint(row, problem),
        "technical": {
            "gap_domain": _text(row.get("gap_domain")) or None,
            "gap_code": _text(row.get("gap_code")) or None,
            "gap_status": _text(row.get("gap_status")) or None,
            "builder_status": builder_status or None,
            "builder_reason": builder_reason or None,
            "classifier_version": _text(row.get("capability_classifier_version")) or None,
            "classifier_ref": CLASSIFIER_REF,
            "observation_fingerprint": _text(row.get("capability_observation_fingerprint")) or None,
            "registry_fingerprint": _text(row.get("capability_registry_fingerprint")) or None,
            "current_registry_fingerprint": _text(row.get("current_registry_fingerprint")) or None,
            "missing_requirements": _missing(row),
            "registry_entry": (
                {
                    "status": _text(row.get("registry_status")),
                    "kind": _text(row.get("registry_kind")) or None,
                    "updated_at": _iso(row.get("registry_updated_at")),
                    "verified_at": _iso(row.get("registry_verified_at")),
                }
                if _text(row.get("registry_status"))
                else None
            ),
            "decision": (
                {
                    "fingerprint": _text(row.get("decision_fingerprint")),
                    "build_disposition": _text(row.get("build_disposition")) or None,
                    "next_action": _text(row.get("next_action")) or None,
                    "reason_codes": _as_list(row.get("decision_reason_codes")),
                    "created_at": _iso(row.get("decision_created_at")),
                }
                if _text(row.get("decision_fingerprint"))
                else None
            ),
            "approval": (
                {
                    "request_fingerprint": _text(row.get("request_fingerprint")) or None,
                    "status": _text(row.get("approval_status")),
                    "requested_action": _text(row.get("requested_action")) or None,
                    "gate_reason": _text(row.get("gate_reason")) or None,
                    "current": workflow["approval_current"],
                    "reviewed_at": _iso(row.get("reviewed_at")),
                    "review_reason": _text(row.get("review_reason")) or None,
                    "created_at": _iso(row.get("approval_created_at")),
                }
                if _text(row.get("approval_status"))
                else None
            ),
            "remediation": (
                {
                    "event_type": _text(row.get("remediation_event_type")),
                    "status": _text(row.get("remediation_status")) or None,
                    "reason": _text(row.get("remediation_reason")) or None,
                    "at": _iso(row.get("remediation_at")),
                }
                if _text(row.get("remediation_event_type"))
                else None
            ),
            "generation": (
                {
                    "status": _text(row.get("generation_status")),
                    "created_at": _iso(row.get("generation_created_at")),
                }
                if _text(row.get("generation_status"))
                else None
            ),
            "reextraction": (
                {
                    "id": row.get("reextraction_id"),
                    "status": _text(row.get("reextraction_status")),
                    "reason": _text(row.get("reextraction_reason")) or None,
                    "attempt": row.get("reextraction_attempt"),
                    "error": _text(row.get("reextraction_error")) or None,
                    "created_at": _iso(row.get("reextraction_created_at")),
                    "completed_at": _iso(row.get("reextraction_completed_at")),
                }
                if _text(row.get("reextraction_status"))
                else None
            ),
            "research_job": (
                {
                    "id": _text(row.get("job_id")),
                    "status": _text(row.get("job_status")) or None,
                    "stage": _text(row.get("job_stage")) or None,
                    "attempt_count": row.get("job_attempt_count"),
                    "max_attempts": row.get("job_max_attempts"),
                    "worker_id": _text(row.get("job_worker_id")) or None,
                    "lease_until": _iso(row.get("job_lease_until")),
                    "error": _text(row.get("job_error")) or None,
                    "updated_at": _iso(row.get("job_updated_at")),
                }
                if _text(row.get("job_id"))
                else None
            ),
        },
    }


def status_rank(status: str) -> int:
    return _STATUS_RANK.get(status, len(_STATUS_RANK))
