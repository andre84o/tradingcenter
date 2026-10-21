"""Strategy-scoped isolation: what one strategy (or one AI repair for one
strategy) changes stays with that strategy.

A strategy's own behaviour lives in data that belongs to it (its genome, its
``research_rule_spec_v1`` and feature specs). These tests pin that

- changing strategy A's genome or rule spec does not change strategy B,
  and evaluating A leaves no trace in B or in shared state;
- shared research code is driven by each genome alone (backward compatible
  for strategies that do not use a new field);
- a genome can never relax the colony-wide Risk Guard limits or the
  execution halt, and LIVE stays locked;
- the AI code repair cannot widen its permissions through a strategy or
  candidate id, cannot change global settings, and a plan that needs shared
  trading code is handed to a person.

No database, network or AI.
"""

from copy import deepcopy
from decimal import Decimal

import pytest

from app.config import Settings
from app.domain.models import ExecutionMode, TradeAction
from app.services import capability_repair_policy as policy
from app.services.capability_analysis import assess_repair
from app.services.risk import RECOVERY_RISK_POLICY_VERSION, RiskContext, evaluate_risk
from app.services.strategy_registry import (
    RESEARCH_RULE_SPEC_V1,
    evaluate_registered_strategy,
    required_timeframes_for_genome,
)

BASE = "c" * 40


def _rule_genome(*, lineage: str, timeframe: int = 15, exit_value: str = "bearish") -> dict:
    return {
        "lineage": lineage,
        "strategy_type": RESEARCH_RULE_SPEC_V1.strategy_type,
        "trading_style": "day",
        "rule_spec": {
            "version": "research_rule_spec_v1",
            "direction": "long",
            "entry_logic": "all",
            "exit_logic": "any",
            "required_features": [],
            "entry_rules": [
                {"timeframe_minutes": timeframe, "feature": "candle_color", "operator": "eq", "value": "bullish"},
            ],
            "exit_rules": [
                {"timeframe_minutes": timeframe, "feature": "candle_color", "operator": "eq", "value": exit_value},
            ],
        },
    }


def _snapshots(color: str) -> dict:
    return {
        tf: {"close_price": "100", "candle_color": color, "higher_high": True}
        for tf in (15, 60)
    }


def _signal(genome: dict, color: str):
    signal = evaluate_registered_strategy(
        genome=genome, snapshots=_snapshots(color), current_price=Decimal("100")
    )
    assert signal is not None
    return signal.action, signal.snapshot.get("entry_allowed"), signal.snapshot.get("exit_triggered")


# --- strategy A versus strategy B ---------------------------------------------


def test_changing_strategy_a_does_not_change_strategy_b() -> None:
    a = _rule_genome(lineage="strategy-a")
    b = _rule_genome(lineage="strategy-b")
    b_frozen = deepcopy(b)
    before = {color: _signal(b, color) for color in ("bullish", "bearish", "neutral")}

    # A gets a different exit rule and timeframe (a strategy-specific change).
    a["rule_spec"]["exit_rules"][0]["value"] = "neutral"
    for rule in a["rule_spec"]["entry_rules"] + a["rule_spec"]["exit_rules"]:
        rule["timeframe_minutes"] = 60
    assert _signal(a, "neutral")[0] == TradeAction.SELL
    assert required_timeframes_for_genome(a) == (60,)

    after = {color: _signal(b, color) for color in ("bullish", "bearish", "neutral")}
    assert after == before
    assert b == b_frozen
    assert required_timeframes_for_genome(b) == (15,)
    assert _signal(b, "neutral")[0] == TradeAction.HOLD


def test_evaluation_never_mutates_a_genome_or_leaks_between_strategies() -> None:
    a = _rule_genome(lineage="strategy-a", exit_value="neutral")
    b = _rule_genome(lineage="strategy-b")
    a_frozen, b_frozen = deepcopy(a), deepcopy(b)
    first = _signal(b, "neutral")
    for _ in range(3):
        _signal(a, "neutral")
        _signal(a, "bullish")
    assert _signal(b, "neutral") == first
    assert (a, b) == (a_frozen, b_frozen)


