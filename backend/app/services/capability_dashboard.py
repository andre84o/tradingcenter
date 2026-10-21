"""Capability Center: the dashboard view of capability gaps.

Builds the response of ``GET /v1/research/capability-notices``. Every stored
gap row becomes one traceable case (``capability_diagnosis``); cases with the
same feature *and* the same diagnosed cause form one issue, so ten
strategies that need the same feature show one card while different causes
for the same feature stay separate issues. Each issue keeps all its cases
with their own candidate, source, status and history.

Read-only. Texts are rendered by the dashboard from the returned codes.
"""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from typing import Any

from app.services.capability_analysis import assess_repair
from app.services.capability_diagnosis import (
    BUCKET_OF_STATUS,
    OVERVIEW_BUCKETS,
    diagnose_capability_case,
    status_rank,
)
from app.services.capability_repair import (
    OPEN_JOB_STATUSES,
    WORKFLOW_STATUS_OF_JOB,
    repair_view,
)


# Legacy five-state field kept for API compatibility; the dashboard reads
# ``workflow.status`` and ``workflow.bucket`` instead.
_LEGACY_STATE = {
    "resolved_verified": "done",
    "closed_no_action": "done",
    "needs_definition": "definition",
    "blocked": "internal",
    "failed": "internal",
    "in_progress": "working",
    "queued": "working",
    "approved_waiting": "working",
    "repair_approved": "working",
    "repair_running": "working",
    "pr_created": "working",
    "awaiting_merge": "working",
    "awaiting_deploy": "working",
    "awaiting_verification": "working",
}

_FEATURE_LABELS_SV = {
    "price settles beyond pattern": "pris stänger utanför mönstret",
    "flag origin stop level": "stoppnivå vid flaggans start",
    "resistance retest as support": "återtest av motstånd som stöd",
    "head and shoulders pattern": "huvud-och-axlar-mönster",
    "confirmed symmetrical triangle breakout": (
        "bekräftat utbrott ur symmetrisk triangel"
    ),
    "major multi year resistance level": (
        "större flerårig motståndsnivå"
    ),
    "repeated resistance rejection history": (
        "upprepade avvisningar vid motstånd"
    ),
    "neckline retest rejection": "avvisning vid återtest av neckline",
    "bull trap reversal confirmation": (
        "bekräftelse av vändning efter bull trap"
    ),
    "major resistance zone upper": (
        "övre gräns i större motståndszon"
    ),
    "major resistance level": "större motståndsnivå",
    "price at major resistance": "pris vid större motstånd",
    "measured move target reached": "uppmätt kursmål nått",
    "handle breakout": "utbrott ur handtaget",
    "new support level": "ny stödnivå",
    "price at resistance": "pris vid motstånd",
    "short side execution": "short-handel (short-sidans exekvering)",
}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _feature_name(value: Any) -> str:
    raw = _text(value)
    if not raw:
        return "den här funktionen"

    known_upper = {
        "rsi",
        "macd",
        "vwap",
        "atr",
        "ema",
        "sma",
        "ohlcv",
        "poc",
    }
    words = raw.replace("-", "_").split("_")
    formatted: list[str] = []
    for word in words:
        token = word.strip()
        if not token:
            continue
        formatted.append(
            token.upper()
            if token.lower() in known_upper
            else token
        )
    return " ".join(formatted) or raw


def _feature_name_sv(value: Any) -> str:
    base = _feature_name(value)
    translated = _FEATURE_LABELS_SV.get(base.lower())
    return translated or base




def _timestamp(value: Any) -> float:
    if isinstance(value, datetime):
        return value.timestamp()
    text = _text(value)
    if not text:
        return 0.0
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def issue_id(feature_key: str, problem_class: str, cause_code: str) -> str:
    digest = sha256(
        f"{feature_key}|{problem_class}|{cause_code}".encode("utf-8")
    ).hexdigest()
    return f"issue:{digest[:16]}"


def build_capability_cases(
    rows: list[dict[str, Any]],
    *,
    now: datetime | None = None,
    max_reextraction_attempts: int = 3,
) -> list[dict[str, Any]]:
    moment = now or datetime.now(timezone.utc)
    return [
        diagnose_capability_case(
            row,
            now=moment,
            max_reextraction_attempts=max_reextraction_attempts,
        )
        for row in rows
        if isinstance(row, dict)
    ]


