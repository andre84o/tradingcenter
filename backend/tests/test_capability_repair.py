import json
from datetime import timedelta

import pytest
from capability_fixtures import NOW, OWNER, issue_from, registry_mapping_row

from app.services.capability_analysis import assess_repair, validate_analysis
from app.services.capability_dashboard import attach_repair_state
from app.services.capability_repair import (
    CapabilityRepairError,
    advance_repair_job,
    build_repair_job,
    check_repair_approval,
    diff_violations,
    repair_brief,
    running_release_sha,
)
from app.services.capability_repair_github import parse_pr_result


def _analysis(issue):
    answer = {
        "sammanfattning": "Rätta verifieringen.",
        "grundorsak": "x",
        "sakerhet": "probable",
        "stod": ["builder_reason"],
        "plan": {
            "steg": ["a"],
            "filer": ["backend/app/services/research_feature_builder.py"],
            "tester": ["t"],
        },
        "lamplig_for_automatisk_reparation": True,
        "risk": "low",
        "omfattning": "small",
    }
    analysis = validate_analysis(json.dumps(answer), issue=issue)
    return {
        **analysis,
        "id": "55555555-5555-4555-8555-555555555555",
        "evidence_fingerprint": issue["evidence_fingerprint"],
    }


def _ready():
    issue = issue_from(registry_mapping_row())
    analysis = _analysis(issue)
    assessment = assess_repair(analysis, issue=issue, agent_enabled=True, budget_usd=5)
    return issue, analysis, assessment


def test_current_plan_can_be_approved() -> None:
    issue, analysis, assessment = _ready()
    check_repair_approval(
        issue=issue,
        analysis=analysis,
        assessment=assessment,
        evidence_fingerprint=issue["evidence_fingerprint"],
        plan_fingerprint=analysis["plan_fingerprint"],
        agent_enabled=True,
    )


@pytest.mark.parametrize(
    "change, code",
    [
        ({"evidence_fingerprint": "old"}, "stale_evidence"),
        ({"plan_fingerprint": "old"}, "stale_plan"),
        ({"agent_enabled": False}, "agent_not_configured"),
        ({"analysis": None}, "no_valid_analysis"),
        ({"issue": None}, "issue_not_found"),
    ],
)
def test_stale_or_unconfigured_approvals_are_refused(change, code) -> None:
    issue, analysis, assessment = _ready()
    args = {
        "issue": issue,
        "analysis": analysis,
        "assessment": assessment,
        "evidence_fingerprint": issue["evidence_fingerprint"],
        "plan_fingerprint": analysis["plan_fingerprint"],
        "agent_enabled": True,
        **change,
    }
    with pytest.raises(CapabilityRepairError) as exc:
        check_repair_approval(**args)
    assert exc.value.code == code


def test_changed_evidence_makes_an_old_analysis_stale() -> None:
    issue, analysis, assessment = _ready()
    changed = issue_from(registry_mapping_row(missing_requirements=[]))
    with pytest.raises(CapabilityRepairError) as exc:
        check_repair_approval(
            issue=changed,
            analysis=analysis,
            assessment=assessment,
            evidence_fingerprint=changed["evidence_fingerprint"],
            plan_fingerprint=analysis["plan_fingerprint"],
            agent_enabled=True,
        )
    assert exc.value.code == "stale_analysis"


def test_definition_problem_cannot_be_approved_for_ai_fix() -> None:
    issue = issue_from(
        registry_mapping_row(gap_code="PATTERN_DEFINITION_MISSING", gap_domain="external_gap")
    )
    analysis = _analysis(issue)
    assessment = assess_repair(analysis, issue=issue, agent_enabled=True, budget_usd=5)
    with pytest.raises(CapabilityRepairError) as exc:
        check_repair_approval(
            issue=issue,
            analysis=analysis,
            assessment=assessment,
            evidence_fingerprint=issue["evidence_fingerprint"],
            plan_fingerprint=analysis["plan_fingerprint"],
            agent_enabled=True,
        )
    assert exc.value.code == "not_auto_repairable"


