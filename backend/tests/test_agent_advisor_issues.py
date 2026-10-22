"""Strategy Advisor issue ledger: identity, evidence labels, routing,
verification, reopening, AI validation, prompt and synthesis grounding.

Pure tests (no database, no AI provider). The PostgreSQL behaviour (no
duplicates, concurrent approvals, analysis markers) is in
test_agent_advisor_issue_repository.py.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.config import Settings
from app.services import agent_advisor_issues as issues
from app.services.agent_advisor_ai import validate_synthesis
from app.services.agent_advisor_issue_ai import (
    ANALYSIS_PROMPT_VERSION,
    issue_facts,
    run_issue_analysis,
    validate_issue_analysis,
)
from app.services.agent_advisor_issue_prompt import build_issue_prompt


NOW = datetime(2026, 10, 22, 12, 0, tzinfo=timezone.utc)
AGENT = "11111111-1111-1111-1111-111111111111"
OTHER_AGENT = "22222222-2222-2222-2222-222222222222"
SECTIONS = {
    name: {"available": True}
    for name in (
        "agents", "risk_evaluations", "decisions", "decision_scores", "intelligence", "reachability",
        "executions", "outcomes", "learning_analyses", "inactivity_periods", "autonomy_runs",
        "challenger_states", "promotion_decisions", "research_recommendations", "hypothesis_outcomes",
        "validation_runs",
    )
}


def _finding(code, *, severity="warning", category="flow", scope=None, evidence=None, tier=None):
    scope = scope or {"type": "system", "unit": "tradingcenter-colony.service"}
    return {
        "id": f"{code}:{scope.get('agent_id') or scope.get('unit') or scope.get('component')}",
        "code": code,
        "severity": severity,
        "category": category,
        "scope": scope,
        "title": {"sv": code, "en": code.replace("_", " ")},
        "detail": {"sv": "d", "en": f"detail of {code}"},
        "action": {"sv": "a", "en": f"action for {code}"},
        "evidence": evidence or {},
        "evidence_strength": None,
        "hypothesis_family": None,
        "validation_path": None,
        "evidence_tier": tier,
        "problem_domain": None,
    }


def _agent_scope(agent_id=AGENT, version="sv-1", genome="g-1"):
    return {
        "type": "agent", "agent_id": agent_id, "agent_number": 3, "lineage": "momentum-day",
        "symbol": None, "strategy_version_id": version, "genome_fingerprint": genome,
    }


def _agent_row(agent_id=AGENT, **overrides):
    row = {
        "agent_id": agent_id, "agent_number": 3, "lineage": "momentum-day",
        "strategy_version_id": "sv-1", "genome_fingerprint": "g-1", "execution_halted": False,
        "evaluations": 40, "buy_requests": 0, "approved_entries": 0, "filled_buy_decisions": 0,
        "outcomes": 0, "excluded_historical_outcomes": 0, "recommendations": [], "root_cause": {"classification": "weak_signal", "blockers": []},
        "inactivity": None, "process": None, "genome_identity": {"legacy": False},
        "evidence_status": {
            "sufficient_for_no_trade_analysis": True, "sufficient_for_profitability_analysis": False,
            "decisions_in_window": 40, "closed_outcomes_in_window": 0,
        },
    }
    row.update(overrides)
    return row


def _report(findings, agents=None, sections=None, fingerprint="report-fp"):
    return {
        "version": "agent-strategy-advisor-v2",
        "window": {"decision_hours": 24, "outcome_days": 30, "inactivity_window_days": 90},
        "findings": findings,
        "agents": agents if agents is not None else [_agent_row()],
        "evidence_sections": sections if sections is not None else dict(SECTIONS),
        "evidence_fingerprint": fingerprint,
    }


def _step(existing, report, evidence, *, now, action=None):
    observed = issues.observe_report(report)
    key = existing["issue_key"] if existing else next(iter(observed))
    result = issues.reconcile_issue(
        existing=existing, candidate=observed.get(key), open_action=action,
        report=report, evidence=evidence, now=now,
    )
    row = dict(result["row"])
    row.setdefault("id", "issue-1")
    return row, result


WORKER = _finding("worker_unhealthy", severity="critical", scope={"type": "system", "unit": "tradingcenter-colony.service"},
                  evidence={"unit": "tradingcenter-colony.service", "status": "failed"})
UNHEALTHY = {"workers": [{"unit": "tradingcenter-colony.service", "status": "failed"}]}
HEALTHY = {"workers": [{"unit": "tradingcenter-colony.service", "status": "healthy"}]}


# -- identity ---------------------------------------------------------------


def test_identity_is_stable_and_separates_agent_component_and_strategy_version() -> None:
    key, identity = issues.issue_identity(WORKER)
    again, _ = issues.issue_identity(json.loads(json.dumps(WORKER)) | {"evidence": {"status": "degraded"}})
    assert key == again and key.startswith("advisor-issue:")
    assert identity["problem_type"] == "worker_unhealthy"
    other_unit = _finding("worker_unhealthy", scope={"type": "system", "unit": "tradingcenter-quant.service"})
    assert issues.issue_identity(other_unit)[0] != key
    one = _finding("score_never_reaches_threshold", category="no_trades", scope=_agent_scope())
    new_version = _finding("score_never_reaches_threshold", category="no_trades", scope=_agent_scope(version="sv-2", genome="g-2"))
    other_agent = _finding("score_never_reaches_threshold", category="no_trades", scope=_agent_scope(agent_id=OTHER_AGENT))
    keys = {issues.issue_identity(item)[0] for item in (one, new_version, other_agent)}
    assert len(keys) == 3


def test_repeated_diagnosis_updates_one_issue_without_duplicates() -> None:
    report = _report([WORKER])
    row, result = _step(None, report, UNHEALTHY, now=NOW)
    assert result["created"] and row["status"] == issues.AWAITING_APPROVAL
    assert [event["event_type"] for event in result["events"]] == ["opened"]
    observed = issues.observe_report(_report([WORKER]))
    assert list(observed) == [row["issue_key"]]
    row2, result2 = _step(row, report, UNHEALTHY, now=NOW + timedelta(minutes=5))
    assert not result2["created"]
    assert row2["observation_count"] == 2 and row2["first_observed_at"] == NOW
    assert row2["last_observed_at"] == NOW + timedelta(minutes=5)


def test_positive_and_contextual_findings_are_not_issues() -> None:
    report = _report([
        _finding("agent_profitable", category="profitability", scope=_agent_scope()),
        _finding("historical_strategy_outcomes_excluded", category="profitability", scope=_agent_scope()),
    ])
    assert issues.observe_report(report) == {}


# -- evidence labels and completeness -----------------------------------------


def test_evidence_label_separates_facts_patterns_hypotheses_and_small_samples() -> None:
    assert issues.evidence_label(WORKER, agent_row=None) == issues.LABEL_VERIFIED
    losing = _finding("agent_losing_money", category="profitability", scope=_agent_scope(), tier="statistically_supported")
    sufficient = _agent_row(evidence_status={"sufficient_for_profitability_analysis": True, "sufficient_for_no_trade_analysis": True})
    assert issues.evidence_label(losing, agent_row=sufficient) == issues.LABEL_OBSERVED
    small = _finding("agent_losing_money", category="profitability", scope=_agent_scope(), tier="observation")
    assert issues.evidence_label(small, agent_row=sufficient) == issues.LABEL_INSUFFICIENT
    # A severe finding with too few outcomes stays insufficient evidence.
    critical = _finding("agent_losing_money", severity="critical", category="profitability", scope=_agent_scope(), tier="indicative")
    assert issues.evidence_label(critical, agent_row=_agent_row()) == issues.LABEL_INSUFFICIENT
    pipeline = _finding("no_challengers", category="research", scope={"type": "system", "component": "challengers"})
    assert issues.evidence_label(pipeline, agent_row=None) == issues.LABEL_HYPOTHESIS


def test_completeness_is_reported_separately_from_severity() -> None:
    sections = dict(SECTIONS) | {"outcomes": {"available": False, "error": "timeout"}}
    report = _report([WORKER], sections=sections)
    candidate = next(iter(issues.observe_report(report).values()))
    assert candidate["severity"] == "critical"
    assert candidate["data_completeness"]["level"] == "partial"
    assert candidate["data_completeness"]["missing_sections"] == ["outcomes"]


def test_stale_label_after_a_day_without_observation() -> None:
    issue = {"status": issues.OPEN, "presence": issues.PRESENCE_UNAVAILABLE,
             "last_observed_at": NOW - timedelta(hours=30), "evidence_label": "VERIFIED"}
    assert issues.displayed_evidence_label(issue, now=NOW) == issues.LABEL_STALE
    issue["presence"] = issues.PRESENCE_OBSERVED
    assert issues.displayed_evidence_label(issue, now=NOW) == issues.LABEL_VERIFIED


# -- routing ----------------------------------------------------------------


def _candidate(finding, agents=None):
    return next(iter(issues.observe_report(_report([finding], agents=agents)).values()))


def test_each_problem_kind_goes_to_its_existing_component() -> None:
    assert _candidate(WORKER)["route"] == issues.ROUTE_SERVICE
    risk = _finding("entries_blocked_by_risk_guard", category="no_trades", scope=_agent_scope())
    assert _candidate(risk)["route"] == issues.ROUTE_MANUAL
    config = _finding("learning_worker_disabled", category="learning", scope={"type": "system", "component": "learning"})
    assert _candidate(config)["route"] == issues.ROUTE_MANUAL
    defect = _finding("halt_reason_constraint_mismatch", severity="critical", scope={"type": "system", "component": "schema"})
    assert _candidate(defect)["route"] == issues.ROUTE_CODE
    evidence = _finding("no_learning_evidence", category="learning", scope={"type": "system", "component": "learning"})
    assert _candidate(evidence)["route"] == issues.ROUTE_EVIDENCE
    losing = _finding("profit_giveback", category="profitability", scope=_agent_scope(), tier="indicative")
    assert _candidate(losing)["route"] == issues.ROUTE_LEARNING
    inactive = _finding("inactivity_legitimate_waiting", category="no_trades", scope=_agent_scope())
    assert _candidate(inactive)["route"] == issues.ROUTE_INACTIVITY


def _rec(status="not_queued", queueable=True, queue_enabled=True, blockers=()):
    return {
        "id": f"{AGENT}:test_lower_take_profit_rr:take_profit_rr:decrease",
        "code": "test_lower_take_profit_rr", "priority": 1, "root_cause_code": "profit_giveback",
        "problem_domain": "exit", "evidence_tier": "indicative", "title": {"en": "t"},
        "proposed_change": {"parameter": "take_profit_rr", "direction": "decrease"},
        "validation": {
            "mechanism": "autonomous_parameter_track", "status": status, "queueable": queueable,
            "queue_enabled": queue_enabled, "blockers": list(blockers), "run_id": "run-1" if status != "not_queued" else None,
            "hypothesis_identity_fingerprint": "hyp-1", "path": ["replay_runtime_faithful"],
        },
    }


def test_queueable_parameter_hypothesis_routes_to_research_validation() -> None:
    losing = _finding("profit_giveback", category="profitability", scope=_agent_scope(), tier="indicative")
    sufficient = {"sufficient_for_profitability_analysis": True, "sufficient_for_no_trade_analysis": True}
    candidate = _candidate(losing, agents=[_agent_row(recommendations=[_rec()], evidence_status=sufficient)])
    assert candidate["route"] == issues.ROUTE_RESEARCH
    assert candidate["action"]["approvable"]
    assert candidate["action"]["plan"]["recommendation_id"].endswith("take_profit_rr:decrease")
    assert "Champion activation stays a separate operator decision" in candidate["action"]["steps"]
    # Disabled queue: approval is blocked, not silently offered.
    blocked = _candidate(losing, agents=[_agent_row(recommendations=[_rec(queue_enabled=False)], evidence_status=sufficient)])
    assert not blocked["action"]["approvable"]
    assert "advisor_validation_queue_disabled" in blocked["action"]["blockers"]
    # A hypothesis that is already queued is linked, not queued twice.
    linked = _candidate(losing, agents=[_agent_row(recommendations=[_rec(status="running", queueable=False)], evidence_status=sufficient)])
    assert linked["route"] == issues.ROUTE_LINK
    row, _ = _step(None, _report([losing], agents=[_agent_row(recommendations=[_rec(status="running", queueable=False)], evidence_status=sufficient)]), {}, now=NOW)
    assert row["status"] == issues.FIX_IN_PROGRESS and row["status_reason"] == "handled_by_running_research_run"
    # A rejected hypothesis is not "handled elsewhere": the owning track keeps it.
    refuted = _candidate(losing, agents=[_agent_row(recommendations=[_rec(status="rejected", queueable=False)], evidence_status=sufficient)])
    assert refuted["route"] == issues.ROUTE_LEARNING


def test_risk_guard_issue_is_blocked_for_a_separate_manual_decision() -> None:
    risk = _finding("entries_blocked_by_risk_guard", category="no_trades", scope=_agent_scope())
    row, _ = _step(None, _report([risk]), {}, now=NOW)
    assert row["status"] == issues.BLOCKED
    assert row["status_reason"] == "separate_manual_decision_required"
    action = issues.action_for_issue(row)
    assert not action["requires_approval"] and not action["approvable"]
    assert action["safety"]["risk_guard_change"] is False


def test_code_defect_reuses_the_capability_repair_policy_without_widening_it() -> None:
    defect = _finding("halt_reason_constraint_mismatch", severity="critical", scope={"type": "system", "component": "schema"})
    action = _candidate(defect)["action"]
    assert action["requires_approval"] and action["approvable"]
    assert action["code_repair"]["auto_repair_allowed"] is False
    assert action["code_repair"]["reason"] == "files_outside_capability_repair_scope"
    assert action["safety"]["merge_to_main"] is False


def test_agent_issue_caused_by_an_unavailable_component_links_to_that_issue() -> None:
    component = _finding("component_unavailable", severity="critical", scope={"type": "system", "component": "macro"},
                         evidence={"blocked_agents": ["#3 momentum-day"]})
    agent_issue = _finding("agent_structurally_cannot_buy", severity="critical", category="no_trades", scope=_agent_scope())
    observed = issues.observe_report(_report([component, agent_issue]))
    component_key = issues.issue_identity(component)[0]
    agent_candidate = observed[issues.issue_identity(agent_issue)[0]]
    assert agent_candidate["route"] == issues.ROUTE_LINK
    assert agent_candidate["duplicate_of_key"] == component_key


def test_every_referenced_file_exists() -> None:
    root = Path(__file__).resolve().parents[2]
    for files in issues.FILES_BY_KIND.values():
        for path in files:
            assert (root / path).exists(), path
    for path in issues._ADVISOR_FILES:
        assert (root / path).exists(), path


# -- verification and lifecycle ----------------------------------------------


def test_positive_observations_resolve_only_after_repeated_clean_evidence() -> None:
    row, _ = _step(None, _report([WORKER]), UNHEALTHY, now=NOW)
    row, result = _step(row, _report([]), HEALTHY, now=NOW + timedelta(minutes=10))
    assert row["status"] == issues.VERIFYING and row["presence"] == issues.PRESENCE_CLEAN
    assert "verification_started" in [event["event_type"] for event in result["events"]]
    row, _ = _step(row, _report([]), HEALTHY, now=NOW + timedelta(minutes=20))
    assert row["status"] == issues.VERIFYING, "the minimum span is not reached yet"
    row, result = _step(row, _report([]), HEALTHY, now=NOW + timedelta(hours=1, minutes=15))
    assert row["status"] == issues.RESOLVED_VERIFIED and row["resolved_at"] is not None
    assert row["verification"]["basis"] == "worker_status_healthy"
    assert "resolved_verified" in [event["event_type"] for event in result["events"]]


def test_missing_source_never_resolves_an_issue() -> None:
    row, _ = _step(None, _report([WORKER]), UNHEALTHY, now=NOW)
    for minutes in (10, 90, 200):
        row, result = _step(row, _report([]), {"workers": None}, now=NOW + timedelta(minutes=minutes))
        assert row["status"] == issues.AWAITING_APPROVAL
        assert row["presence"] == issues.PRESENCE_UNAVAILABLE
    assert row["clean_observation_count"] == 0


def test_profitability_issue_that_only_left_the_window_stays_open() -> None:
    sufficient = {"sufficient_for_profitability_analysis": True, "sufficient_for_no_trade_analysis": True}
    losing = _finding("profit_giveback", category="profitability", scope=_agent_scope(), tier="indicative")
    agents = [_agent_row(outcomes=12, evidence_status=sufficient)]
    row, _ = _step(None, _report([losing], agents=agents), {"outcomes": []}, now=NOW)
    old_outcomes = [{"agent_id": AGENT, "closed_at": NOW - timedelta(days=3), "entry_genome_fingerprint": "g-1"}] * 12
    row, _ = _step(row, _report([], agents=agents), {"outcomes": old_outcomes}, now=NOW + timedelta(hours=2))
    assert row["presence"] == issues.PRESENCE_NOT_OBSERVED
    assert row["status"] != issues.RESOLVED_VERIFIED and row["clean_observation_count"] == 0
    # Five new closed trades without the pattern are positive evidence.
    new = [{"agent_id": AGENT, "closed_at": NOW + timedelta(hours=3), "entry_genome_fingerprint": "g-1"}] * 5
    row, _ = _step(row, _report([], agents=agents), {"outcomes": old_outcomes + new}, now=NOW + timedelta(hours=4))
    assert row["presence"] == issues.PRESENCE_CLEAN and row["status"] == issues.VERIFYING


def test_problem_seen_again_after_resolution_reopens_the_same_issue() -> None:
    row, _ = _step(None, _report([WORKER]), UNHEALTHY, now=NOW)
    row, _ = _step(row, _report([]), HEALTHY, now=NOW + timedelta(minutes=5))
    row, _ = _step(row, _report([]), HEALTHY, now=NOW + timedelta(hours=2))
    assert row["status"] == issues.RESOLVED_VERIFIED
    first_observed = row["first_observed_at"]
    row, result = _step(row, _report([WORKER]), UNHEALTHY, now=NOW + timedelta(hours=5))
    assert row["status"] == issues.REOPENED and row["reopen_count"] == 1
    assert row["first_observed_at"] == first_observed and row["resolved_at"] is None
    assert "reopened" in [event["event_type"] for event in result["events"]]


def test_strategy_change_supersedes_the_issue_without_resolving_it() -> None:
    finding = _finding("score_never_reaches_threshold", category="no_trades", scope=_agent_scope())
    row, _ = _step(None, _report([finding]), {}, now=NOW)
    new_agents = [_agent_row(strategy_version_id="sv-2", genome_fingerprint="g-2")]
    row, result = _step(row, _report([], agents=new_agents), {}, now=NOW + timedelta(hours=3))
    assert row["presence"] == issues.PRESENCE_SUPERSEDED
    assert row["status"] != issues.RESOLVED_VERIFIED
    assert issues.filter_bucket(row) == "superseded"


def test_verification_fails_when_the_problem_returns_while_verifying() -> None:
    row, _ = _step(None, _report([WORKER]), UNHEALTHY, now=NOW)
    row, _ = _step(row, _report([]), HEALTHY, now=NOW + timedelta(minutes=5))
    assert row["status"] == issues.VERIFYING
    row, result = _step(row, _report([WORKER]), UNHEALTHY, now=NOW + timedelta(minutes=30))
    assert row["status"] == issues.AWAITING_APPROVAL and row["clean_observation_count"] == 0
    assert "verification_failed" in [event["event_type"] for event in result["events"]]


def test_deployed_code_fix_that_does_not_help_fails_the_action() -> None:
    defect = _finding("halt_reason_constraint_mismatch", severity="critical", scope={"type": "system", "component": "schema"})
    row, _ = _step(None, _report([defect]), {}, now=NOW)
    action = {"id": "a-1", "route": issues.ROUTE_CODE, "status": "executing", "pr_number": 7,
              "pr_merged_at": NOW, "deployed_release_sha": "c" * 40, "deployed_at": NOW + timedelta(minutes=1)}
    row, result = _step(row, _report([defect]), {}, now=NOW + timedelta(minutes=5), action=action)
    assert row["status"] == issues.VERIFYING and result["action_update"] is None
    row, result = _step(row, _report([defect]), {}, now=NOW + timedelta(hours=1), action=action)
    assert result["action_update"] == {"status": "failed", "status_reason": "problem_persists_after_deploy"}
    assert row["status"] == issues.OPEN


def test_research_action_follows_the_validation_chain() -> None:
    sufficient = {"sufficient_for_profitability_analysis": True, "sufficient_for_no_trade_analysis": True}
    losing = _finding("profit_giveback", category="profitability", scope=_agent_scope(), tier="indicative")
    row, _ = _step(None, _report([losing], agents=[_agent_row(recommendations=[_rec()], evidence_status=sufficient)]), {}, now=NOW)
    plan = issues.action_for_issue(row)["plan"]
    action = {"id": "a-2", "route": issues.ROUTE_RESEARCH, "status": "approved", "plan": plan}
    running = _report([losing], agents=[_agent_row(recommendations=[_rec(status="running", queueable=False)], evidence_status=sufficient)])
    row, result = _step(row, running, {}, now=NOW + timedelta(hours=1), action=action)
    assert row["status"] == issues.FIX_IN_PROGRESS and result["action_update"]["status"] == "executing"
    rejected = _report([losing], agents=[_agent_row(recommendations=[_rec(status="rejected", queueable=False)], evidence_status=sufficient)])
    row, result = _step(row, rejected, {}, now=NOW + timedelta(hours=2), action=action)
    assert result["action_update"]["status"] == "failed" and row["status"] == issues.OPEN
    validated = _report([losing], agents=[_agent_row(recommendations=[_rec(status="validated", queueable=False)], evidence_status=sufficient)])
    row, result = _step(row, validated, {}, now=NOW + timedelta(hours=3), action=action)
    # A validated hypothesis is not a fix: PAPER Shadow and Champion follow.
    assert row["status"] == issues.VERIFYING
    assert row["status_reason"] == "research_supported_awaiting_strategy_activation"


def test_interrupted_analysis_marker_is_released() -> None:
    row, _ = _step(None, _report([WORKER]), UNHEALTHY, now=NOW)
    row.update({"status": issues.ANALYZING, "status_before_analysis": issues.AWAITING_APPROVAL,
                "analyzing_since": NOW})
    fresh, _ = _step(row, _report([WORKER]), UNHEALTHY, now=NOW + timedelta(minutes=2))
    assert fresh["status"] == issues.ANALYZING
    dead, result = _step(row, _report([WORKER]), UNHEALTHY, now=NOW + timedelta(minutes=30))
    assert dead["status"] == issues.AWAITING_APPROVAL
    assert "analysis_failed" in [event["event_type"] for event in result["events"]]


# -- views --------------------------------------------------------------------


def _view(row, **kwargs):
    values = dict(analyses=[], open_action=None, rejected_fingerprints=set(),
                  prompt_version=ANALYSIS_PROMPT_VERSION, can_decide=True, ai_enabled=True, now=NOW)
    values.update(kwargs)
    return issues.build_issue_view(row | {"id": "issue-1"}, **values)


def test_buttons_only_appear_where_a_backend_flow_exists() -> None:
    row, _ = _step(None, _report([WORKER]), UNHEALTHY, now=NOW)
    view = _view(row)
    assert view["buttons"]["approve"] and view["buttons"]["reject"] and view["buttons"]["generate_prompt"]
    assert not view["buttons"]["link_pull_request"] and not view["buttons"]["reopen"]
    assert not _view(row, can_decide=False)["buttons"]["approve"]
    assert not _view(row, ai_enabled=False)["buttons"]["analyze"]
    fingerprint = view["proposed_action"]["action_fingerprint"]
    assert not _view(row, rejected_fingerprints={fingerprint})["buttons"]["approve"]
    risk = _finding("entries_blocked_by_risk_guard", category="no_trades", scope=_agent_scope())
    risk_row, _ = _step(None, _report([risk]), {}, now=NOW)
    assert not _view(risk_row)["buttons"]["approve"]


def test_only_an_analysis_of_the_current_evidence_is_current() -> None:
    row, _ = _step(None, _report([WORKER]), UNHEALTHY, now=NOW)
    old = {"id": "a-old", "status": "valid", "evidence_fingerprint": "older", "prompt_version": ANALYSIS_PROMPT_VERSION,
           "analysis": {"summary": "old"}, "created_at": NOW - timedelta(days=1)}
    view = _view(row, analyses=[old])
    assert view["analysis"]["current"] is None and view["analysis"]["previous"]["id"] == "a-old"
    current = old | {"id": "a-new", "evidence_fingerprint": row["evidence_fingerprint"]}
    view = _view(row, analyses=[current, old])
    assert view["analysis"]["current"]["id"] == "a-new" and view["analysis"]["previous"]["id"] == "a-old"
    invalid = current | {"id": "a-bad", "status": "invalid"}
    assert _view(row, analyses=[invalid])["analysis"]["current"] is None


# -- AI analysis validation ---------------------------------------------------


def _issue_for_ai():
    row, _ = _step(None, _report([WORKER]), UNHEALTHY, now=NOW)
    return row | {"id": "issue-1"}


def test_ai_analysis_rejects_invented_facts_references_and_files() -> None:
    issue = _issue_for_ai()
    action = issues.action_for_issue(issue)
    raw = json.dumps({
        "summary": "The colony worker is failed; this is definitely proven.",
        "cause": {"statement": "Unit failed", "certainty": "verified", "facts": ["evidence.status", "made_up_fact"]},
        "already_handled": {"handled": True, "references": ["evolution_run:invented"], "explanation": "x"},
        "proposal": {"steps": ["restart"], "files": ["backend/app/services/worker_health.py", "/etc/passwd"]},
        "risks": ["r"], "tests": ["t"],
    })
    result = validate_issue_analysis(raw, issue=issue, action=action)
    assert result["status"] == "valid"
    analysis, validation = result["analysis"], result["validation"]
    assert analysis["cause"]["facts"] == ["evidence.status"]
    assert validation["dropped_facts"] == ["made_up_fact"]
    assert analysis["cause"]["certainty"] == "verified"  # VERIFIED label + supported fact
    assert analysis["already_handled"]["handled"] is False
    assert validation["handled_claim_without_reference"] is True
    assert analysis["proposal"]["files"] == ["backend/app/services/worker_health.py"]
    assert validation["dropped_files"] == ["/etc/passwd"]


def test_ai_certainty_is_capped_by_the_evidence_label() -> None:
    sufficient = {"sufficient_for_profitability_analysis": True, "sufficient_for_no_trade_analysis": True}
    losing = _finding("profit_giveback", category="profitability", scope=_agent_scope(), tier="indicative",
                      evidence={"losses_after_giveback": 6})
    row, _ = _step(None, _report([losing], agents=[_agent_row(evidence_status=sufficient)]), {}, now=NOW)
    issue = row | {"id": "issue-2"}
    raw = json.dumps({"summary": "Proven giveback.", "cause": {"statement": "s", "certainty": "verified",
                                                               "facts": ["evidence.losses_after_giveback"]}})
    result = validate_issue_analysis(raw, issue=issue, action=issues.action_for_issue(issue))
    assert result["analysis"]["cause"]["certainty"] == "probable"
    assert result["validation"]["certainty_capped"] and result["validation"]["unsupported_certainty_wording"]
    raw = json.dumps({"summary": "s", "cause": {"certainty": "probable", "facts": []}})
    assert validate_issue_analysis(raw, issue=issue, action=issues.action_for_issue(issue))["analysis"]["cause"]["certainty"] == "unknown"


@pytest.mark.parametrize("raw", ["not json at all", json.dumps({"summary": ""}), json.dumps(["list"])])
def test_malformed_ai_answers_are_invalid(raw) -> None:
    issue = _issue_for_ai()
    assert validate_issue_analysis(raw, issue=issue, action=issues.action_for_issue(issue))["status"] == "invalid"


def test_truncated_ai_answer_is_invalid() -> None:
    issue = _issue_for_ai()

    class Providers:
        async def call(self, **kwargs):
            assert kwargs["role"] == "advisor_issue"
            return SimpleNamespace(text='{"summary": "cut', finish_reason="max_tokens")

    import asyncio

    result, _ = asyncio.run(run_issue_analysis(issue=issue, action=issues.action_for_issue(issue), providers=Providers()))
    assert result["status"] == "invalid" and result["validation"]["error"] == "finish_reason_max_tokens"


def test_ai_payload_facts_are_observed_values_only() -> None:
    codes = {fact["code"] for fact in issue_facts(_issue_for_ai())}
    assert {"problem_type", "severity", "evidence_label", "evidence.status"} <= codes


# -- prompt -------------------------------------------------------------------


def test_prompt_contains_problem_files_evidence_constraints_and_acceptance() -> None:
    issue = _issue_for_ai()
    action = issues.action_for_issue(issue)
    prompt = build_issue_prompt(issue, action=action, analysis=None)
    for text in (
        "worker_unhealthy", "## Problem", "## Where it is classified", "backend/app/services/agent_advisor.py",
        "`evidence.status`: failed", "## Expected behaviour", "## Proposed solution", "## Safety constraints",
        "never merge or deploy", "## Tests and acceptance criteria", "pytest -q", "RESOLVED_VERIFIED",
    ):
        assert text in prompt, text
    assert "Stored AI analysis" not in prompt


def test_prompt_redacts_secrets_from_evidence() -> None:
    leaky = _finding("worker_unhealthy", scope={"type": "system", "unit": "tradingcenter-colony.service"},
                     evidence={"error": "connect postgresql://user:pw@db/x token=abc123"})
    row, _ = _step(None, _report([leaky]), UNHEALTHY, now=NOW)
    prompt = build_issue_prompt(row | {"id": "i"}, action=issues.action_for_issue(row))
    assert "pw@db" not in prompt and "abc123" not in prompt and "[REDACTED]" in prompt


# -- report synthesis grounding (stale AI fix) --------------------------------


def test_synthesis_claims_must_cite_findings_of_that_agent() -> None:
    report = {
        "agents": [{"agent_id": AGENT}, {"agent_id": OTHER_AGENT}],
        "recommendations": [],
        "findings": [
            _finding("score_never_reaches_threshold", category="no_trades", scope=_agent_scope()) | {"id": "f-own"},
            _finding("profit_giveback", category="profitability", scope=_agent_scope(agent_id=OTHER_AGENT), tier="observation") | {"id": "f-other"},
            WORKER | {"id": "f-system"},
        ],
    }
    parsed = {
        "headline": {"sv": "h", "en": "h"},
        "agents": [
            {"agent_id": AGENT, "finding_ids": ["f-own", "f-other", "f-unknown", "f-system"],
             "explanation": {"sv": "s", "en": "Weak signal."}},
            {"agent_id": OTHER_AGENT, "finding_ids": ["f-other"],
             "explanation": {"sv": "s", "en": "Giveback is proven."}},
        ],
    }
    synthesis, validation = validate_synthesis(parsed, report)
    first, second = synthesis["agents"]
    assert first["cited_finding_ids"] == ["f-own", "f-system"] and first["grounded"]
    assert set(validation["dropped_finding_citations"]) == {"f-other", "f-unknown"}
    assert second["unsupported_certainty"] is True
    assert validation["agents_with_unsupported_certainty"] == [OTHER_AGENT]


# -- settings -----------------------------------------------------------------


def test_settings_default_off_and_fail_closed() -> None:
    settings = Settings(_env_file=None)
    assert settings.advisor_issue_sync_enabled is False
    assert settings.advisor_issue_approver_email_list == []
    assert settings.advisor_issue_ai_max_calls_per_issue_per_day == 3
    with pytest.raises(ValueError):
        Settings(_env_file=None, advisor_issue_sync_enabled=True, learning_enabled=False)
    with pytest.raises(ValueError):
        Settings(_env_file=None, advisor_issue_sync_interval_minutes=1)
    assert Settings(_env_file=None, advisor_issue_approver_emails=" A@x.se, b@y.se ").advisor_issue_approver_email_list == ["a@x.se", "b@y.se"]


def test_new_tables_carry_no_execution_authority() -> None:
    sql = (Path(__file__).resolve().parents[1] / "postgres" / "migrations" / "101_agent_advisor_issues.sql").read_text()
    assert sql.count("check (execution_authority = false)") == 3
    assert "check (merge_allowed = false)" in sql
    manifest = (Path(__file__).resolve().parents[1] / "postgres" / "migrations" / "manifest.txt").read_text().split()
    assert manifest[-1] == "101_agent_advisor_issues.sql"


def test_issue_analysis_runs_on_deepseek_behind_the_advisor_switch() -> None:
    from app.ai.catalog import get_model_spec

    spec = get_model_spec("advisor_issue")
    assert (spec.provider, spec.model, spec.deepseek_thinking) == ("deepseek", "deepseek-flash", "disabled")
    # The report synthesis keeps its own role and model.
    assert get_model_spec("advisor").provider == "anthropic"
    assert Settings(_env_file=None, advisor_ai_enabled=False).ai_role_enabled("advisor_issue") is False
    assert Settings(_env_file=None, advisor_ai_enabled=True).ai_role_enabled("advisor_issue") is True


def test_swedish_certainty_wording_is_flagged() -> None:
    issue = _issue_for_ai() | {"evidence_label": "OBSERVED"}
    raw = json.dumps({"summary": "Orsaken är bevisad.", "cause": {"statement": "s", "certainty": "probable",
                                                                  "facts": ["evidence.status"]}})
    result = validate_issue_analysis(raw, issue=issue, action=issues.action_for_issue(issue))
    assert result["validation"]["unsupported_certainty_wording"] is True
