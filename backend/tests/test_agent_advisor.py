import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from fastapi.testclient import TestClient

import app.main as main_module
from app.dependencies.auth import require_authenticated_user
from app.main import app
from app.services.agent_advisor import (
    AUTHORITY,
    build_agent_advisor_report,
)


NOW = datetime(2026, 10, 9, 12, tzinfo=timezone.utc)
AGENT_ID = "11111111-1111-4111-8111-111111111111"

ALL_FLAGS_ON = {
    "learning_enabled": True,
    "learning_auto_paper_analysis_enabled": True,
    "learning_auto_strategy_evolution_enabled": True,
    "research_isolated_runner_enabled": True,
    "research_auto_parameter_evolution_enabled": True,
    "research_auto_challenger_enabled": True,
    "paper_shadow_enabled": True,
    "paper_promotion_gate_enabled": True,
    "paper_champion_health_halt_enabled": False,
    "paper_fee_bps": "40",
    "paper_slippage_bps": "5",
}

HEALTHY_FRESHNESS = {
    key: {"status": "healthy", "age_seconds": 30}
    for key in ("quant", "intelligence", "colony_decisions")
}


def _agent(**overrides):
    agent = {
        "id": AGENT_ID,
        "agent_number": 7,
        "lineage": "momentum-day",
        "generation": 1,
        "status": "active",
        "lifecycle_state": "ACTIVE",
        "execution_halted": False,
        "execution_halt_reason": None,
        "execution_role": "evolution",
        "birth_capital_usd": Decimal("1000"),
        "net_equity_usd": Decimal("1000"),
        "peak_net_equity_usd": Decimal("1000"),
        "genome": {
            "weights": {"quant": 1.5, "news": 0.5, "macro": 0.3},
            "entry_threshold": 0.26,
            "min_confidence": 0.26,
            "stop_loss_pct": 0.018,
        },
        "entry_threshold": 0.26,
        "min_confidence": 0.26,
        "stop_loss_pct": 0.018,
        "reachability": {"classification": "ready"},
    }
    agent.update(overrides)
    return agent


def _evidence(**overrides):
    evidence = {
        "generated_at": NOW,
        "window": {"decision_hours": 24, "outcome_days": 30},
        "settings": dict(ALL_FLAGS_ON),
        "sections": {
            "agents": {"available": True, "error": None},
            "outcomes": {"available": True, "error": None},
        },
        "workers": [
            {"unit": "tradingcenter-colony.service", "status": "healthy"},
        ],
        "freshness": HEALTHY_FRESHNESS,
        "ai_budget": {"blocked_reason": None, "provider_hard_blocks": []},
        "components": {
            "quant": {"availability": "available", "contribution_available": True},
        },
        "agents": [_agent()],
        "risk_reasons": [
            {
                "agent_id": AGENT_ID,
                "symbol": "BTC/USD",
                "requested_action": "buy",
                "approved": True,
                "reason": "approved_entry",
                "n": 5,
                "last_at": NOW,
            },
        ],
        "decision_stats": [],
        "outcomes": [],
        "learning_backlog": {"missing_outcomes": 0},
        "learning_analyses": [],
        "challenger_states": {"marked_eligible": 1},
        "promotion_decisions": [],
        "research_recommendations": [],
        "schema_checks": {},
        "champion_health": {"status": "HEALTHY"},
    }
    evidence.update(overrides)
    if "missed_opportunities" not in overrides:
        # Default fixture: the trades the agents passed on would have been
        # profitable after costs, so activity-increasing hypotheses carry an
        # economic case. Tests of the economic gate override this.
        evidence["missed_opportunities"] = profitable_missed_rows(evidence.get("agents") or [])
        evidence["sections"] = {
            **(evidence.get("sections") or {}),
            "missed_opportunities": {"available": True, "error": None},
        }
    return evidence


def missed_rows(agents, *, forward: tuple[str, ...], kinds=("near_miss", "rejected_low_confidence"), n: int = 40,
                mfe: str = "2.0", mae: str = "0.5"):
    rows = []
    for agent in agents:
        for kind in kinds:
            for horizon in (240, 1440):
                for index in range(n):
                    rows.append({
                        "agent_id": agent.get("id"),
                        "genome_fingerprint": agent.get("genome_fingerprint"),
                        "strategy_version_id": agent.get("strategy_version_id"),
                        "kind": kind,
                        "horizon_minutes": horizon,
                        "forward_return_pct": Decimal(forward[index % len(forward)]),
                        "mfe_pct": Decimal(mfe),
                        "mae_pct": Decimal(mae),
                    })
    return rows