def test_job_binds_issue_plan_commit_scope_budget_and_operator() -> None:
    issue, analysis, _ = _ready()
    job = build_repair_job(
        issue=issue, analysis=analysis, operator_id=OWNER, base_commit="a" * 40, budget_usd=5
    )
    assert job["issue_id"] == issue["id"]
    assert job["plan_fingerprint"] == analysis["plan_fingerprint"]
    assert job["scope"]["merge_allowed"] is False
    assert job["scope"]["deploy_allowed"] is False
    assert job["scope"]["production_secrets"] is False
    assert "Bash" not in " ".join(job["scope"]["allowed_tools"])
    same = build_repair_job(
        issue=issue, analysis=analysis, operator_id=OWNER, base_commit="a" * 40, budget_usd=5
    )
    assert same["approval_fingerprint"] == job["approval_fingerprint"]
    other = build_repair_job(
        issue=issue, analysis=analysis, operator_id=OWNER, base_commit="b" * 40, budget_usd=5
    )
    assert other["approval_fingerprint"] != job["approval_fingerprint"]
    with pytest.raises(CapabilityRepairError):
        build_repair_job(issue=issue, analysis=analysis, operator_id="", base_commit=None, budget_usd=5)


def test_brief_is_bounded_and_states_limits() -> None:
    issue, analysis, _ = _ready()
    job = {**build_repair_job(issue=issue, analysis=analysis, operator_id=OWNER, base_commit=None, budget_usd=5), "id": "j"}
    brief = repair_brief(job=job, issue=issue, analysis=analysis)
    assert "Ändra aldrig:" in brief
    assert "backend/app/services/*risk*" in brief
    assert "du committar, pushar, mergar och driftsätter inte" in brief
    assert len(brief) <= 20100


def test_diff_scope_violations() -> None:
    assert diff_violations(["backend/app/services/research_feature_builder.py"], max_files=6) == []
    problems = diff_violations(["backend/app/services/risk.py"] + [f"docs/x{i}.md" for i in range(6)], max_files=6)
    assert "outside_scope:backend/app/services/risk.py" in problems
    assert any(p.startswith("too_many_files") for p in problems)


def test_release_sha_comes_from_the_release_path() -> None:
    sha = "c" * 40
    assert running_release_sha(f"/opt/tradingcenter/releases/{sha}/backend/app/x.py") == sha
    assert running_release_sha("/home/user/tradingcenter/backend/app/x.py") is None


# --- lifecycle ---------------------------------------------------------------


def _job(status, **extra):
    return {"id": "j", "status": status, **extra}


def test_dispatched_job_starts_running_then_creates_pr() -> None:
    updates, event, _ = advance_repair_job(
        _job("dispatched"), run={"id": 1, "status": "in_progress", "html_url": "u"}, pull=None,
        deployed=None, release_sha=None, issue=None,
    )
    assert updates["status"] == "running" and event == "run_started"
    updates, event, _ = advance_repair_job(
        _job("running"), run={"id": 1, "status": "completed", "conclusion": "success"},
        pull={"number": 9, "html_url": "pr", "state": "open", "files": ["a.py"], "tests": {"passed": True}},
        deployed=None, release_sha=None, issue=None,
    )
    assert updates["status"] == "pr_created" and event == "pr_created"
    assert updates["changed_files"] == ["a.py"]
    assert updates["tests"] == {"passed": True}


def test_run_without_pr_fails_once_without_retry() -> None:
    updates, event, _ = advance_repair_job(
        _job("running"), run={"id": 1, "status": "completed", "conclusion": "failure"}, pull=None,
        deployed=None, release_sha=None, issue=None,
    )
    assert updates["status"] == "failed" and event == "run_failed"


def test_pr_is_not_a_solution_until_merged_deployed_and_verified() -> None:
    updates, event, _ = advance_repair_job(
        _job("pr_created"), run=None, pull={"number": 9, "state": "open"},
        deployed=None, release_sha=None, issue=None,
    )
    assert "status" not in updates and event is None
    updates, event, _ = advance_repair_job(
        _job("pr_created"), run=None,
        pull={"number": 9, "state": "closed", "merged_at": "2026-10-22T10:00:00Z", "merge_commit_sha": "m" * 40},
        deployed=None, release_sha=None, issue=None,
    )
    assert updates["status"] == "merged" and event == "merged"
    updates, event, _ = advance_repair_job(
        _job("merged", merge_commit_sha="m" * 40), run=None, pull=None,
        deployed=False, release_sha="r" * 40, issue=None,
    )
    assert event is None
    updates, event, _ = advance_repair_job(
        _job("merged"), run=None, pull=None, deployed=True, release_sha="r" * 40, issue=None, now=NOW,
    )
    assert updates["status"] == "deployed" and updates["deployed_release_sha"] == "r" * 40