def _case_order(case: dict[str, Any]) -> tuple[int, float]:
    return (
        status_rank(case["workflow"]["status"]),
        -_timestamp(case.get("updated_at")),
    )


def group_capability_cases(
    cases: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """One issue per feature and diagnosed cause, every case kept."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for case in cases:
        key = issue_id(
            case["feature_key"],
            case["problem"]["class"],
            case["problem"]["cause_code"],
        )
        groups.setdefault(key, []).append(case)

    issues: list[dict[str, Any]] = []
    for key, members in groups.items():
        members.sort(key=_case_order)
        lead = members[0]
        status_counts: dict[str, int] = {}
        for case in members:
            status = case["workflow"]["status"]
            status_counts[status] = status_counts.get(status, 0) + 1
        labels: list[str] = []
        for case in members:
            label = case.get("source_label")
            if label and label not in labels:
                labels.append(label)
        fingerprints = sorted({case["evidence_fingerprint"] for case in members})
        feature_key = lead["feature_key"]
        status = lead["workflow"]["status"]
        issues.append(
            {
                "id": key,
                "feature_key": feature_key,
                "feature_name": _feature_name(feature_key),
                "feature_name_sv": _feature_name_sv(feature_key),
                "problem": lead["problem"],
                "action": lead["action"],
                "workflow": lead["workflow"],
                "verification_code": lead["verification_code"],
                "evidence_fingerprint": lead["evidence_fingerprint"],
                "evidence_fingerprints": fingerprints,
                "facts": lead["facts"],
                "status_counts": status_counts,
                "case_count": len(members),
                "occurrence_count": len(members),
                "source_labels": labels,
                "source_label": labels[0] if labels else None,
                "stale": all(case["stale"] for case in members),
                "requires_operator_action": lead["workflow"]["owner"]
                in {"operator", "developer"},
                "state": _LEGACY_STATE.get(status, "decision"),
                "updated_at": max(
                    (case.get("updated_at") for case in members),
                    key=_timestamp,
                ),
                "cases": members,
            }
        )
    issues.sort(
        key=lambda issue: (
            status_rank(issue["workflow"]["status"]),
            issue["stale"],
            -_timestamp(issue.get("updated_at")),
            _text(issue.get("feature_name_sv")).lower(),
        )
    )
    return issues


def build_capability_dashboard_notices(
    rows: list[dict[str, Any]],
    *,
    now: datetime | None = None,
    max_reextraction_attempts: int = 3,
) -> list[dict[str, Any]]:
    return group_capability_cases(
        build_capability_cases(
            rows,
            now=now,
            max_reextraction_attempts=max_reextraction_attempts,
        )
    )


def build_capability_dashboard_summary(
    notices: list[dict[str, Any]],
) -> dict[str, Any]:
    """Issue counts per overview bucket plus the legacy state counts."""
    overview = {bucket: 0 for bucket in OVERVIEW_BUCKETS}
    cases = {bucket: 0 for bucket in OVERVIEW_BUCKETS}
    legacy = {
        "needs_decision": 0,
        "needs_definition": 0,
        "system_working": 0,
        "internal_error": 0,
        "done": 0,
    }
    legacy_key = {
        "decision": "needs_decision",
        "definition": "needs_definition",
        "working": "system_working",
        "internal": "internal_error",
        "done": "done",
    }
    stale = 0
    for notice in notices:
        overview[notice["workflow"]["bucket"]] += 1
        for case in notice.get("cases") or []:
            cases[case["workflow"]["bucket"]] += 1
        legacy[legacy_key[notice["state"]]] += 1
        stale += int(bool(notice.get("stale")))
    return {
        "total": len(notices),
        "case_total": sum(cases.values()),
        "overview": overview,
        "case_overview": cases,
        "stale": stale,
        **legacy,
    }


def _iso(value: Any) -> Any:
    return value.isoformat() if hasattr(value, "isoformat") else value


def analysis_view(row: dict[str, Any] | None) -> dict[str, Any] | None:
    """The API shape of a stored AI analysis."""
    if not row:
        return None
    assessment = row.get("assessment") or {}
    return {
        "id": str(row.get("id")),
        "status": row.get("status"),
        "evidence_fingerprint": row.get("evidence_fingerprint"),
        "summary": row.get("summary"),
        "root_cause": row.get("root_cause"),
        "root_cause_certainty": row.get("root_cause_certainty"),
        "plan": row.get("plan") or {},
        "plan_fingerprint": row.get("plan_fingerprint"),
        "plan_decision": row.get("plan_decision"),
        "supported_facts": assessment.get("supported_facts") or [],
        "side_effects": assessment.get("side_effects") or [],
        "needs_more_info": bool(assessment.get("needs_more_info")),
        "missing_info": assessment.get("missing_info") or [],
        "ai_suitable_for_auto_repair": bool(assessment.get("ai_suitable_for_auto_repair")),
        "risk": assessment.get("risk"),
        "scope": assessment.get("scope"),
        "validation": row.get("validation") or {},
        "provider": row.get("provider"),
        "model": row.get("model"),
        "estimated_cost_usd": str(row.get("estimated_cost_usd") or "0"),
        "trigger": row.get("trigger"),
        "created_at": _iso(row.get("created_at")),
    }


def attach_repair_state(
    issues: list[dict[str, Any]],
    *,
    analyses: dict[str, dict[str, Any]],
    jobs: dict[str, dict[str, Any]],
    agent_enabled: bool,
    budget_usd: float,
) -> list[dict[str, Any]]:
    """Add the stored AI analysis, the repair assessment and the repair job
    to each issue; a repair job for the current evidence sets the status."""
    for issue in issues:
        stored = analyses.get(issue["evidence_fingerprint"])
        view = analysis_view(stored)
        issue["analysis"] = view
        analysis_for_assessment = (
            {**(stored or {}), **(view or {})} if stored else None
        )
        assessment = assess_repair(
            analysis_for_assessment,
            issue=issue,
            agent_enabled=agent_enabled,
            budget_usd=budget_usd,
        )
        issue["assessment"] = assessment
        job = jobs.get(issue["id"])
        issue["repair"] = repair_view(job)
        job_status = str((job or {}).get("status") or "")
        current_job = bool(job) and (
            job_status in OPEN_JOB_STATUSES
            or job.get("evidence_fingerprint") == issue["evidence_fingerprint"]
        )
        mapped = WORKFLOW_STATUS_OF_JOB.get(job_status)
        if current_job and mapped and issue["workflow"]["status"] not in {
            "resolved_verified",
        }:
            issue["workflow"] = {
                **issue["workflow"],
                "status": mapped,
                "bucket": BUCKET_OF_STATUS[mapped],
                "owner": "code_agent" if mapped in {"repair_approved", "repair_running"} else (
                    "operator" if mapped in {"awaiting_merge", "awaiting_deploy"} else "research_worker"
                ),
                "waiting_on": f"repair_{job_status}",
                "automatic": mapped in {"repair_approved", "repair_running", "awaiting_verification"},
                "active_job": {
                    "kind": "capability_repair",
                    "id": str(job["id"]),
                    "status": job_status,
                    "leased": False,
                },
            }
        elif (
            assessment["auto_repair_eligible"]
            and agent_enabled
            and not (job and job_status in OPEN_JOB_STATUSES)
            and issue["workflow"]["status"] not in {"resolved_verified", "closed_no_action"}
        ):
            issue["workflow"] = {
                **issue["workflow"],
                "status": "repair_offered",
                "bucket": BUCKET_OF_STATUS["repair_offered"],
                "owner": "operator",
                "waiting_on": "repair_approval",
            }
        issue["state"] = _LEGACY_STATE.get(issue["workflow"]["status"], "decision")
        issue["requires_operator_action"] = issue["workflow"]["owner"] in {"operator", "developer"}
    issues.sort(
        key=lambda issue: (
            status_rank(issue["workflow"]["status"]),
            issue["stale"],
            -_timestamp(issue.get("updated_at")),
            _text(issue.get("feature_name_sv")).lower(),
        )
    )
    return issues