def test_shared_evaluator_is_backward_compatible_for_genomes_without_new_fields() -> None:
    # A genome without the optional research fields (exit policy, entry risk,
    # feature history) keeps its plain rule-spec behaviour.
    plain = _rule_genome(lineage="plain")
    assert _signal(plain, "bullish")[0] == TradeAction.BUY
    assert _signal(plain, "bearish")[0] == TradeAction.SELL
    assert _signal(plain, "neutral")[0] == TradeAction.HOLD
    extended = {
        **_rule_genome(lineage="extended"),
        "research_exit_policy": {
            "policy_version": "profit-protection-trailing-v1",
            "activation_pct": 0.01,
            "trail_pct": 0.01,
        },
    }
    # The new field on another strategy changes nothing for the plain one.
    _signal(extended, "bullish")
    assert _signal(plain, "bullish")[0] == TradeAction.BUY


# --- Risk Guard: global limits are not per strategy ---------------------------


def _genome(**overrides) -> dict:
    values = {
        "min_confidence": 0.30,
        "risk_per_trade_pct": 0.02,
        "entry_cash_pct": 1.0,
        "max_position_pct": 1.0,
        "stop_loss_pct": 0.02,
        "take_profit_rr": 2.0,
        "max_drawdown_pct": 0.5,
        "cooldown_minutes": 0,
        "min_notional_usd": 5,
    }
    values.update(overrides)
    return values


def _context(genome: dict, **overrides) -> RiskContext:
    values = {
        "agent_status": "active",
        "net_equity_usd": Decimal("100"),
        "peak_net_equity_usd": Decimal("100"),
        "cash_balance_usd": Decimal("1000"),
        "position_quantity": Decimal("0"),
        "market_price_usd": Decimal("100"),
        "last_trade_at": None,
        "genome": genome,
        "risk_policy_version": RECOVERY_RISK_POLICY_VERSION,
        "lifecycle_policy_version": "lifecycle-policy-v1",
        "lifecycle_state": "ACTIVE",
    }
    values.update(overrides)
    return RiskContext(**values)


def _buy(context: RiskContext):
    return evaluate_risk(
        action=TradeAction.BUY, confidence=Decimal("0.90"), context=context, fee_bps=Decimal("0")
    )


# Keys a strategy genome might carry to try to relax a colony-wide guard.
_RELAXING_KEYS = {
    "colony_max_daily_loss_pct": 1,
    "colony_max_total_exposure_pct": 1,
    "max_daily_loss_pct": 1,
    "execution_halted": False,
    "live_trading_enabled": True,
    "risk_policy_version": "none",
}


def test_a_genome_cannot_relax_the_colony_daily_loss_guard() -> None:
    colony = {
        "colony_starting_net_equity_usd": Decimal("1000"),
        "colony_current_net_equity_usd": Decimal("940"),
        "colony_max_daily_loss_pct": Decimal("0.05"),
    }
    for genome in (_genome(), _genome(**_RELAXING_KEYS)):
        assert _buy(_context(genome, **colony)).reason == "colony_daily_loss_guard"


def test_a_genome_cannot_lift_the_execution_halt() -> None:
    for genome in (_genome(), _genome(**_RELAXING_KEYS)):
        approval = _buy(_context(genome, execution_halted=True))
        assert approval.approved is False and approval.reason == "execution_halted"


def test_a_genome_cannot_widen_the_colony_exposure_cap() -> None:
    colony = {
        "colony_starting_net_equity_usd": Decimal("1000"),
        "colony_current_net_equity_usd": Decimal("1000"),
        "colony_total_exposure_usd": Decimal("500"),
        "colony_max_total_exposure_pct": Decimal("0.50"),
    }
    plain = _buy(_context(_genome(), **colony))
    relaxed = _buy(_context(_genome(**_RELAXING_KEYS), **colony))
    assert (plain.approved, plain.reason) == (False, "colony_total_exposure_guard")
    assert (relaxed.approved, relaxed.reason) == (plain.approved, plain.reason)


def test_one_strategys_risk_profile_does_not_change_anothers_decision() -> None:
    conservative = _context(_genome(max_position_pct=0.10, risk_per_trade_pct=0.005))
    first = _buy(conservative)
    _buy(_context(_genome(max_position_pct=1.0, risk_per_trade_pct=0.05)))
    again = _buy(conservative)
    assert first.approved is True
    assert (again.approved, again.reason, again.approved_notional_usd) == (
        first.approved,
        first.reason,
        first.approved_notional_usd,
    )


# --- LIVE stays locked --------------------------------------------------------