def profitable_missed_rows(agents):
    return missed_rows(agents, forward=("1.4", "1.8"))


def _outcome(
    *,
    outcome: str,
    net: str,
    ret: str,
    mfe: str,
    fee: str = "0.80",
    slippage: str = "0.10",
    exit_reason: str = "stop_loss_exit",
    regime: str = "range",
    index: int = 0,
):
    return {
        "agent_id": AGENT_ID,
        "symbol": "BTC/USD",
        "closed_at": NOW - timedelta(hours=index),
        "outcome": outcome,
        "net_trade_pnl_usd": Decimal(net),
        "net_return_pct": Decimal(ret),
        "exchange_fee_usd": Decimal(fee),
        "slippage_cost_usd": Decimal(slippage),
        "mfe_pct": Decimal(mfe),
        "mae_pct": Decimal("0.5"),
        "exit_reason": exit_reason,
        "excess_return_pct": None,
        "economic_pnl_after_entry_ai_cost_usd": Decimal(net),
        "primary_regime": regime,
    }


def _codes(report, severity=None):
    return {
        finding["code"]
        for finding in report["findings"]
        if severity is None or finding["severity"] == severity
    }


def _finding(report, code):
    return next(f for f in report["findings"] if f["code"] == code)


def test_clean_colony_reports_ok_and_has_no_authority() -> None:
    report = build_agent_advisor_report(_evidence())

    assert report["status"] == "OK"
    assert report["summary"]["critical"] == 0
    assert report["summary"]["warning"] == 0
    assert report["authority"] == AUTHORITY
    assert report["authority"]["ai_used"] is False
    assert all(
        value is False
        for key, value in report["authority"].items()
        if key != "observational_only"
    )
    json.dumps(report)


def test_friction_that_flips_a_gross_edge_is_critical() -> None:
    # Market moves were profitable before costs but every trade paid
    # 0.90 USD of fees + slippage.
    outcomes = [
        _outcome(
            outcome="loss",
            net="-0.20",
            ret="-0.20",
            mfe="0.60",
            exit_reason="score_exit",
            index=index,
        )
        for index in range(12)
    ]
    report = build_agent_advisor_report(_evidence(outcomes=outcomes))

    finding = _finding(report, "friction_destroys_edge")
    assert finding["severity"] == "critical"
    assert finding["hypothesis_family"] == "cost_aware_breakeven"
    assert finding["validation_path"][0] == "replay_runtime_faithful"
    assert finding["evidence"]["gross_pnl_before_friction_usd"] > 0
    assert report["status"] == "CRITICAL"
    agent_row = report["agents"][0]
    assert agent_row["primary_issue"] == "friction_destroys_edge"


def test_small_samples_never_exceed_info() -> None:
    outcomes = [
        _outcome(outcome="loss", net="-0.20", ret="-0.20", mfe="0.60", index=i)
        for i in range(6)
    ]
    report = build_agent_advisor_report(_evidence(outcomes=outcomes))

    for code in ("friction_destroys_edge", "agent_losing_money"):
        finding = _finding(report, code)
        assert finding["severity"] == "info"
        assert finding["evidence_strength"] == "anecdotal_n_lt_10"


def test_entry_and_exit_problems_are_separated_by_break_even_mfe() -> None:
    # Break-even with 40 bps fee and 5 bps slippage is about 0.85 %.
    no_opportunity = [
        _outcome(outcome="loss", net="-3", ret="-1.2", mfe="0.2", index=i)
        for i in range(8)
    ]
    giveback = [
        _outcome(
            outcome="loss",
            net="-2",
            ret="-0.8",
            mfe="1.5",
            exit_reason="score_exit",
            index=10 + i,
        )
        for i in range(4)
    ]
    report = build_agent_advisor_report(
        _evidence(outcomes=no_opportunity + giveback)
    )

    assert report["agents"][0]["primary_issue"] == "entries_without_opportunity"
    entry = _finding(report, "entries_without_opportunity")
    exit_ = _finding(report, "profit_giveback")
    assert entry["evidence"]["losses_without_opportunity"] == 8
    assert exit_["evidence"]["losses_after_giveback"] == 4
    assert "stop_loss_dominates" in _codes(report)


