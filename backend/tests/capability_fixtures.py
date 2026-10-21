"""Shared rows and issues for the Capability Center tests."""

from datetime import datetime, timedelta, timezone

from app.services.capability_dashboard import build_capability_dashboard_notices

NOW = datetime(2026, 10, 21, 12, 0, tzinfo=timezone.utc)
CANDIDATE_A = "11111111-1111-1111-1111-111111111111"
CANDIDATE_B = "33333333-3333-3333-3333-333333333333"
OWNER = "44444444-4444-4444-8444-444444444444"


def registry_mapping_row(**overrides):
    row = {
        "candidate_id": CANDIDATE_A,
        "candidate_title": "Support idea",
        "candidate_status": "needs_feature",
        "research_source_id": "22222222-2222-2222-2222-222222222222",
        "source_type": "youtube",
        "source_title": "Support video",
        "normalized_feature_key": "support_target_reached",
        "gap_status": "spec_ready",
        "gap_domain": "internal_defect",
        "gap_code": "REGISTRY_DISCOVERY_FAILURE",
        "ir_target": {
            "builder_status": "spec_ready",
            "builder_reason": "deterministic_semantics_not_yet_verified",
        },
        "missing_requirements": [
            {
                "key": "definition.support_target_reached",
                "type": "definition",
                "role": "deterministic_definition",
            }
        ],
        "decision_fingerprint": "d1",
        "build_disposition": "INTERNAL_FIX",
        "approval_status": "BLOCKED",
        "approval_decision_fingerprint": "d1",
        "requested_action": "FIX_INTERNAL_DEFECT",
        "first_seen_at": NOW - timedelta(days=2),
        "last_seen_at": NOW - timedelta(hours=3),
    }
    row.update(overrides)
    return row


def issue_from(*rows):
    return build_capability_dashboard_notices(list(rows), now=NOW)[0]
