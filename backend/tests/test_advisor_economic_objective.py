"""TradingCenter's economic objective in the Strategy Advisor chain.

Long-term risk-adjusted net profit with as few and small losses as
possible: every hypothesis needs an economic purpose, inactivity alone is
never a reason to trade, and a change that earns more by taking
disproportionate risk is not an improvement.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from decimal import Decimal

from app.config import Settings
from app.services.agent_advisor import build_agent_advisor_report
from app.services.agent_advisor_followup import derive_hypothesis_outcome, economic_result
from app.services.agent_economic_case import (
    PROBLEM_MISSED_PROFIT,
    PROBLEM_NO_OPPORTUNITY,
    REQUIRED_PROOF,
    conservative_trade_value_pct,
    economic_rationale,
)
from app.services.autonomous_parameter_evolution import (
    BASELINE_VARIANT_KEY,
    compare_holdout,
    economic_risk_check,
)
from app.services.strategy_parameter_registry import AUTONOMOUS_FORBIDDEN_PARAMETERS

from tests.autonomous_evolution_fixtures import walk_forward_summary
from tests.test_agent_advisor import ALL_FLAGS_ON, NOW, _outcome, missed_rows
from tests.test_advisor_autonomous_activation import (
    _five_agent_evidence,
    _five_agents,
    _limit,
    _run,
)
from tests.test_agent_advisor_phase3 import WEAK, _AdvisorRepository, _chain
from tests.test_agent_advisor_v2 import _agent_row, _decision_rows, _hold_rows, _seed_agent
from tests.test_agent_advisor import _evidence


def _report(agents, *, missed, **overrides):
    evidence = _five_agent_evidence(agents, missed_opportunities=missed, **overrides)
    evidence["sections"]["missed_opportunities"] = {"available": True}
    return evidence, build_agent_advisor_report(evidence)


# ---------------------------------------------------------------------------
# Conservative value of a trade the agent passed on
# ---------------------------------------------------------------------------


def test_missed_trade_value_is_conservative_and_net_of_costs() -> None:
    kwargs = dict(stop_loss_pct=Decimal("0.02"), take_profit_rr=Decimal("2"), break_even_pct=Decimal("0.5"))
    # Stop reached → counted as stopped, even if the target was also reached.
    assert conservative_trade_value_pct(forward_return_pct="3", mfe_pct="5", mae_pct="2.5", **kwargs) == Decimal("-2.5")
    # Only the target reached → counted at the target.
    assert conservative_trade_value_pct(forward_return_pct="1", mfe_pct="4.1", mae_pct="0.4", **kwargs) == Decimal("3.5")
    # Neither → horizon return minus the round-trip cost.
    assert conservative_trade_value_pct(forward_return_pct="0.4", mfe_pct="1", mae_pct="0.4", **kwargs) == Decimal("-0.1")
    assert conservative_trade_value_pct(forward_return_pct=None, mfe_pct="1", mae_pct="0.4", **kwargs) is None


# ---------------------------------------------------------------------------
# Inactivity is not a reason to trade
# ---------------------------------------------------------------------------


def test_inactive_agent_whose_missed_trades_would_lose_keeps_waiting() -> None:
    agents = _five_agents()[:1]
    losing_rows = missed_rows(agents, forward=("-0.6", "-0.2"))
    evidence, report = _report(agents, missed=losing_rows)
    row = _agent_row(report)
    assert row["economics"]["problem"] == PROBLEM_NO_OPPORTUNITY
    assert row["economics"]["missed_opportunities"]["near_miss"]["verdict"] == "unprofitable"
    hypothesis = row["inactivity"]["hypothesis"]
    assert hypothesis["economic_rationale"]["abstain_is_correct"] is True
    assert "no_economic_case:missed_trades_unprofitable_abstaining_is_correct" in hypothesis["blockers"]
    rec = next(r for r in row["recommendations"] if r["code"] == "test_lower_entry_threshold")
    assert rec["validation"]["queueable"] is False
    steps = {s["step"]: s for s in row["process"]["steps"]}
    assert (steps["hypothesis"]["status"], steps["hypothesis"]["reason"]) == ("not_applicable", "abstaining_is_economically_correct")

    repo = _AdvisorRepository(evidence, last_at=NOW - timedelta(days=2))
    result = _run(repo)
    assert result["hypotheses_queued"] == 0
    assert repo.saved[0][1]["status"] == "not_applicable"
    assert repo.saved[0][1]["reason"] == "abstaining_is_economically_correct"


def test_inactive_agent_without_forward_evidence_waits_for_it() -> None:
    agents = _five_agents()[:1]
    for missed, label in ((missed_rows(agents, forward=("0.9", "1.1"), n=3), "few_samples"), (None, "source_unavailable")):
        evidence = _five_agent_evidence(agents, missed_opportunities=missed or [])
        if missed is None:
            evidence["sections"]["missed_opportunities"] = {"available": False, "error": "x"}
        report = build_agent_advisor_report(evidence)
        row = _agent_row(report)
        assert row["economics"]["problem"] in {"missed_opportunity_value_unknown", "unknown_insufficient_evidence"}, label
        hypothesis = row["inactivity"]["hypothesis"]
        assert "no_economic_case:missed_trades_not_shown_profitable" in hypothesis["blockers"], label
        rec = next(r for r in row["recommendations"] if r["code"] == "test_lower_entry_threshold")
        assert rec["validation"]["queueable"] is False, label
        repo = _AdvisorRepository(evidence, last_at=NOW - timedelta(days=2))
        result = _run(repo)
        assert result["hypotheses_queued"] == 0, label
        assert repo.saved[0][1]["status"] == "waiting_for_evidence", label


def test_profitable_missed_trades_give_an_economic_purpose_and_the_slot_goes_to_the_most_valuable() -> None:
    agents = _five_agents()[:2]
    # Agent 2's missed trades are worth more per week than agent 1's.
    rows = missed_rows(agents[:1], forward=("1.0", "1.2")) + missed_rows(agents[1:], forward=("2.4", "2.8"))
    evidence, report = _report(agents, missed=rows)
    first, second = report["agents"]
    assert first["economics"]["problem"] == PROBLEM_MISSED_PROFIT
    rationale = second["inactivity"]["hypothesis"]["economic_rationale"]
    assert rationale["eligible"] is True and rationale["expected_effect"]["kind"] == "net_value_of_added_trades"
    assert Decimal(str(rationale["expected_effect"]["mean_net_value_per_added_trade_pct"])) > 0
    assert list(rationale["required_proof"]) == list(REQUIRED_PROOF)
    assert Decimal(str(second["inactivity"]["hypothesis"]["economic_rationale"]["priority_score"])) > Decimal(
        str(first["inactivity"]["hypothesis"]["economic_rationale"]["priority_score"])
    )

    repo = _AdvisorRepository(evidence, last_at=NOW - timedelta(days=2))
    result = _run(repo, settings=_limit(1))
    assert result["hypotheses_queued"] == 1
    queued = [(analysis["agent_number"], hand_off["status"]) for analysis, hand_off in repo.saved]
    # Agent 2 (higher expected value) gets the daily slot, agent 1 is deferred.
    assert dict(queued) == {2: "queued", 1: "deferred"}
    assert repo.runs[-1]["agents"][0]["agent_number"] == 2



def test_profitable_agent_must_prove_added_trades_profitable_after_costs() -> None:
    """Profitable existing trades do not make threshold-lowered entries safe."""
    for verdict, expected_blocker in (
        ("unprofitable", "no_economic_case:missed_trades_unprofitable_abstaining_is_correct"),
        ("unknown", "no_economic_case:missed_trades_not_shown_profitable"),
        ("profitable", None),
    ):
        case = {
            "status": "profitable",
            "problem": "none_profitable",
            "missed_opportunities": {"near_miss": {
                "verdict": verdict, "mean_net_value_pct": "0.8",
                "expected_net_pct_per_week": "2.0", "trades_per_week": "2.5",
                "test": {"tier": "indicative"},
            }},
        }
        rationale = economic_rationale(
            case=case, parameter="entry_threshold", direction="decrease",
            domain="entry", evidence_tier="indicative",
        )
        assert rationale["eligible"] is (expected_blocker is None)
        if expected_blocker:
            assert expected_blocker in rationale["blockers"]
        assert rationale["abstain_is_correct"] is (verdict == "unprofitable")
        # Profitable parent economics alone cannot justify extra trading.
        assert (Decimal(str(rationale["priority_score"])) > 0) is (expected_blocker is None)


# ---------------------------------------------------------------------------
# Losing agents: better trades, not more trades
# ---------------------------------------------------------------------------


def _losing_outcomes():
    return [
        _outcome(outcome="loss", net="-2", ret="-0.8", mfe="1.5", exit_reason="score_exit", index=i)
        for i in range(35)
    ] + [
        _outcome(outcome="win", net="3", ret="1.4", mfe="2.0", exit_reason="take_profit_exit", index=40 + i)
        for i in range(15)
    ]


def test_losing_agent_changes_must_target_an_established_loss_cause() -> None:
    report = build_agent_advisor_report(_evidence(
        agents=[_seed_agent(reachability=WEAK)],
        outcomes=_losing_outcomes(),
        risk_reasons=_hold_rows(300),
        decision_stats=_decision_rows(decisions=300, max_score="0.21", p90="0.12"),
        decision_scores=[],
        settings={**ALL_FLAGS_ON, "advisor_validation_queue_enabled": True},
    ))
    row = _agent_row(report)
    assert row["economics"]["status"] == "losing"
    assert Decimal(str(row["economics"]["metrics"]["net_pnl_usd"])) < 0
    exit_rec = next(r for r in row["recommendations"] if r["code"] == "test_lower_take_profit_rr")
    assert exit_rec["economic_rationale"]["eligible"] is True
    assert exit_rec["economic_rationale"]["expected_effect"]["kind"] == "reduce_net_loss"
    assert exit_rec["validation"]["queueable"] is True
    more_trades = next(r for r in row["recommendations"] if r["code"] == "test_lower_entry_threshold")
    assert "no_economic_case:losing_agent_needs_better_trades_not_more" in more_trades["validation"]["blockers"]
    assert more_trades["validation"]["queueable"] is False


def test_risk_parameters_are_never_proposed_to_recover_losses() -> None:
    report = build_agent_advisor_report(_evidence(
        agents=[_seed_agent()], outcomes=_losing_outcomes(),
        settings={**ALL_FLAGS_ON, "advisor_validation_queue_enabled": True},
    ))
    for rec in _agent_row(report)["recommendations"]:
        if rec["proposed_change"].get("parameter") in AUTONOMOUS_FORBIDDEN_PARAMETERS:
            assert rec["validation"]["queueable"] is False
    assert "never_raise_risk_to_recover_losses" in _agent_row(report)["economics"]["principles"]


# ---------------------------------------------------------------------------
# Risk-adjusted comparison against the parent
# ---------------------------------------------------------------------------


def _result(returns, *, drawdown="6"):
    summary = walk_forward_summary(returns=returns, worst_drawdown=drawdown)
    return {"summary": summary, "summary_fingerprint": str(hash(tuple(returns) + (drawdown,)))}


def _compare(parent, child):
    plan = {
        "symbols": ["BTC/USD"],
        "plan_fingerprint": "p" * 64,
        "variants": [{"variant_key": "child", "genome_fingerprint": "g" * 64, "strategy_version": "momentum-day-child",
                      "mutation": {"parameter": "entry_threshold"}}],
    }
    stage = {"BTC/USD": {BASELINE_VARIANT_KEY: parent, "child": child}}
    return compare_holdout(plan=plan, selection={"selected_variant_key": "child", "selection_trial_count": 1},
                           discovery=stage, holdout=stage, settings=Settings(_env_file=None))


def test_higher_return_with_disproportionate_drawdown_is_not_an_improvement() -> None:
    parent = _result(["0.5", "0.6", "0.4", "0.5", "0.7", "0.6"], drawdown="4")
    better = _result(["0.7", "0.8", "0.6", "0.7", "0.9", "0.8"], drawdown="4")
    riskier = _result(["0.7", "0.8", "0.6", "0.7", "0.9", "0.8"], drawdown="15")
    more_losing = _result(["1.6", "-0.1", "1.5", "-0.1", "1.6", "-0.1"], drawdown="4")

    ok = _compare(parent, better)
    assert ok["classification"] == "SUCCESS"
    assert ok["holdout_economic_risk_check"]["BTC/USD"]["passed"] is True

    risk = _compare(parent, riskier)
    assert (risk["classification"], risk["decision"]) == ("FAILED_SUCCESS_CRITERIA", "CHILD_NOT_BETTER_RISK_ADJUSTED")
    assert risk["holdout_economic_risk_check"]["BTC/USD"]["checks"]["risk_adjusted_return_not_worse"] is False

    losing = _compare(parent, more_losing)
    assert losing["decision"] == "CHILD_NOT_BETTER_RISK_ADJUSTED"
    assert losing["holdout_economic_risk_check"]["BTC/USD"]["checks"]["loss_window_share_not_worse"] is False

    missing = dict(better)
    missing["summary"] = {**better["summary"], "strategy": {**better["summary"]["strategy"], "worst_max_drawdown_pct": None}}
    unknown = _compare(parent, missing)
    assert (unknown["classification"], unknown["decision"]) == ("INCONCLUSIVE", "RESEARCH_REVIEW_REQUIRED")
    assert economic_risk_check(parent, missing)["reason"] == "risk_metrics_missing"


def test_loss_only_exit_holdout_must_also_beat_no_trade() -> None:
    plan = {
        "symbols": ["ETH/USD"],
        "plan_fingerprint": "x" * 64,
        "research_trigger": "loss_only_cost_aware_profit_giveback_v1",
        "variants": [{
            "variant_key": "child", "genome_fingerprint": "g" * 64,
            "strategy_version": "momentum-day-exit-child",
            "mutation": {"parameter": "take_profit_rr"},
        }],
    }
    parent = _result(["-2.0"] * 6)
    child = _result(["-0.1"] * 6)
    stage = {"ETH/USD": {BASELINE_VARIANT_KEY: parent, "child": child}}
    comparison = compare_holdout(
        plan=plan,
        selection={"selected_variant_key": "child", "selection_trial_count": 1},
        discovery=stage, holdout=stage,
        settings=Settings(_env_file=None),
    )
    assert comparison["classification"] == "FAILED_SUCCESS_CRITERIA"
    assert comparison["decision"] == "LOSS_ONLY_CHILD_NOT_PROFITABLE_VS_NO_TRADE"


def test_loss_only_holdout_must_beat_no_trade_on_each_symbol() -> None:
    plan = {
        "symbols": ["BTC/USD"],
        "plan_fingerprint": "l" * 64,
        "research_trigger": "loss_only_cost_aware_entry_quality_v1",
        "variants": [{
            "variant_key": "child",
            "genome_fingerprint": "g" * 64,
            "strategy_version": "momentum-day-child",
            "mutation": {"parameter": "entry_threshold"},
        }],
    }
    parent = _result(["-2.0"] * 6)
    smaller_loss = _result(["-0.3"] * 6)
    stage = {"BTC/USD": {
        BASELINE_VARIANT_KEY: parent,
        "child": smaller_loss,
    }}
    negative = compare_holdout(
        plan=plan,
        selection={"selected_variant_key": "child", "selection_trial_count": 1},
        discovery=stage,
        holdout=stage,
        settings=Settings(_env_file=None),
    )
    assert negative["classification"] == "FAILED_SUCCESS_CRITERIA"
    assert negative["decision"] == "LOSS_ONLY_CHILD_NOT_PROFITABLE_VS_NO_TRADE"

    stage["BTC/USD"]["child"] = _result(["0.7"] * 6)
    positive = compare_holdout(
        plan=plan,
        selection={"selected_variant_key": "child", "selection_trial_count": 1},
        discovery=stage,
        holdout=stage,
        settings=Settings(_env_file=None),
    )
    assert positive["classification"] == "SUCCESS"


def test_follow_up_records_whether_net_profit_and_risk_improved() -> None:
    parent = _result(["0.5", "0.6", "0.4", "0.5", "0.7", "0.6"], drawdown="4")
    riskier = _result(["0.7", "0.8", "0.6", "0.7", "0.9", "0.8"], drawdown="15")
    comparison = _compare(parent, riskier)
    derived = derive_hypothesis_outcome(_chain(
        run_status="completed", candidate_status="rejected",
        validation_summary={"final_status": "rejected", "classification": "FAILED_SUCCESS_CRITERIA",
                            "decision": "CHILD_NOT_BETTER_RISK_ADJUSTED"},
        comparison=comparison,
    ), now=NOW)
    assert derived["outcome"] == "not_supported"
    assert derived["economic_result"]["verdict"] == "higher_return_with_disproportionate_risk"
    assert derived["lesson"]["code"] == "not_better_risk_adjusted"
    deltas = derived["economic_result"]["risk_adjusted"]["BTC/USD"]["deltas"]
    assert Decimal(deltas["mean_return_pct"]) > 0 and Decimal(deltas["worst_max_drawdown_pct"]) > 0

    better = _compare(parent, _result(["0.7", "0.8", "0.6", "0.7", "0.9", "0.8"], drawdown="4"))
    assert economic_result(better)["verdict"] == "improved_net_return_and_risk"
    assert economic_result(None) is None
