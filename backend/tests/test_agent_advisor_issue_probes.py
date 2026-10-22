"""Strategy Advisor issue probes: an issue is verified as resolved only by
the condition that raised it, read from current values; missing values are
``source_unavailable`` or ``not_observed``, never ``clean``.

Pure tests (no database, no AI provider)."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.services import agent_advisor as advisor
from app.services import agent_advisor_issues as issues

from test_agent_advisor_issues import NOW, SECTIONS, _agent_row, _agent_scope, _finding, _report, _step


def _issue(code, *, scope=None):
    """A stored issue for ``code`` (scope defaults to the test agent)."""
    finding = _finding(code, scope=scope or _agent_scope())
    report = _report([finding])
    return issues.observe_report(report)[next(iter(issues.observe_report(report)))] | {
        "issue_key": next(iter(issues.observe_report(report))),
    }


def _probe(code, *, agent=None, evidence=None, scope=None, sections=None):
    issue = _issue(code, scope=scope)
    report = _report([], agents=[agent] if agent is not None else [_agent_row()], sections=sections)
    return issues.probe(issue, report=report, evidence=evidence or {})


CAPITAL = dict(birth_capital_usd="1000", net_equity_usd="1000", lifecycle_state="ACTIVE")


# -- agent_capital_eroding -----------------------------------------------------


def test_capital_probe_uses_the_detection_condition() -> None:
    # Detection and probe share one condition.
    assert advisor.capital_erosion_state({**CAPITAL, "net_equity_usd": "900"})["eroding"] is True  # -10 %
    assert advisor.capital_erosion_state({**CAPITAL, "net_equity_usd": "901"})["eroding"] is False
    assert advisor.capital_erosion_state({**CAPITAL, "lifecycle_state": "PROBATION"})["eroding"] is True
    assert advisor._capital_findings({**CAPITAL, "net_equity_usd": "901"}) == []
    assert advisor._capital_findings({**CAPITAL, "net_equity_usd": "900"})[0]["code"] == "agent_capital_eroding"


@pytest.mark.parametrize(
    ("values", "result", "basis"),
    [
        ({"net_equity_usd": "990"}, issues.PRESENCE_CLEAN, "equity_recovered"),
        ({"net_equity_usd": "850"}, issues.PRESENCE_NOT_OBSERVED, "capital_still_eroding"),
        ({"lifecycle_state": "PROBATION"}, issues.PRESENCE_NOT_OBSERVED, "capital_still_eroding"),
        ({"lifecycle_state": "RETIRED"}, issues.PRESENCE_NOT_OBSERVED, "agent_retired"),
        ({"lifecycle_state": None}, issues.PRESENCE_UNAVAILABLE, "lifecycle_state_unreadable"),
        ({"net_equity_usd": None}, issues.PRESENCE_UNAVAILABLE, "capital_unreadable"),
        ({"birth_capital_usd": "0"}, issues.PRESENCE_UNAVAILABLE, "capital_unreadable"),
        ({"birth_capital_usd": "abc"}, issues.PRESENCE_UNAVAILABLE, "capital_unreadable"),
    ],
)
def test_capital_probe_is_clean_only_on_observed_recovery(values, result, basis) -> None:
    agent = _agent_row(**{**CAPITAL, **values})
    assert _probe("agent_capital_eroding", agent=agent) == {"result": result, "basis": basis}


def test_capital_probe_without_agent_section_is_unavailable() -> None:
    sections = {**SECTIONS, "agents": {"available": False}}
    probed = _probe("agent_capital_eroding", agent=_agent_row(**CAPITAL), sections=sections)
    assert probed["result"] == issues.PRESENCE_UNAVAILABLE


def test_capital_issue_resolves_only_after_two_recovered_observations_an_hour_apart() -> None:
    eroding = _finding("agent_capital_eroding", category="profitability", scope=_agent_scope())
    down = [_agent_row(**{**CAPITAL, "net_equity_usd": "850"})]
    up = [_agent_row(**{**CAPITAL, "net_equity_usd": "1010"})]
    row, _ = _step(None, _report([eroding], agents=down), {}, now=NOW)
    # The finding left the report but the capital is still down: not resolved.
    row, _ = _step(row, _report([], agents=down), {}, now=NOW + timedelta(hours=2))
    assert row["presence"] == issues.PRESENCE_NOT_OBSERVED and row["clean_observation_count"] == 0
    row, _ = _step(row, _report([], agents=up), {}, now=NOW + timedelta(hours=3))
    assert row["status"] == issues.VERIFYING
    row, _ = _step(row, _report([], agents=up), {}, now=NOW + timedelta(hours=3, minutes=30))
    assert row["status"] == issues.VERIFYING, "two observations, but less than an hour apart"
    row, _ = _step(row, _report([], agents=up), {}, now=NOW + timedelta(hours=4, minutes=5))
    assert row["status"] == issues.RESOLVED_VERIFIED
    assert row["verification"]["basis"] == "equity_recovered"
    # Capital falls again: the same issue reopens.
    row, _ = _step(row, _report([eroding], agents=down), {}, now=NOW + timedelta(hours=8))
    assert row["status"] == issues.REOPENED and row["reopen_count"] == 1


# -- other probes: absence of a finding is not health ---------------------------


def test_partially_blocked_entries_are_not_clean_while_half_are_still_rejected() -> None:
    code = "entries_partially_blocked"
    still = _agent_row(buy_requests=10, approved_entries=4, rejected_entries=6)
    fixed = _agent_row(buy_requests=10, approved_entries=8, rejected_entries=2)
    unknown = _agent_row(buy_requests=10, approved_entries=8)
    assert _probe(code, agent=still)["basis"] == "entries_still_blocked"
    assert _probe(code, agent=fixed)["result"] == issues.PRESENCE_CLEAN
    assert _probe(code, agent=unknown)["result"] == issues.PRESENCE_UNAVAILABLE
    # The detection uses the same shared rule.
    assert advisor.entry_block_code(10, 4, 6) == code
    assert advisor.entry_block_code(10, 0, 10) == "entries_blocked_by_risk_guard"
    assert advisor.entry_block_code(10, 8, 2) is None


def test_missing_orders_are_not_clean_just_because_some_buys_filled() -> None:
    base = dict(approved_entries=5, approved_buy_decisions=5, submitted_buy_orders=4, filled_buy_decisions=4)
    missing = _agent_row(**base, missing_buy_orders=1, unfilled_buy_orders=0)
    fixed = _agent_row(**base, missing_buy_orders=0, unfilled_buy_orders=0)
    old_report = _agent_row(**base)
    assert _probe("approved_buy_missing_order", agent=missing)["basis"] == "orders_still_missing"
    assert _probe("approved_buy_missing_order", agent=fixed)["result"] == issues.PRESENCE_CLEAN
    assert _probe("approved_buy_missing_order", agent=old_report)["result"] == issues.PRESENCE_UNAVAILABLE
    unfilled = _agent_row(**base, missing_buy_orders=0, unfilled_buy_orders=2)
    assert _probe("buy_order_without_fill", agent=unfilled)["basis"] == "orders_still_unfilled"
    assert _probe("buy_order_without_fill", agent=fixed)["result"] == issues.PRESENCE_CLEAN


def test_risk_evaluations_probe_checks_evaluations() -> None:
    code = "risk_evaluations_missing_for_decisions"
    assert _probe(code, agent=_agent_row(evaluations=0))["result"] == issues.PRESENCE_NOT_OBSERVED
    assert _probe(code, agent=_agent_row(evaluations=3))["result"] == issues.PRESENCE_CLEAN


def test_halted_or_retired_agent_is_never_clean_for_flow_findings() -> None:
    approved = dict(buy_requests=10, approved_entries=10, rejected_entries=0)
    assert _probe("entries_partially_blocked", agent=_agent_row(**approved, execution_halted=True))["basis"] == (
        "agent_execution_halted"
    )
    assert _probe("entries_partially_blocked", agent=_agent_row(**approved, lifecycle_state="RETIRED"))["basis"] == (
        "agent_retired"
    )


def test_schema_probe_needs_the_constraint_to_allow_the_value() -> None:
    scope = {"type": "system", "component": "champion_health_halt"}
    code = "halt_reason_constraint_mismatch"
    old = {"schema_checks": {"agents_execution_halt_reason_check": "CHECK (reason IN ('MANUAL'))"}}
    new = {"schema_checks": {"agents_execution_halt_reason_check": "CHECK (reason ~ 'CHAMPION_HEALTH_DEGRADED_V1:.*')"}}
    assert _probe(code, scope=scope, evidence=old)["result"] == issues.PRESENCE_NOT_OBSERVED
    assert _probe(code, scope=scope, evidence={"schema_checks": {"other": "x"}})["result"] == issues.PRESENCE_UNAVAILABLE
    assert _probe(code, scope=scope, evidence={})["result"] == issues.PRESENCE_UNAVAILABLE
    assert _probe(code, scope=scope, evidence=new)["result"] == issues.PRESENCE_CLEAN


def test_settings_probes_read_the_flags() -> None:
    learning = {"type": "system", "component": "learning"}
    loop = {"type": "system", "component": "improvement_loop"}
    runner = {"type": "system", "component": "research_runner"}
    all_on = {key: True for key, _ in advisor.IMPROVEMENT_LOOP_FLAGS}
    assert _probe("learning_worker_disabled", scope=learning, evidence={})["result"] == issues.PRESENCE_UNAVAILABLE
    assert _probe("learning_worker_disabled", scope=learning, evidence={"settings": {"learning_enabled": False}})[
        "result"
    ] == issues.PRESENCE_NOT_OBSERVED
    assert _probe("learning_worker_disabled", scope=learning, evidence={"settings": {"learning_enabled": True}})[
        "result"
    ] == issues.PRESENCE_CLEAN
    partly = {**all_on, "paper_shadow_enabled": False}
    assert _probe("improvement_loop_disabled", scope=loop, evidence={"settings": partly})["result"] == (
        issues.PRESENCE_NOT_OBSERVED
    )
    assert _probe("improvement_loop_disabled", scope=loop, evidence={"settings": all_on})["result"] == (
        issues.PRESENCE_CLEAN
    )
    queued = [{"run_status": "queued", "created_by": "agent-strategy-advisor-v2"}]
    off = {"settings": {"research_auto_parameter_evolution_enabled": False}, "validation_runs": queued}
    assert _probe("advisor_runs_queued_runner_disabled", scope=runner, evidence=off)["result"] == (
        issues.PRESENCE_NOT_OBSERVED
    )
    assert _probe("advisor_runs_queued_runner_disabled", scope=runner, evidence={**off, "validation_runs": []})[
        "result"
    ] == issues.PRESENCE_CLEAN
    hidden = {**SECTIONS, "validation_runs": {"available": False}}
    assert _probe("advisor_runs_queued_runner_disabled", scope=runner, evidence=off, sections=hidden)["result"] == (
        issues.PRESENCE_UNAVAILABLE
    )


def test_legacy_genome_probe_needs_a_readable_identity() -> None:
    code = "legacy_genome_runtime_defaults"
    assert _probe(code, agent=_agent_row(genome_identity=None))["result"] == issues.PRESENCE_UNAVAILABLE
    assert _probe(code, agent=_agent_row(genome_identity={"legacy": True}))["result"] == issues.PRESENCE_NOT_OBSERVED
    assert _probe(code, agent=_agent_row(genome_identity={"legacy": False}))["result"] == issues.PRESENCE_CLEAN


# -- what an approval does -----------------------------------------------------


def test_approval_effect_is_explicit_and_never_starts_ai_repair() -> None:
    for code, scope, effect in (
        ("worker_unhealthy", {"type": "system", "unit": "tradingcenter-colony.service"}, issues.EFFECT_MANUAL_DECISION),
        ("halt_reason_constraint_mismatch", {"type": "system", "component": "schema"}, issues.EFFECT_MANUAL_CODE_FIX),
        ("entries_blocked_by_risk_guard", _agent_scope(), issues.EFFECT_NONE),
    ):
        issue = _issue(code, scope=scope)
        action = issues.action_for_issue(issue)
        assert action["approval_effect"] == effect, code
        assert action["starts_ai_repair"] is False


def test_no_advisor_code_plan_is_inside_the_ai_repair_policy() -> None:
    """Pins why "Approve Fix" does not dispatch the Capability Center repair:
    every advisor code-defect plan names files the unchanged policy refuses."""
    codes = [code for code, kind in issues.PROBLEM_KIND_BY_CODE.items() if kind == issues.KIND_CODE]
    assert codes
    for code in codes:
        action = issues.action_for_issue(_issue(code, scope={"type": "system", "component": "schema"}))
        assert action["code_repair"]["auto_repair_allowed"] is False, code
        assert action["approval_effect"] == issues.EFFECT_MANUAL_CODE_FIX
