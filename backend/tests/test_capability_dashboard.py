from datetime import datetime, timedelta, timezone

from app.services.capability_dashboard import (
    build_capability_dashboard_notices,
    build_capability_dashboard_summary,
)
from app.services.capability_diagnosis import (
    WORKFLOW_STATUSES,
    BUCKET_OF_STATUS,
    diagnose_capability_case,
)


NOW = datetime(2026, 10, 21, 12, 0, tzinfo=timezone.utc)
CANDIDATE_A = "11111111-1111-1111-1111-111111111111"
CANDIDATE_B = "33333333-3333-3333-3333-333333333333"


def _row(**overrides):
    row = {
        "candidate_id": CANDIDATE_A,
        "candidate_title": "YouTube idea",
        "candidate_status": "needs_feature",
        "research_source_id": "22222222-2222-2222-2222-222222222222",
        "source_type": "youtube",
        "source_title": "Strategy video",
        "normalized_feature_key": "supertrend_10_3",
        "gap_status": "pending",
        "gap_domain": "external_gap",
        "gap_code": "CAPABILITY_MISSING",
        "last_seen_at": NOW - timedelta(hours=2),
        "first_seen_at": NOW - timedelta(days=1),
        "missing_requirements": [
            {"key": "data_source.coinglass", "type": "capability", "role": "dependency"}
        ],
        "decision_fingerprint": "d1",
        "build_disposition": "NEEDS_APPROVAL",
        "next_action": "CONNECT_EXTERNAL_DATA",
        "approval_status": "PENDING_OPERATOR_APPROVAL",
        "approval_decision_fingerprint": "d1",
        "requested_action": "CONNECT_EXTERNAL_DATA",
    }
    row.update(overrides)
    return row


def _case(**overrides):
    return diagnose_capability_case(_row(**overrides), now=NOW)


# --- reference cases from the VPS (2026-10-06) ------------------------------


def _registry_discovery(feature, **overrides):
    return _row(
        normalized_feature_key=feature,
        gap_domain="internal_defect",
        gap_code="REGISTRY_DISCOVERY_FAILURE",
        gap_status="spec_ready",
        ir_target={
            "builder_status": "spec_ready",
            "builder_reason": "deterministic_semantics_not_yet_verified",
        },
        missing_requirements=[
            {"key": f"definition.{feature}", "type": "definition", "role": "deterministic_definition"}
        ],
        build_disposition="INTERNAL_FIX",
        next_action="FIX_INTERNAL_DEFECT",
        approval_status="BLOCKED",
        requested_action="FIX_INTERNAL_DEFECT",
        last_seen_at=datetime(2026, 10, 6, 9, 0, tzinfo=timezone.utc),
        **overrides,
    )


def test_support_target_reached_is_not_called_a_code_defect() -> None:
    case = diagnose_capability_case(
        _registry_discovery("support_target_reached"), now=NOW
    )
    assert case["problem"]["class"] == "registry_mapping"
    assert case["problem"]["class"] != "code_defect"
    assert case["problem"]["certainty"] == "probable"
    assert {h["code"] for h in case["problem"]["hypotheses"]} == {
        "builder_reverification_stricter_than_registry",
        "resolution_older_than_registry",
    }
    # Not re-observed for 15 days: stale, low severity, not "working".
    assert case["stale"] is True
    assert case["workflow"]["status"] == "needs_external_development"
    assert case["workflow"]["bucket"] != "working"
    assert case["workflow"]["active_job"] is None


def test_resistance_target_reached_is_stale_metadata_when_registry_is_newer() -> None:
    case = diagnose_capability_case(
        _registry_discovery(
            "resistance_target_reached",
            registry_status="verified",
            registry_kind="derived",
            registry_updated_at=datetime(2026, 10, 8, tzinfo=timezone.utc),
        ),
        now=NOW,
    )
    assert case["problem"]["class"] == "stale_metadata"
    assert case["problem"]["cause_code"] == "resolution_older_than_registry"
    assert case["problem"]["certainty"] == "verified"
    assert any(f["code"] == "registry_entry" for f in case["facts"])