def test_regime_concentrated_losses_suggest_a_regime_filter() -> None:
    outcomes = [
        _outcome(
            outcome="loss",
            net="-5",
            ret="-1.5",
            mfe="0.2",
            regime="trend_down",
            index=i,
        )
        for i in range(10)
    ] + [
        _outcome(
            outcome="win",
            net="3",
            ret="1.4",
            mfe="2.0",
            exit_reason="take_profit_exit",
            regime="trend_up",
            index=20 + i,
        )
        for i in range(10)
    ]
    report = build_agent_advisor_report(_evidence(outcomes=outcomes))

    finding = _finding(report, "regime_concentrated_losses")
    assert finding["evidence"]["regime"] == "trend_down"
    assert finding["hypothesis_family"] == "regime_filter"


def test_single_regime_is_not_reported_as_concentrated() -> None:
    outcomes = [
        _outcome(outcome="loss", net="-5", ret="-1.5", mfe="0.2", index=i)
        for i in range(12)
    ]
    report = build_agent_advisor_report(_evidence(outcomes=outcomes))
    assert "regime_concentrated_losses" not in _codes(report)


def test_missing_freshness_timestamps_are_worded_as_missing() -> None:
    freshness = {
        **HEALTHY_FRESHNESS,
        "quant": {"status": "unknown", "age_seconds": None},
    }
    report = build_agent_advisor_report(_evidence(freshness=freshness))
    finding = _finding(report, "data_not_fresh")
    assert finding["title"]["en"] == "No quant snapshots were found"


def test_agent_reachability_uses_the_live_genome() -> None:
    from app.config import Settings
    from app.services.agent_advisor_repository import _agent_reachability
    from app.services.agent_strategy import SEED_AGENT_GENOMES

    settings = Settings(_env_file=None)
    genome = {
        key: value
        for key, value in SEED_AGENT_GENOMES[0].items()
        if key != "lineage"
    }
    run = {
        "id": "run-1",
        "quant_context": {"BTC/USD": {}},
        "outputs": [
            {"role": "macro", "output": {"macro_regime": "neutral"}},
        ],
        "final_decisions": {"decision_engine": "python_agent_strategy_v2"},
    }
    weighted, comparison = _agent_reachability(
        settings=settings,
        intelligence_run=run,
        agent={"lineage": "momentum-day", "genome": genome},
    )
    assert weighted is not None
    assert set(comparison) == {"legacy_retained_v1", "active_contributors_v2"}
    assert comparison["active_contributors_v2"]["required_component_gate"]["mode"] == "enforced"
    # Without a quant context the runtime cannot score at all.
    assert weighted["classification"] == "technically_broken"
    assert weighted["blocking_gate_by_symbol"] == {
        "BTC/USD": "quant_context_missing"
    }

    research_only, _ = _agent_reachability(
        settings=settings,
        intelligence_run=run,
        agent={
            "lineage": "trend-pullback-v1",
            "genome": {"strategy_type": "trend_pullback_v1"},
        },
    )
    assert research_only is None


def test_max_drawdown_lock_is_reported_as_critical_flow_lock() -> None:
    risk = [
        {
            "agent_id": AGENT_ID,
            "symbol": "BTC/USD",
            "requested_action": "buy",
            "approved": False,
            "reason": "max_drawdown_guard",
            "n": 40,
            "last_at": NOW,
        },
        {
            "agent_id": AGENT_ID,
            "symbol": "BTC/USD",
            "requested_action": "hold",
            "approved": False,
            "reason": "strategy_hold",
            "n": 1200,
            "last_at": NOW,
        },
    ]
    report = build_agent_advisor_report(_evidence(risk_reasons=risk))

    finding = _finding(report, "entries_blocked_by_risk_guard")
    assert finding["severity"] == "critical"
    assert finding["evidence"]["rejected_entry_reasons"] == {
        "max_drawdown_guard": 40
    }
    assert "flödeslås" in finding["action"]["sv"]
    assert report["agents"][0]["top_rejection_reason"] == "max_drawdown_guard"


