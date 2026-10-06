from app.services.capability_dashboard import (
    build_capability_dashboard_notice,
    build_capability_dashboard_notices,
    build_capability_dashboard_summary,
)


def _row(**overrides):
    row = {
        "candidate_id": "11111111-1111-1111-1111-111111111111",
        "candidate_title": "YouTube idea",
        "research_source_id": "22222222-2222-2222-2222-222222222222",
        "source_type": "youtube",
        "source_title": "Strategy video",
        "normalized_feature_key": "supertrend_10_3",
        "gap_status": "pending",
        "gap_domain": "external_gap",
        "gap_code": "CAPABILITY_MISSING",
        "build_disposition": "NEEDS_APPROVAL",
        "next_action": "CONNECT_EXTERNAL_DATA",
        "approval_status": "PENDING_OPERATOR_APPROVAL",
        "requested_action": "CONNECT_EXTERNAL_DATA",
    }
    row.update(overrides)
    return row


def test_external_data_notice_is_plain_language_and_actionable() -> None:
    notice = build_capability_dashboard_notice(_row())

    assert notice["state"] == "decision"
    assert notice["requires_operator_action"] is True
    assert "extern datakälla" in notice["message_sv"]
    assert "PENDING_OPERATOR_APPROVAL" not in notice["message_sv"]
    assert notice["source_label"] == "Strategy video"


def test_auto_buildable_notice_does_not_require_user_action() -> None:
    notice = build_capability_dashboard_notice(
        _row(
            build_disposition="AUTO_BUILDABLE",
            next_action="GENERATE_RESEARCH_FEATURE",
            approval_status="AUTO_APPROVED",
            requested_action="GENERATE_RESEARCH_FEATURE",
        )
    )

    assert notice["state"] == "working"
    assert notice["requires_operator_action"] is False
    assert "automatiskt för Research" in notice["message_sv"]


def test_generated_feature_notice_is_done() -> None:
    notice = build_capability_dashboard_notice(
        _row(
            generation_status="GENERATED_VERIFIED",
            generation_created_at="2026-10-06T10:00:00+00:00",
        )
    )

    assert notice["state"] == "done"
    assert notice["requires_operator_action"] is False
    assert "byggt och verifierat" in notice["message_sv"]


def test_internal_defect_is_described_as_code_problem() -> None:
    notice = build_capability_dashboard_notice(
        _row(
            gap_domain="internal_defect",
            build_disposition="INTERNAL_FIX",
            approval_status="BLOCKED",
        )
    )

    assert notice["state"] == "internal"
    assert notice["requires_operator_action"] is False
    assert "internt kodfel" in notice["message_sv"]
    assert "Koden behöver rättas" in notice["message_sv"]


def test_source_parameter_gap_explains_reextraction() -> None:
    notice = build_capability_dashboard_notice(
        _row(
            gap_code="SOURCE_PARAMETER_MISSING",
            build_disposition="CANNOT_BUILD",
            next_action="REEXTRACT_SOURCE",
            approval_status="BLOCKED",
        )
    )

    assert notice["state"] == "working"
    assert notice["requires_operator_action"] is False
    assert "läsa om källan" in notice["message_sv"]


def test_pattern_definition_is_separate_from_operator_attention() -> None:
    notice = build_capability_dashboard_notice(
        _row(
            normalized_feature_key="head_and_shoulders_pattern",
            gap_code="PATTERN_DEFINITION_MISSING",
            build_disposition="CANNOT_BUILD",
            next_action="DEFINE_DETERMINISTIC_CONCEPT",
            approval_status="BLOCKED",
        )
    )

    assert notice["state"] == "definition"
    assert notice["requires_operator_action"] is False
    assert notice["feature_name_sv"] == "huvud-och-axlar-mönster"
    assert "exakt och testbar definition" in notice["message_sv"]


def test_duplicate_feature_needs_are_grouped_across_candidates() -> None:
    rows = [
        _row(
            candidate_id="11111111-1111-1111-1111-111111111111",
            research_source_id="22222222-2222-2222-2222-222222222222",
            source_title="Head and Shoulders.jpg",
            normalized_feature_key="head_and_shoulders_pattern",
            gap_code="PATTERN_DEFINITION_MISSING",
            build_disposition="CANNOT_BUILD",
            next_action="DEFINE_DETERMINISTIC_CONCEPT",
            approval_status="BLOCKED",
        ),
        _row(
            candidate_id="33333333-3333-3333-3333-333333333333",
            research_source_id="44444444-4444-4444-4444-444444444444",
            source_title="Pattern notes",
            normalized_feature_key="head_and_shoulders_pattern",
            gap_code="PATTERN_DEFINITION_MISSING",
            build_disposition="CANNOT_BUILD",
            next_action="DEFINE_DETERMINISTIC_CONCEPT",
            approval_status="BLOCKED",
        ),
    ]

    notices = build_capability_dashboard_notices(rows)

    assert len(notices) == 1
    assert notices[0]["id"] == "feature:head_and_shoulders_pattern"
    assert notices[0]["occurrence_count"] == 2
    assert notices[0]["source_labels"] == [
        "Head and Shoulders.jpg",
        "Pattern notes",
    ]


def test_summary_counts_exactly_five_human_statuses() -> None:
    notices = [
        {"state": "decision", "requires_operator_action": True},
        {"state": "definition", "requires_operator_action": False},
        {"state": "working", "requires_operator_action": False},
        {"state": "internal", "requires_operator_action": False},
        {"state": "done", "requires_operator_action": False},
    ]

    summary = build_capability_dashboard_summary(notices)

    assert summary == {
        "total": 5,
        "needs_decision": 1,
        "needs_definition": 1,
        "system_working": 1,
        "internal_error": 1,
        "done": 1,
    }


def test_cannot_build_without_safe_path_needs_operator_decision() -> None:
    notice = build_capability_dashboard_notice(
        _row(
            gap_domain="external_gap",
            gap_code="CAPABILITY_MISSING",
            build_disposition="CANNOT_BUILD",
            next_action="",
            requested_action="",
            approval_status="BLOCKED",
        )
    )

    assert notice["state"] == "decision"
    assert notice["requires_operator_action"] is True
    assert "beslut" in notice["message_sv"].lower()


def test_fallback_notice_is_system_working_not_observer_state() -> None:
    notice = build_capability_dashboard_notice(
        _row(
            gap_domain="external_gap",
            gap_code="CAPABILITY_MISSING",
            build_disposition="",
            next_action="",
            requested_action="",
            approval_status="",
        )
    )

    assert notice["state"] == "working"
    assert notice["requires_operator_action"] is False
    assert "automatiskt" in notice["message_sv"]
