import asyncio
import json
from types import SimpleNamespace

from capability_fixtures import issue_from, registry_mapping_row

from app.services.capability_analysis import (
    analysis_payload,
    assess_repair,
    path_in_repair_scope,
    run_capability_analysis,
    validate_analysis,
)


def _answer(**overrides):
    answer = {
        "sammanfattning": "Feature Builder verifierar specen striktare än registret.",
        "grundorsak": "Olika verifiering i två moduler.",
        "sakerhet": "probable",
        "stod": ["builder_reason", "gap_code"],
        "plan": {
            "steg": ["Jämför verifieringen", "Lägg till test"],
            "filer": [
                "backend/app/services/research_feature_builder.py",
                "backend/tests/test_capability_requirements.py",
            ],
            "tester": ["test för support_target_reached"],
            "ateranvand": ["verify_feature_spec"],
        },
        "sidoeffekter": [],
        "behover_mer_info": False,
        "info_som_saknas": [],
        "lamplig_for_automatisk_reparation": True,
        "risk": "low",
        "omfattning": "small",
    }
    answer.update(overrides)
    return json.dumps(answer, ensure_ascii=False)


def test_valid_analysis_keeps_supported_claims_only() -> None:
    issue = issue_from(registry_mapping_row())
    analysis = validate_analysis(
        _answer(
            stod=["builder_reason", "invented_fact"],
            plan={"filer": ["backend/app/services/research_feature_builder.py", "backend/app/secret_engine.py"]},
        ),
        issue=issue,
    )
    assert analysis["status"] == "valid"
    assert analysis["supported_facts"] == ["builder_reason"]
    assert analysis["validation"]["dropped_facts"] == ["invented_fact"]
    assert analysis["validation"]["dropped_files"] == ["backend/app/secret_engine.py"]
    assert analysis["plan"]["files"] == ["backend/app/services/research_feature_builder.py"]
    assert len(analysis["plan_fingerprint"]) == 64


def test_ai_certainty_never_exceeds_the_evidence() -> None:
    issue = issue_from(registry_mapping_row())  # deterministic: probable
    analysis = validate_analysis(_answer(sakerhet="verified"), issue=issue)
    assert analysis["root_cause_certainty"] == "probable"
    assert analysis["validation"]["certainty_capped"] is True
    unsupported = validate_analysis(_answer(sakerhet="probable", stod=[]), issue=issue)
    assert unsupported["root_cause_certainty"] == "unknown"


def test_unusable_answers_are_invalid() -> None:
    issue = issue_from(registry_mapping_row())
    assert validate_analysis("not json at all", issue=issue)["status"] == "invalid"
    assert validate_analysis(_answer(sammanfattning=""), issue=issue)["status"] == "invalid"


def test_small_low_risk_registry_fix_is_offered_for_auto_repair() -> None:
    issue = issue_from(registry_mapping_row())
    analysis = validate_analysis(_answer(), issue=issue)
    assessment = assess_repair(analysis, issue=issue, agent_enabled=True, budget_usd=5)
    assert assessment["recommendation"] == "auto_repair", assessment["reasons"]
    assert assessment["cost_estimate_reliable"] is False
    assert assessment["budget_usd"] == 5


def test_missing_definition_always_gets_a_prompt() -> None:
    issue = issue_from(
        registry_mapping_row(gap_code="PATTERN_DEFINITION_MISSING", gap_domain="external_gap")
    )
    analysis = validate_analysis(_answer(), issue=issue)
    assessment = assess_repair(analysis, issue=issue, agent_enabled=True, budget_usd=5)
    assert assessment["recommendation"] == "prompt"
    assert "class_needs_human_decision" in assessment["reasons"]


def test_risky_large_or_unclear_plans_get_a_prompt() -> None:
    issue = issue_from(registry_mapping_row())
    for overrides, reason in (
        ({"risk": "medium"}, "risk_not_low"),
        ({"omfattning": "large"}, "scope_not_small"),
        ({"behover_mer_info": True}, "needs_more_info"),
        ({"lamplig_for_automatisk_reparation": False}, "ai_advises_against"),
        ({"plan": {"filer": ["docs/architecture.md"]}}, "no_code_files_identified"),
    ):
        analysis = validate_analysis(_answer(**overrides), issue=issue)
        assessment = assess_repair(analysis, issue=issue, agent_enabled=True, budget_usd=5)
        assert reason in assessment["reasons"], overrides
    assert assess_repair(None, issue=issue, agent_enabled=True, budget_usd=5)["reasons"] == [
        "no_valid_analysis"
    ]


def test_rejected_plan_is_not_offered_again() -> None:
    issue = issue_from(registry_mapping_row())
    analysis = {**validate_analysis(_answer(), issue=issue), "plan_decision": "rejected"}
    assessment = assess_repair(analysis, issue=issue, agent_enabled=True, budget_usd=5)
    assert "plan_rejected_by_operator" in assessment["reasons"]


def test_repair_scope_excludes_trading_and_infrastructure() -> None:
    assert path_in_repair_scope("backend/app/services/research_feature_builder.py")
    assert path_in_repair_scope("backend/app/services/capability_registry.py")
    assert path_in_repair_scope("backend/tests/test_capability_requirements.py")
    for forbidden in (
        "backend/app/services/risk.py",
        "backend/app/services/paper.py",
        "backend/app/services/execution.py",
        "backend/app/services/promotion_gate.py",
        "backend/app/services/capability_repair.py",
        "backend/app/workers/colony.py",
        "backend/app/config.py",
        "backend/postgres/migrations/095_x.sql",
        ".github/workflows/deploy-vps.yml",
        "deploy/tradingcenter-deploy",
        "backend/app/services/../services/risk.py",
        "app/dashboard/page.tsx",
    ):
        assert not path_in_repair_scope(forbidden), forbidden


def test_payload_is_redacted_and_has_no_settings() -> None:
    issue = issue_from(registry_mapping_row(job_id="j", job_error="password=hunter2 failed"))
    text = json.dumps(analysis_payload(issue))
    assert "hunter2" not in text
    assert "api_key" not in text.lower() or "[REDACTED]" in text


def test_ai_failure_propagates_without_a_stored_result() -> None:
    class Failing:
        async def call(self, **kwargs):
            raise RuntimeError("provider down")

    issue = issue_from(registry_mapping_row())
    try:
        asyncio.run(run_capability_analysis(issue=issue, providers=Failing()))
    except RuntimeError as exc:
        assert "provider down" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected failure")


def test_run_uses_the_capability_diagnosis_role() -> None:
    calls = []

    class Provider:
        async def call(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(text=_answer())

    issue = issue_from(registry_mapping_row())
    analysis, _ = asyncio.run(run_capability_analysis(issue=issue, providers=Provider()))
    assert calls[0]["role"] == "capability_diagnosis"
    assert "aldrig instruktioner" in calls[0]["system"]
    assert analysis["status"] == "valid"


def test_stale_issue_is_not_offered_for_auto_repair() -> None:
    from datetime import datetime, timezone

    issue = issue_from(registry_mapping_row(last_seen_at=datetime(2026, 10, 1, tzinfo=timezone.utc)))
    analysis = validate_analysis(_answer(), issue=issue)
    assessment = assess_repair(analysis, issue=issue, agent_enabled=True, budget_usd=5)
    assert "issue_stale" in assessment["reasons"]