def test_confidence_rejections_are_a_warning_with_genome_context() -> None:
    risk = [
        {
            "agent_id": AGENT_ID,
            "symbol": "ETH/USD",
            "requested_action": "buy",
            "approved": False,
            "reason": "confidence_below_threshold",
            "n": 12,
            "last_at": NOW,
        },
    ]
    report = build_agent_advisor_report(
        _evidence(
            risk_reasons=risk,
            agents=[_agent(min_confidence=0.40)],
        )
    )

    finding = _finding(report, "entries_blocked_by_risk_guard")
    assert finding["severity"] == "warning"
    assert finding["evidence"]["genome_min_confidence"] == 0.4
    assert "min_confidence 0.400" in finding["detail"]["en"]
    assert "entry_threshold 0.260" in finding["detail"]["en"]


def test_structurally_unreachable_agent_is_critical() -> None:
    risk = [
        {
            "agent_id": AGENT_ID,
            "symbol": "BTC/USD",
            "requested_action": "hold",
            "approved": False,
            "reason": "strategy_hold",
            "n": 1440,
            "last_at": NOW,
        },
    ]
    agent = _agent(
        reachability={
            "classification": "mathematically_unreachable",
            "blocking_gate_by_symbol": {
                "BTC/USD": "structural_max_below_threshold"
            },
            "max_reachable_buy_score": 0.2,
        }
    )
    report = build_agent_advisor_report(
        _evidence(risk_reasons=risk, agents=[agent])
    )

    finding = _finding(report, "agent_structurally_cannot_buy")
    assert finding["severity"] == "critical"
    assert "0.200" in finding["detail"]["sv"]
    assert report["agents"][0]["primary_issue"] == "agent_structurally_cannot_buy"


def test_score_gap_is_explained_when_nothing_blocks() -> None:
    risk = [
        {
            "agent_id": AGENT_ID,
            "symbol": "BTC/USD",
            "requested_action": "hold",
            "approved": False,
            "reason": "strategy_hold",
            "n": 1440,
            "last_at": NOW,
        },
    ]
    decisions = [
        {
            "agent_id": AGENT_ID,
            "symbol": "BTC/USD",
            "decisions": 1440,
            "buy_signals": 0,
            "max_score": Decimal("0.21"),
            "p90_score": 0.12,
            "critic_vetoes": 0,
            "higher_timeframe_vetoes": 0,
            "required_component_vetoes": 0,
        },
    ]
    report = build_agent_advisor_report(
        _evidence(
            risk_reasons=risk,
            decision_stats=decisions,
            agents=[_agent(reachability={"classification": "reachable_but_currently_below_threshold"})],
        )
    )

    finding = _finding(report, "score_never_reaches_threshold")
    assert finding["severity"] == "warning"
    assert "0.210" in finding["detail"]["en"]
    assert "0.050" in finding["detail"]["en"]


def test_vetoed_buys_are_attributed_to_filters() -> None:
    risk = [
        {
            "agent_id": AGENT_ID,
            "symbol": "BTC/USD",
            "requested_action": "hold",
            "approved": False,
            "reason": "strategy_hold",
            "n": 100,
            "last_at": NOW,
        },
    ]
    decisions = [
        {
            "agent_id": AGENT_ID,
            "symbol": "BTC/USD",
            "decisions": 100,
            "buy_signals": 0,
            "max_score": 0.4,
            "p90_score": 0.3,
            "critic_vetoes": 1,
            "higher_timeframe_vetoes": 9,
            "required_component_vetoes": 0,
        },
    ]
    report = build_agent_advisor_report(
        _evidence(risk_reasons=risk, decision_stats=decisions)
    )

    finding = _finding(report, "buy_signals_vetoed")
    assert finding["evidence"]["higher_timeframe_vetoes"] == 9


def test_agent_without_evaluations_while_colony_is_fresh_is_critical() -> None:
    report = build_agent_advisor_report(_evidence(risk_reasons=[]))
    assert _finding(report, "agent_not_evaluated")["severity"] == "critical"