def test_closed_unmerged_pr_cancels() -> None:
    updates, event, _ = advance_repair_job(
        _job("pr_created"), run=None, pull={"number": 9, "state": "closed", "merged_at": None},
        deployed=None, release_sha=None, issue=None,
    )
    assert updates["status"] == "cancelled" and event == "pr_closed"


def test_verification_needs_a_resolved_observation_after_deploy() -> None:
    deployed_at = NOW - timedelta(hours=1)
    stale = issue_from(registry_mapping_row(last_seen_at=NOW - timedelta(hours=2)))
    _, event, _ = advance_repair_job(
        _job("deployed", deployed_at=deployed_at), run=None, pull=None, deployed=None,
        release_sha=None, issue=stale, now=NOW,
    )
    assert event is None  # not re-observed since the deploy
    persists = issue_from(registry_mapping_row(last_seen_at=NOW))
    updates, event, _ = advance_repair_job(
        _job("deployed", deployed_at=deployed_at), run=None, pull=None, deployed=None,
        release_sha=None, issue=persists, now=NOW,
    )
    assert updates["status"] == "failed" and event == "verification_failed"
    solved = issue_from(registry_mapping_row(last_seen_at=NOW, gap_domain="resolved", gap_code="RESOLVED"))
    updates, event, _ = advance_repair_job(
        _job("deployed", deployed_at=deployed_at), run=None, pull=None, deployed=None,
        release_sha=None, issue=solved, now=NOW,
    )
    assert updates["status"] == "verified" and event == "verified"


def test_pr_result_marker_is_parsed() -> None:
    body = 'text <!-- capability-repair-result {"changed_files": ["a.py"], "tests": {"passed": false}} -->'
    assert parse_pr_result(body)["changed_files"] == ["a.py"]
    assert parse_pr_result("no marker") == {}
    assert parse_pr_result("<!-- capability-repair-result {bad} -->") == {}


# --- dashboard integration ----------------------------------------------------


def _stored(issue, analysis):
    return {
        "id": analysis["id"],
        "status": "valid",
        "evidence_fingerprint": issue["evidence_fingerprint"],
        "summary": analysis["summary"],
        "root_cause": analysis["root_cause"],
        "root_cause_certainty": analysis["root_cause_certainty"],
        "plan": analysis["plan"],
        "plan_fingerprint": analysis["plan_fingerprint"],
        "assessment": {
            "supported_facts": analysis["supported_facts"],
            "ai_suitable_for_auto_repair": True,
            "risk": "low",
            "scope": "small",
        },
        "provider": "deepseek",
        "model": "deepseek-flash",
        "estimated_cost_usd": "0.0004",
    }


def test_eligible_issue_is_offered_only_when_agent_is_configured() -> None:
    issue, analysis, _ = _ready()
    offered = attach_repair_state(
        [dict(issue)], analyses={issue["evidence_fingerprint"]: _stored(issue, analysis)},
        jobs={}, agent_enabled=True, budget_usd=5,
    )[0]
    assert offered["workflow"]["status"] == "repair_offered"
    assert offered["analysis"]["plan_fingerprint"] == analysis["plan_fingerprint"]
    not_configured = attach_repair_state(
        [dict(issue)], analyses={issue["evidence_fingerprint"]: _stored(issue, analysis)},
        jobs={}, agent_enabled=False, budget_usd=5,
    )[0]
    assert not_configured["workflow"]["status"] == "needs_external_development"
    assert not_configured["assessment"]["agent_configured"] is False


def test_open_repair_job_drives_the_status() -> None:
    issue, analysis, _ = _ready()
    job = {
        "id": "j1",
        "issue_id": issue["id"],
        "status": "pr_created",
        "evidence_fingerprint": issue["evidence_fingerprint"],
        "pr_url": "https://github.com/x/pull/1",
    }
    out = attach_repair_state(
        [dict(issue)], analyses={}, jobs={issue["id"]: job}, agent_enabled=True, budget_usd=5
    )[0]
    assert out["workflow"]["status"] == "awaiting_merge"
    assert out["workflow"]["bucket"] == "pr"
    assert out["repair"]["pr_url"].endswith("/pull/1")


def test_failed_job_for_older_evidence_does_not_block_the_new_issue() -> None:
    issue, _, _ = _ready()
    job = {"id": "j1", "issue_id": issue["id"], "status": "failed", "evidence_fingerprint": "older"}
    out = attach_repair_state(
        [dict(issue)], analyses={}, jobs={issue["id"]: job}, agent_enabled=True, budget_usd=5
    )[0]
    assert out["workflow"]["status"] != "failed"
    assert out["repair"]["status"] == "failed"