def test_live_is_locked_by_default_and_needs_both_explicit_settings() -> None:
    settings = Settings(_env_file=None)
    assert settings.live_trading_enabled is False
    assert settings.execution_mode != ExecutionMode.LIVE
    with pytest.raises(ValueError):
        Settings(_env_file=None, execution_mode="live")
    with pytest.raises(ValueError):
        Settings(_env_file=None, execution_mode="live", live_trading_enabled=True)


# --- the AI code repair cannot widen its scope through a strategy -------------


def _manifest(**overrides):
    values = dict(
        job_id="11111111-2222-3333-4444-555555555555",
        approval_fingerprint="a" * 64,
        plan_fingerprint="b" * 64,
        base_commit=BASE,
        approved_files=["backend/app/services/research_feature_builder.py"],
        affected_candidates=["cand-a"],
        budget_usd=5,
        brief="brief",
        dispatch_nonce="0123456789abcdef0123456789abcdef",
        issued_at=1_800_000_000,
    )
    values.update(overrides)
    return policy.build_manifest(**values)


def _change(path: str) -> dict:
    import base64
    import hashlib

    content = b"x = 1\n"
    return {
        "path": path,
        "kind": "modified",
        "sha256": hashlib.sha256(content).hexdigest(),
        "size": len(content),
        "content_b64": base64.b64encode(content).decode(),
    }


@pytest.mark.parametrize(
    "candidate",
    [
        "../../.github/workflows/capability-repair-agent.yml",
        "backend/app/services/risk.py",
        "backend/app/config.py",
        "cand-b",
        "*",
    ],
)
def test_a_candidate_or_strategy_id_never_grants_files(candidate) -> None:
    manifest = _manifest(affected_candidates=["cand-a", candidate])
    assert manifest["approved_files"] == ["backend/app/services/research_feature_builder.py"]
    for path in ("backend/app/services/risk.py", "backend/app/config.py",
                 ".github/workflows/capability-repair-agent.yml", "backend/app/services/strategy_registry.py"):
        with pytest.raises(policy.RepairPolicyError):
            policy.check_changes({"changes": [_change(path)]}, manifest)


@pytest.mark.parametrize(
    "path",
    [
        "backend/app/services/risk.py",
        "backend/app/services/paper_research_exits.py",
        "backend/app/services/strategy_registry.py",
        "backend/app/services/agent_strategy.py",
        "backend/app/services/backtest.py",
        "backend/app/services/walk_forward_runner.py",
        "backend/app/services/research_validation.py",
        "backend/app/services/research_timeframe_synthesis.py",
        "backend/app/services/okx_market_data.py",
        "backend/app/domain/models.py",
    ],
)
def test_shared_trading_code_needs_a_separate_decision(path) -> None:
    assert policy.requires_strategy_scoped_decision([path]) is True
    assert policy.path_allowed(path) is False
    with pytest.raises(policy.RepairPolicyError):
        policy.approved_files_for_plan([path])


@pytest.mark.parametrize(
    "path",
    ["backend/app/config.py", ".env", "deploy/tradingcenter.env", "backend/app/workers/colony.py",
     "backend/postgres/migrations/097_x.sql", "backend/app/ai/catalog.py"],
)
def test_the_repair_cannot_change_global_settings(path) -> None:
    assert policy.path_allowed(path) is False
    with pytest.raises(policy.RepairPolicyError):
        policy.approved_files_for_plan([path])


def test_a_plan_that_touches_shared_trading_code_is_never_auto_repaired() -> None:
    issue = {
        "problem": {"class": "registry_mapping"},
        "workflow": {"status": "new"},
        "stale": False,
    }
    analysis = {
        "status": "valid",
        "ai_suitable_for_auto_repair": True,
        "risk": "low",
        "scope": "small",
        "needs_more_info": False,
        "root_cause_certainty": "verified",
        "plan": {"files": ["backend/app/services/research_feature_builder.py", "backend/app/services/risk.py"]},
    }
    assessment = assess_repair(analysis, issue=issue, agent_enabled=True, budget_usd=5)
    assert assessment["auto_repair_eligible"] is False
    assert "requires_strategy_scoped_decision" in assessment["reasons"]
    analysis["plan"]["files"] = ["backend/app/services/research_feature_builder.py"]
    assert "requires_strategy_scoped_decision" not in assess_repair(
        analysis, issue=issue, agent_enabled=True, budget_usd=5
    )["reasons"]