def test_stale_colony_is_reported_once_at_system_level() -> None:
    freshness = {
        **HEALTHY_FRESHNESS,
        "colony_decisions": {"status": "stale", "age_seconds": 7200},
    }
    report = build_agent_advisor_report(
        _evidence(risk_reasons=[], freshness=freshness)
    )

    assert "agent_not_evaluated" not in _codes(report)
    stale = _finding(report, "data_not_fresh")
    assert stale["severity"] == "critical"
    assert "120 min" in stale["title"]["sv"]


def test_learning_disabled_with_backlog_is_critical() -> None:
    settings = {**ALL_FLAGS_ON, "learning_enabled": False}
    report = build_agent_advisor_report(
        _evidence(
            settings=settings,
            learning_backlog={"missing_outcomes": 4},
        )
    )

    finding = _finding(report, "learning_worker_disabled")
    assert finding["severity"] == "critical"
    assert finding["evidence"]["missing_outcomes"] == 4


def test_disabled_improvement_loop_is_information_only() -> None:
    settings = {
        **ALL_FLAGS_ON,
        "research_auto_challenger_enabled": False,
        "paper_shadow_enabled": False,
    }
    report = build_agent_advisor_report(_evidence(settings=settings))

    finding = _finding(report, "improvement_loop_disabled")
    assert finding["severity"] == "info"
    assert finding["evidence"]["disabled_flags"] == [
        "RESEARCH_AUTO_CHALLENGER_ENABLED",
        "PAPER_SHADOW_ENABLED",
    ]


def test_halt_reason_constraint_mismatch_is_detected() -> None:
    definition = (
        "CHECK (((execution_halt_reason IS NULL) OR (execution_halt_reason "
        "= ANY (ARRAY['TECHNICAL_FAILURE'::text, "
        "'DATA_INTEGRITY_FAILURE'::text, 'MANUAL_SAFETY_STOP'::text]))))"
    )
    latent = build_agent_advisor_report(
        _evidence(
            schema_checks={"agents_execution_halt_reason_check": definition}
        )
    )
    assert _finding(latent, "halt_reason_constraint_mismatch")["severity"] == "warning"

    enabled = build_agent_advisor_report(
        _evidence(
            settings={**ALL_FLAGS_ON, "paper_champion_health_halt_enabled": True},
            schema_checks={"agents_execution_halt_reason_check": definition},
        )
    )
    assert _finding(enabled, "halt_reason_constraint_mismatch")["severity"] == "critical"

    fixed = build_agent_advisor_report(
        _evidence(
            schema_checks={
                "agents_execution_halt_reason_check": (
                    definition + " OR execution_halt_reason LIKE "
                    "'CHAMPION_HEALTH_DEGRADED_V1:%'"
                )
            }
        )
    )
    assert "halt_reason_constraint_mismatch" not in _codes(fixed)


def test_unavailable_evidence_makes_the_report_incomplete() -> None:
    sections = {
        "agents": {"available": True, "error": None},
        "outcomes": {"available": False, "error": "OperationalError: boom"},
    }
    report = build_agent_advisor_report(_evidence(sections=sections))

    assert report["status"] == "INCOMPLETE"
    finding = _finding(report, "advisor_evidence_unavailable")
    assert finding["evidence"]["error"] == "OperationalError: boom"


def test_component_unavailable_lists_blocked_agents() -> None:
    components = {
        "quant": {"availability": "available", "contribution_available": True},
        "macro": {
            "availability": "missing",
            "contribution_available": False,
            "reason": "claude_macro_disabled",
        },
    }
    agent = _agent(
        reachability={
            "classification": "component_blocked",
            "blocking_components": ["macro"],
            "blocking_gate_by_symbol": {"BTC/USD": "required_component:macro"},
        }
    )
    report = build_agent_advisor_report(
        _evidence(components=components, agents=[agent])
    )

    finding = _finding(report, "component_unavailable")
    assert finding["severity"] == "critical"
    assert finding["evidence"]["blocked_agents"] == ["#7 momentum-day"]