def test_triangle_midline_is_missing_research_input_not_a_code_defect() -> None:
    case = diagnose_capability_case(
        _row(
            normalized_feature_key="triangle_midline",
            gap_domain="internal_defect",
            gap_code="RESOLVER_MAPPING_FAILURE",
            gap_status="reextract_required",
            ir_target={
                "builder_status": "reextract_required",
                "builder_reason": (
                    "feature_support_exists_but_original_rule_definition_"
                    "was_not_preserved"
                ),
            },
            missing_requirements=[],
            build_disposition="INTERNAL_FIX",
            approval_status="BLOCKED",
            requested_action="FIX_INTERNAL_DEFECT",
        ),
        now=NOW,
    )
    assert case["problem"]["class"] == "incomplete_research_input"
    assert case["problem"]["cause_code"] == "rule_definition_not_preserved"
    assert case["action"]["code"] == "reextract_source"
    # Trading semantics are never guessed by a code agent.
    assert case["action"]["auto_repair_allowed_by_class"] is False
    assert case["workflow"]["status"] == "awaiting_automatic_step"
    assert case["workflow"]["owner"] == "research_worker"


def test_unexplained_internal_defect_is_unknown_cause() -> None:
    case = _case(
        gap_domain="internal_defect",
        gap_code="RESOLVER_MAPPING_FAILURE",
        ir_target={"builder_status": "pending", "builder_reason": "other"},
        missing_requirements=[],
        approval_status="BLOCKED",
    )
    assert case["problem"]["class"] == "unknown"
    assert case["problem"]["certainty"] == "unknown"
    assert case["problem"]["hypotheses"][0]["code"] == "possible_code_defect"


def test_missing_definition_is_definition_not_defect() -> None:
    case = _case(
        gap_code="PATTERN_DEFINITION_MISSING",
        build_disposition="CANNOT_BUILD",
        next_action="DEFINE_DETERMINISTIC_CONCEPT",
        approval_status="BLOCKED",
        missing_requirements=[],
    )
    assert case["problem"]["class"] == "missing_definition"
    assert case["workflow"]["status"] == "needs_definition"
    assert case["action"]["auto_repair_allowed_by_class"] is False


def test_external_data_waits_on_operator_approval() -> None:
    case = _case()
    assert case["problem"]["class"] == "missing_external_data"
    assert case["workflow"]["status"] == "awaiting_approval"
    assert case["workflow"]["owner"] == "operator"
    assert case["workflow"]["script"].endswith("review_capability_approval_request.py")


# --- "Pågår" only with a verified active job --------------------------------


def test_auto_buildable_is_not_in_progress_without_a_job() -> None:
    case = _case(
        missing_requirements=[
            {"key": "feature.supertrend_10_3", "type": "capability", "role": "target"}
        ],
        build_disposition="AUTO_BUILDABLE",
        next_action="GENERATE_RESEARCH_FEATURE",
        approval_status="AUTO_APPROVED",
        requested_action="GENERATE_RESEARCH_FEATURE",
    )
    assert case["workflow"]["status"] == "waiting_manual_step"
    assert case["workflow"]["waiting_on"] == "b3_feature_generation"
    assert case["workflow"]["bucket"] != "working"


def test_operator_approval_of_unautomated_action_is_blocked_not_working() -> None:
    case = _case(approval_status="OPERATOR_APPROVED")
    assert case["workflow"]["status"] == "blocked"
    assert case["workflow"]["waiting_on"] == "approved_action_has_no_automation"


def test_approved_feature_spec_review_waits_for_worker_pickup() -> None:
    case = _case(
        approval_status="OPERATOR_APPROVED",
        requested_action="REVIEW_FEATURE_SPEC",
        missing_requirements=[
            {"key": "feature.supertrend_10_3", "type": "capability", "role": "target"}
        ],
    )
    assert case["workflow"]["status"] == "approved_waiting"
    assert case["workflow"]["active_job"] is None


def test_leased_research_job_is_in_progress() -> None:
    case = _case(
        job_id="j1",
        job_status="extracting_rules",
        job_worker_id="vps-research",
        job_lease_until=NOW + timedelta(minutes=5),
    )
    assert case["workflow"]["status"] == "in_progress"
    assert case["workflow"]["active_job"]["leased"] is True


def test_expired_lease_is_only_queued() -> None:
    case = _case(
        job_id="j1",
        job_status="extracting_rules",
        job_worker_id="vps-research",
        job_lease_until=NOW - timedelta(minutes=5),
    )
    assert case["workflow"]["status"] == "queued"
    assert case["workflow"]["active_job"]["leased"] is False


def test_queued_reextraction_is_queued_work() -> None:
    case = _case(reextraction_id=7, reextraction_status="queued", reextraction_attempt=1)
    assert case["workflow"]["status"] == "queued"
    assert case["workflow"]["active_job"]["kind"] == "schema_reextraction"


def test_registered_need_without_decision_is_new() -> None:
    case = _case(decision_fingerprint=None, approval_status=None, build_disposition=None)
    assert case["workflow"]["status"] == "new"
    assert case["workflow"]["waiting_on"] == "b1_policy_decision"