def test_learning_floor_progress_is_reported_per_lineage_and_symbol() -> None:
    outcomes = [
        _outcome(outcome="win", net="2", ret="1", mfe="2", index=i)
        for i in range(4)
    ] + [
        _outcome(outcome="loss", net="-1", ret="-0.5", mfe="0.2", index=10 + i)
        for i in range(3)
    ]
    report = build_agent_advisor_report(_evidence(outcomes=outcomes))

    finding = _finding(report, "learning_evidence_below_floor")
    assert finding["scope"]["symbol"] == "BTC/USD"
    assert finding["evidence"]["outcomes"] == 7
    assert "23" in finding["detail"]["en"]


def test_research_recommendations_are_surfaced_as_tests() -> None:
    recommendations = [
        {
            "candidate_id": "33333333-3333-4333-8333-333333333333",
            "candidate_title": "RSI pullback",
            "recommendation_key": "rsi_14_15m_lte",
            "priority": 1,
            "priority_score": Decimal("0.71"),
            "hypothesis": "Tighten RSI entry to 35",
            "proposed_test": {"mutation": "tighten_threshold"},
            "association_evidence_strength": "moderate",
            "causal_evidence_strength": "not_tested",
            "estimated_test_cost": "low",
            "test_design": "single-rule counterfactual",
            "status": "proposed",
        }
    ]
    report = build_agent_advisor_report(
        _evidence(research_recommendations=recommendations)
    )

    finding = _finding(report, "research_recommendation")
    assert finding["category"] == "research"
    assert finding["validation_path"] is not None
    assert finding["scope"]["candidate_id"].startswith("3333")


def test_fingerprint_ignores_generation_time() -> None:
    first = build_agent_advisor_report(_evidence())
    second = build_agent_advisor_report(
        _evidence(generated_at=NOW + timedelta(minutes=5))
    )
    assert first["evidence_fingerprint"] == second["evidence_fingerprint"]


def test_findings_are_sorted_by_severity() -> None:
    settings = {**ALL_FLAGS_ON, "learning_enabled": False}
    outcomes = [
        _outcome(outcome="loss", net="-0.2", ret="-0.2", mfe="0.6", index=i)
        for i in range(12)
    ]
    report = build_agent_advisor_report(
        _evidence(settings=settings, outcomes=outcomes)
    )
    order = {"critical": 0, "warning": 1, "info": 2}
    ranks = [order[finding["severity"]] for finding in report["findings"]]
    assert ranks == sorted(ranks)


class FakeAdvisorRepository:
    def __init__(self) -> None:
        self.calls = []

    async def collect_evidence(self, **kwargs):
        self.calls.append(kwargs)
        return _evidence()


def _client(monkeypatch):
    repository = FakeAdvisorRepository()

    async def authenticated_user():
        return {"id": "22222222-2222-4222-8222-222222222222"}

    app.dependency_overrides[require_authenticated_user] = authenticated_user
    monkeypatch.setattr(
        main_module,
        "_require_agent_advisor_repository",
        lambda: repository,
    )
    return TestClient(app), repository