# --- "Löst" only with verified evidence ------------------------------------


def test_generated_feature_waits_for_verification_not_resolved() -> None:
    case = _case(generation_status="GENERATED_VERIFIED")
    assert case["workflow"]["status"] == "awaiting_verification"


def test_resolved_observation_is_resolved_verified() -> None:
    case = _case(gap_domain="resolved", gap_code="RESOLVED")
    assert case["workflow"]["status"] == "resolved_verified"
    assert case["problem"]["severity"] == "none"


def test_remediation_that_did_not_help_is_blocked() -> None:
    case = _case(
        remediation_event_type="remediation_queued",
        reextraction_status="completed",
        reextraction_completed_at=NOW - timedelta(hours=5),
        last_seen_at=NOW - timedelta(hours=1),
    )
    assert case["workflow"]["status"] == "blocked"
    assert case["workflow"]["waiting_on"] == "remediation_did_not_resolve"


def test_stale_approval_for_older_decision_is_not_current() -> None:
    case = _case(approval_decision_fingerprint="old", approval_status="OPERATOR_APPROVED")
    assert case["workflow"]["approval_current"] is False
    assert case["workflow"]["status"] != "approved_waiting"


def test_rejection_closes_without_action() -> None:
    case = _case(approval_status="OPERATOR_REJECTED")
    assert case["workflow"]["status"] == "closed_no_action"


def test_exhausted_reextractions_block() -> None:
    case = _case(
        gap_code="SOURCE_PARAMETER_MISSING",
        reextraction_status="completed",
        reextraction_attempt=3,
        approval_status=None,
    )
    assert case["workflow"]["status"] == "blocked"
    assert case["workflow"]["waiting_on"] == "reextraction_attempts_exhausted"


def test_every_status_has_a_bucket() -> None:
    assert set(WORKFLOW_STATUSES) == set(BUCKET_OF_STATUS)


def test_facts_are_separate_from_hypotheses_and_paper_is_untouched() -> None:
    case = diagnose_capability_case(_registry_discovery("support_target_reached"), now=NOW)
    codes = {fact["code"] for fact in case["facts"]}
    assert "builder_reason" in codes
    assert {"code": "paper_live_impact", "value": "none"} in case["facts"]
    assert all("certainty" not in fact for fact in case["facts"])


# --- grouping ---------------------------------------------------------------


def test_same_feature_same_cause_groups_with_traceable_cases() -> None:
    notices = build_capability_dashboard_notices(
        [
            _row(),
            _row(candidate_id=CANDIDATE_B, source_title="Second video", approval_status="OPERATOR_REJECTED"),
        ],
        now=NOW,
    )
    assert len(notices) == 1
    issue = notices[0]
    assert issue["case_count"] == 2
    assert {case["candidate_id"] for case in issue["cases"]} == {CANDIDATE_A, CANDIDATE_B}
    assert issue["status_counts"] == {"awaiting_approval": 1, "closed_no_action": 1}
    # The most actionable case leads the issue.
    assert issue["workflow"]["status"] == "awaiting_approval"
    assert issue["source_labels"] == ["Strategy video", "Second video"]


def test_same_feature_different_cause_stays_separate() -> None:
    notices = build_capability_dashboard_notices(
        [
            _row(),
            _row(
                candidate_id=CANDIDATE_B,
                gap_code="PATTERN_DEFINITION_MISSING",
                missing_requirements=[],
            ),
        ],
        now=NOW,
    )
    assert len(notices) == 2
    assert {n["problem"]["class"] for n in notices} == {
        "missing_external_data",
        "missing_definition",
    }


def test_shared_evidence_has_one_fingerprint_without_case_ids() -> None:
    a = diagnose_capability_case(_row(), now=NOW)
    b = diagnose_capability_case(_row(candidate_id=CANDIDATE_B), now=NOW)
    assert a["evidence_fingerprint"] == b["evidence_fingerprint"]
    c = diagnose_capability_case(_row(missing_requirements=[]), now=NOW)
    assert c["evidence_fingerprint"] != a["evidence_fingerprint"]


def test_summary_counts_issues_cases_and_legacy_keys() -> None:
    notices = build_capability_dashboard_notices(
        [
            _row(),
            _row(candidate_id=CANDIDATE_B, approval_status="OPERATOR_REJECTED"),
            _row(normalized_feature_key="rsi_div", gap_domain="resolved", gap_code="RESOLVED"),
        ],
        now=NOW,
    )
    summary = build_capability_dashboard_summary(notices)
    assert summary["total"] == 2
    assert summary["case_total"] == 3
    assert summary["overview"]["needs_you"] == 1
    assert summary["overview"]["resolved"] == 1
    assert summary["case_overview"]["closed"] == 1
    assert summary["needs_decision"] == 1
    assert summary["done"] == 1
    assert summary["system_working"] == 0