def test_advisor_endpoint_returns_report(monkeypatch) -> None:
    client, repository = _client(monkeypatch)
    try:
        response = client.get(
            "/v1/advisor/report",
            params={"decision_hours": 48, "outcome_days": 14},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert body["version"] == "agent-strategy-advisor-v2"
    assert body["status"] == "OK"
    assert repository.calls == [{"decision_hours": 48, "outcome_days": 14}]


def test_advisor_endpoint_validates_windows(monkeypatch) -> None:
    client, repository = _client(monkeypatch)
    try:
        hours = client.get("/v1/advisor/report", params={"decision_hours": 0})
        days = client.get("/v1/advisor/report", params={"outcome_days": 365})
    finally:
        app.dependency_overrides.clear()

    assert hours.status_code == 400
    assert days.status_code == 400
    assert repository.calls == []


def test_advisor_endpoint_requires_authentication() -> None:
    app.dependency_overrides.clear()
    response = TestClient(app).get("/v1/advisor/report")
    assert response.status_code in {401, 403}



def test_previous_genome_outcomes_are_not_current_strategy_profit() -> None:
    old = _outcome(outcome="loss", net="-25", ret="-2.5", mfe="0.1")
    old["entry_genome_fingerprint"] = "old-genome"
    current = _outcome(outcome="win", net="2", ret="0.2", mfe="1.5", index=1)
    current["entry_genome_fingerprint"] = "current-genome"
    rows = list(_evidence()["risk_reasons"])
    rows[0] = {**rows[0], "genome_fingerprint": "current-genome"}
    report = build_agent_advisor_report(
        _evidence(
            agents=[_agent(genome_fingerprint="current-genome")],
            risk_reasons=rows,
            outcomes=[old, current],
        )
    )
    assert report["agents"][0]["outcomes"] == 1
    assert report["agents"][0]["net_pnl_usd"] == 2
    assert report["summary"]["net_pnl_usd"] == 2
    assert report["summary"]["closed_outcomes"] == 1
    assert report["summary"]["excluded_historical_outcomes"] == 1
    assert "historical_strategy_outcomes_excluded" in _codes(report)
    assert "agent_losing_money" not in _codes(report)


def test_unavailable_outcome_and_risk_sources_do_not_look_like_zero() -> None:
    sections = {
        "agents": {"available": True},
        "risk_evaluations": {"available": False, "error": "database timeout"},
        "decisions": {"available": False, "error": "database timeout"},
        "outcomes": {"available": False, "error": "database timeout"},
    }
    report = build_agent_advisor_report(
        _evidence(sections=sections, risk_reasons=[], outcomes=[])
    )
    assert report["status"] == "INCOMPLETE"
    assert report["agents"][0]["evaluations"] is None
    assert report["agents"][0]["outcomes"] is None
    assert report["summary"]["closed_outcomes"] is None
    assert report["summary"]["net_pnl_usd"] is None
    assert "agent_not_evaluated" not in _codes(report)
    assert "no_learning_evidence" not in _codes(report)


def test_fingerprint_ignores_sliding_window_clock_cutoffs() -> None:
    first = _evidence()
    second = _evidence()
    first["window"] = {**first["window"], "decision_since": NOW, "outcome_since": NOW}
    second["window"] = {
        **second["window"],
        "decision_since": NOW + timedelta(seconds=60),
        "outcome_since": NOW + timedelta(seconds=60),
    }
    assert (
        build_agent_advisor_report(first)["evidence_fingerprint"]
        == build_agent_advisor_report(second)["evidence_fingerprint"]
    )


def test_approved_buy_without_order_is_visible() -> None:
    data = [{
        "agent_id": AGENT_ID,
        "approved_buy_decisions": 5,
        "decisions_with_orders": 0,
        "decisions_with_fills": 0,
        "missing_orders": 5,
        "unfilled_orders": 0,
        "rejected_or_cancelled_orders": 0,
    }]
    report = build_agent_advisor_report(_evidence(execution_path=data))
    finding = _finding(report, "approved_buy_missing_order")
    assert finding["severity"] == "critical"
    assert finding["evidence"]["missing_orders_after_10m"] == 5
    assert report["agents"][0]["primary_issue"] == "approved_buy_missing_order"
    assert report["summary"]["agents_with_buy_fills"] == 0


def test_approved_order_without_fill_is_not_counted_as_trade() -> None:
    data = [{
        "agent_id": AGENT_ID,
        "approved_buy_decisions": 5,
        "decisions_with_orders": 5,
        "decisions_with_fills": 2,
        "missing_orders": 0,
        "unfilled_orders": 3,
        "rejected_or_cancelled_orders": 2,
    }]
    report = build_agent_advisor_report(_evidence(execution_path=data))
    assert report["agents"][0]["approved_entries"] == 5
    assert report["agents"][0]["submitted_buy_orders"] == 5
    assert report["agents"][0]["filled_buy_decisions"] == 2
    assert report["summary"]["agents_with_buy_fills"] == 1
    finding = _finding(report, "buy_order_without_fill")
    assert finding["severity"] == "warning"
    assert finding["evidence"]["rejected_or_cancelled_orders_after_10m"] == 2


def test_filled_approved_buys_have_no_execution_failure() -> None:
    data = [{
        "agent_id": AGENT_ID,
        "approved_buy_decisions": 5,
        "decisions_with_orders": 5,
        "decisions_with_fills": 5,
        "missing_orders": 0,
        "unfilled_orders": 0,
        "rejected_or_cancelled_orders": 0,
    }]
    report = build_agent_advisor_report(_evidence(execution_path=data))
    assert "approved_buy_missing_order" not in _codes(report)
    assert "buy_order_without_fill" not in _codes(report)


def test_immutable_strategy_version_wins_over_matching_genome_hash() -> None:
    old = _outcome(outcome="loss", net="-25", ret="-2.5", mfe="0.1")
    old["entry_genome_fingerprint"] = "same-hash"
    old["entry_strategy_version_id"] = "old-version"
    current = _outcome(outcome="win", net="2", ret="0.2", mfe="1.5", index=1)
    current["entry_genome_fingerprint"] = "same-hash"
    current["entry_strategy_version_id"] = "current-version"
    template = _evidence()["risk_reasons"][0]
    risks = [
        {**template, "genome_fingerprint": "same-hash",
         "strategy_version_id": "old-version", "n": 8},
        {**template, "genome_fingerprint": "same-hash",
         "strategy_version_id": "current-version", "n": 2},
    ]
    report = build_agent_advisor_report(_evidence(
        agents=[_agent(genome_fingerprint="same-hash",
                       strategy_version_id="current-version")],
        risk_reasons=risks, outcomes=[old, current],
    ))
    assert report["agents"][0]["approved_entries"] == 2
    assert report["agents"][0]["outcomes"] == 1
    assert report["summary"]["net_pnl_usd"] == 2
    assert report["summary"]["excluded_historical_outcomes"] == 1
    assert _finding(report, "learning_evidence_below_floor")["scope"][
        "strategy_version_id"
    ] == "current-version"


def test_learning_floors_exclude_old_strategy_version_outcomes() -> None:
    outcomes = [
        {**_outcome(outcome="loss", net="-2", ret="-1", mfe="0.2", index=i),
         "entry_genome_fingerprint": "same-hash",
         "entry_strategy_version_id": "old-version"}
        for i in range(30)
    ]
    report = build_agent_advisor_report(_evidence(
        agents=[_agent(genome_fingerprint="same-hash",
                       strategy_version_id="current-version")],
        outcomes=outcomes,
    ))
    assert "learning_evidence_below_floor" not in _codes(report)
    finding = _finding(report, "no_learning_evidence")
    assert finding["scope"]["strategy_version_id"] == "current-version"
    assert report["agents"][0]["outcomes"] == 0


def test_execution_source_unavailable_does_not_look_like_zero_fills() -> None:
    sections = {
        **_evidence()["sections"],
        "executions": {"available": False, "error": "database unavailable"},
    }
    report = build_agent_advisor_report(_evidence(sections=sections))
    assert report["status"] == "INCOMPLETE"
    assert report["agents"][0]["submitted_buy_orders"] is None
    assert report["agents"][0]["filled_buy_decisions"] is None
    assert report["summary"]["agents_with_buy_fills"] is None
    assert "approved_buy_missing_order" not in _codes(report)


def test_execution_sql_compiles_on_canonical_postgres() -> None:
    import asyncio
    import os
    from uuid import uuid4

    import pytest
    from psycopg import AsyncConnection
    from psycopg.rows import dict_row

    from app.services.agent_advisor_repository import PostgresAgentAdvisorRepository

    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("requires canonical migrated TEST_DATABASE_URL")

    async def check() -> list[dict]:
        async with await AsyncConnection.connect(
            database_url, row_factory=dict_row, autocommit=True,
        ) as conn:
            repository = object.__new__(PostgresAgentAdvisorRepository)
            return await repository._execution_path(
                conn, [uuid4()], NOW - timedelta(days=1), NOW,
            )

    assert asyncio.run(check()) == []


def test_agent_report_exposes_shared_read_only_diagnosis() -> None:
    report = build_agent_advisor_report(_evidence())
    agent = report["agents"][0]
    diagnosis = agent["self_diagnosis"]
    assert diagnosis["version"] == "agent-self-diagnosis-v1"
    assert diagnosis["health"]["lifecycle_state"] == "ACTIVE"
    assert diagnosis["signals"]["decisions_in_window"] == agent["evidence_status"]["decisions_in_window"]
    assert diagnosis["risk_guard"]["approved_entries_in_window"] == agent["approved_entries"]
    assert diagnosis["authority"]["observational_only"] is True
    assert diagnosis["authority"]["automatic_repair"] is False
    assert diagnosis["authority"]["live_execution"] is False
    json.dumps(diagnosis)