def test_empty_summary_has_every_bucket() -> None:
    summary = build_capability_dashboard_summary([])
    assert summary["total"] == 0
    assert set(summary["overview"]) == {
        "new", "needs_you", "working", "pr", "blocked", "resolved", "closed"
    }


def test_rejected_candidate_is_closed_not_blocked() -> None:
    case = _case(
        gap_code="SOURCE_PARAMETER_MISSING",
        candidate_status="rejected",
        candidate_rejection_reason="insufficient_source_evidence",
        approval_status=None,
    )
    assert case["workflow"]["status"] == "closed_no_action"
    assert case["workflow"]["bucket"] == "closed"
    assert case["workflow"]["owner"] == "none"
    assert case["workflow"]["waiting_on"] == "candidate_terminal"
    assert case["action"]["code"] == "candidate_closed"
    assert case["problem"]["severity"] == "none"
    assert case["problem"]["impact_code"] == "candidate_closed"


def test_open_case_leads_an_issue_with_closed_cases() -> None:
    notices = build_capability_dashboard_notices(
        [
            _row(gap_code="SOURCE_PARAMETER_MISSING", candidate_status="rejected", approval_status=None),
            _row(candidate_id=CANDIDATE_B, gap_code="SOURCE_PARAMETER_MISSING", approval_status=None),
        ],
        now=NOW,
    )
    assert notices[0]["workflow"]["status"] == "awaiting_automatic_step"
    assert notices[0]["status_counts"] == {"awaiting_automatic_step": 1, "closed_no_action": 1}


def test_blocked_remediation_carries_its_stored_reason() -> None:
    case = _case(
        approval_status="OPERATOR_APPROVED",
        requested_action="REVIEW_FEATURE_SPEC",
        remediation_event_type="remediation_blocked",
        remediation_reason="rejected_candidate_not_remediable",
    )
    assert case["workflow"]["status"] == "blocked"
    assert case["workflow"]["reason"] == "rejected_candidate_not_remediable"


def test_bull_trap_sequence_needs_source_history_not_a_new_primitive() -> None:
    case = _case(
        normalized_feature_key="bull_trap_sequence",
        candidate_id="c341e049-7217-5e14-9bfb-b4aec4fb03ed",
        candidate_status="rejected",
        candidate_rejection_reason="long_only_spot_adapter",
        gap_status="reextract_required",
        ir_target={
            "builder_status": "reextract_required",
            "builder_reason": (
                "feature_engine_v2_requires_source_grounded_history_spec"
            ),
        },
        missing_requirements=[
            {
                "key": "feature.bull_trap_sequence",
                "type": "capability",
                "role": "target",
            }
        ],
        registry_status="proposed",
        registry_kind="proposed",
        capability_registry_fingerprint="observation-registry",
        current_registry_fingerprint="current-registry",
        approval_status="OPERATOR_APPROVED",
        requested_action="REVIEW_FEATURE_SPEC",
        remediation_event_type="remediation_blocked",
        remediation_reason="rejected_candidate_not_remediable",
    )
    assert case["problem"] == {
        "class": "incomplete_research_input",
        "cause_code": "source_parameters_not_grounded",
        "certainty": "verified",
        "hypotheses": [],
        "severity": "medium",
        "impact_code": "blocks_candidate_research_validation",
    }
    assert case["action"]["auto_repair_allowed_by_class"] is False
    assert case["action"]["code"] == "reextract_source"
    assert case["workflow"]["status"] == "blocked"
    assert case["workflow"]["reason"] == "rejected_candidate_not_remediable"
    assert case["verification_code"] == "gap_reobserved_resolved"
    assert {"code": "observed_with_current_registry", "value": False} in case["facts"]
    assert {"code": "paper_live_impact", "value": "none"} in case["facts"]


def test_other_target_capability_gaps_keep_missing_capability_diagnosis() -> None:
    case = _case(
        normalized_feature_key="unimplemented_indicator",
        missing_requirements=[
            {
                "key": "feature.unimplemented_indicator",
                "type": "capability",
                "role": "target",
            }
        ],
        gap_status="spec_ready",
        ir_target={
            "builder_status": "spec_ready",
            "builder_reason": "generated_spec_requires_engine_support",
        },
    )
    assert case["problem"]["class"] == "missing_capability"
    assert case["problem"]["cause_code"] == "feature_missing"
