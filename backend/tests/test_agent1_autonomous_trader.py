"""Agent #1 Autonomous Trader v1 (docs/agent1-autonomous-trader.md)."""

import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.config import Settings
from app.domain.models import ExecutionMode, TradeAction
from app.services.agent_strategy import SEED_AGENT_GENOMES, evaluate_agent_signal
from app.services.autonomous_trader import (
    bootstrap_genome_from_seed,
    build_children,
    diagnose,
    evaluate_autonomous_trader_signal,
    genome_diff,
    mutate_genome,
    resolve_autonomous_trader_identity,
    risk_adaptation,
    validate_autonomous_genome,
)
from app.services.autonomous_trader_risk_policy import (
    AUTONOMOUS_TRADER_RISK_POLICY,
    autonomous_position_sizing,
    planned_loss_fraction,
)
from app.services.risk import RiskContext, evaluate_risk
from app.services.strategy_registry import (
    get_strategy_definition,
    required_timeframes_for_genome,
)
from app.workers import colony as colony_worker

AGENT_ID = uuid4()


def seed(lineage: str) -> dict:
    return deepcopy(next(g for g in SEED_AGENT_GENOMES if g["lineage"] == lineage))


def g0() -> dict:
    return bootstrap_genome_from_seed(seed("conservative-day"))


def snap(score: float, interval: int = 15) -> dict:
    """A closed-candle Quant snapshot whose indicators all point to score."""
    return {
        "interval_minutes": interval,
        "close_price": 100.0,
        "rsi_14": 50 + 20 * score,
        "macd_histogram": score,
        "atr_14": 1.0,
        "momentum_10_pct": 2 * score,
        "vwap_20": 100 - score,
        "volume_ratio_20": 1.2,
        "score": 0.0,  # shared Quant score: deliberately neutral
        "bias": "neutral",
        "id": interval,
    }


def snapshots(score: float = 0.8) -> dict:
    return {str(tf): snap(score, tf) for tf in (1, 5, 15, 60, 240, 1440)}


def ai_free_run(score: float = 0.8) -> dict:
    """An intelligence run without News, Macro, Chief or Critic output."""
    return {
        "id": uuid4(),
        "outputs": [],
        "final_decisions": {"decision_engine": "python_agent_strategy_v2"},
        "quant_context": {"BTC/USD": snapshots(score)},
    }


def risk_context(genome: dict, **overrides) -> RiskContext:
    values = dict(
        agent_status="active",
        net_equity_usd=Decimal("1000"),
        peak_net_equity_usd=Decimal("1000"),
        cash_balance_usd=Decimal("1000"),
        position_quantity=Decimal("0"),
        market_price_usd=Decimal("100"),
        last_trade_at=None,
        genome=genome,
        autonomous_trader=True,
    )
    values.update(overrides)
    return RiskContext(**values)


def settings(**overrides) -> SimpleNamespace:
    values = dict(
        agent1_autonomous_trader_enabled=True,
        agent1_autonomous_trader_agent_id=str(AGENT_ID),
        agent1_autonomous_trader_agent_number=1,
        execution_mode=ExecutionMode.PAPER,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


def agent(**overrides) -> dict:
    values = {
        "id": AGENT_ID,
        "agent_number": 1,
        "lineage": "conservative-day",
        "generation": 0,
        "execution_mode": "paper",
    }
    values.update(overrides)
    return values


# ---------------------------------------------------------------- genome


def test_g0_is_valid_and_has_no_shared_ai_inputs():
    genome = g0()
    assert validate_autonomous_genome(genome) == []
    for key in ("weights", "news_entry_filter", "max_event_risk"):
        assert key not in genome
    seed_genome = seed("conservative-day")
    assert genome["entry_threshold"] == seed_genome["entry_threshold"]
    assert genome["timeframe_weights"] == seed_genome["timeframe_weights"]
    assert "higher_timeframe_entry_filter" not in genome


@pytest.mark.parametrize(
    "key,value",
    [
        ("risk_per_trade_pct", 0.011),
        ("entry_cash_pct", 0.16),
        ("max_position_pct", 0.20),
        ("stop_loss_pct", 0.045),
        ("stop_loss_pct", 0.004),
        ("max_drawdown_pct", 0.12),
    ],
)
def test_genome_above_fixed_policy_is_invalid_and_rejected_by_risk_guard(
    key, value
):
    genome = {**g0(), key: value}
    assert validate_autonomous_genome(genome)
    approval = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.9"),
        context=risk_context(genome),
        fee_bps=Decimal("10"),
    )
    assert approval.approved is False
    assert approval.reason == "autonomous_policy_genome_violation"


@pytest.mark.parametrize(
    "key,value",
    [
        ("weights", {"quant": 1, "news": 1, "macro": 1, "chief": 1}),
        ("news_entry_filter", {"version": "news-entry-filter-v1"}),
        ("max_event_risk", 0.4),
        ("required_components", ["macro"]),
        ("research_exit_policy", {}),
    ],
)
def test_genome_cannot_reintroduce_shared_ai_or_unknown_keys(key, value):
    errors = validate_autonomous_genome({**g0(), key: value})
    assert any(error.startswith(f"{key}:") for error in errors)


def test_she_can_raise_and_lower_parameters_within_bounds():
    parent = g0()
    for parameter in (
        "entry_threshold",
        "exit_threshold",
        "min_confidence",
        "stop_loss_pct",
        "take_profit_rr",
        "risk_per_trade_pct",
        "entry_cash_pct",
        "max_position_pct",
        "cooldown_minutes",
        "indicator_weights.rsi",
        "indicator_weights.bollinger",
        "timeframe_weights.15",
    ):
        for direction in ("increase", "decrease"):
            child = mutate_genome(parent, parameter=parameter, direction=direction)
            if child is None:
                continue  # at a bound already
            assert validate_autonomous_genome(child) == []
            diff = genome_diff(parent, child)
            assert [row["path"] for row in diff] == [parameter]
    # Lower risk is always possible; more risk only up to the policy.
    assert mutate_genome(parent, parameter="risk_per_trade_pct", direction="decrease")
    at_cap = {**parent, "risk_per_trade_pct": 0.01}
    assert mutate_genome(at_cap, parameter="risk_per_trade_pct", direction="increase") is None
    assert mutate_genome(parent, parameter="weights.news", direction="increase") is None


# ---------------------------------------------------------------- signal


def test_she_buys_without_news_macro_chief_or_critic():
    signal = evaluate_agent_signal(
        genome=g0(),
        symbol="BTC/USD",
        intelligence_run=ai_free_run(0.8),
        autonomous_trader_authorized=True,
    )
    assert signal.action == TradeAction.BUY
    assert signal.snapshot["independence"]["news"] == "not_used"
    assert signal.snapshot["critic_block_entry"] is False
    assert signal.snapshot["event_risk"] == 0.0


def test_she_sells_and_holds_on_her_own_score():
    sell = evaluate_autonomous_trader_signal(genome=g0(), snapshots=snapshots(-0.8))
    assert sell.action == TradeAction.SELL
    no_signal_exit = {**g0(), "exit_on_signal": False}
    hold = evaluate_autonomous_trader_signal(
        genome=no_signal_exit, snapshots=snapshots(-0.8)
    )
    assert hold.action == TradeAction.HOLD
    flat = evaluate_autonomous_trader_signal(genome=g0(), snapshots=snapshots(0.1))
    assert flat.action == TradeAction.HOLD


def test_her_own_confirmation_filters_veto_entries():
    data = snapshots(0.8)
    data["240"] = snap(-0.8, 240)
    signal = evaluate_autonomous_trader_signal(genome=g0(), snapshots=data)
    assert signal.action == TradeAction.BUY
    legacy = {
        **g0(),
        "higher_timeframe_entry_filter":
            seed("conservative-day")["higher_timeframe_entry_filter"],
    }
    signal = evaluate_autonomous_trader_signal(genome=legacy, snapshots=data)
    assert signal.action == TradeAction.BUY
    assert signal.snapshot["higher_timeframe_entry_filter"]["enabled"] is False
    opted_in = deepcopy(legacy)
    opted_in["higher_timeframe_entry_filter"]["enabled"] = True
    signal = evaluate_autonomous_trader_signal(genome=opted_in, snapshots=data)
    assert signal.action == TradeAction.HOLD
    assert "higher_timeframe_filter" in signal.snapshot["entry_vetoes"]
    volume = {**g0(), "min_volume_ratio": 2.0}
    signal = evaluate_autonomous_trader_signal(genome=volume, snapshots=snapshots(0.8))
    assert signal.snapshot["entry_vetoes"] == ["volume_filter"]


def test_missing_market_data_fails_closed():
    data = snapshots(0.8)
    del data["15"]
    signal = evaluate_autonomous_trader_signal(genome=g0(), snapshots=data)
    assert signal.action == TradeAction.HOLD
    assert signal.snapshot["failed_gate"] == "missing_weighted_timeframe"
    empty = {tf: {"close_price": 100.0} for tf in ("5", "15", "60")}
    assert (
        evaluate_autonomous_trader_signal(genome=g0(), snapshots=empty).action
        == TradeAction.HOLD
    )


def test_other_agents_cannot_run_her_strategy_type():
    signal = evaluate_agent_signal(
        genome=g0(),
        symbol="BTC/USD",
        intelligence_run=ai_free_run(0.8),
    )
    assert signal.action == TradeAction.HOLD
    assert signal.snapshot["autonomous_trader_authorized"] is False


def test_seed_agents_still_need_their_components():
    # A seed lineage keeps the required-component gate: without Macro and
    # News outputs balanced-day does not buy on the same market.
    signal = evaluate_agent_signal(
        genome=seed("balanced-day"),
        symbol="BTC/USD",
        intelligence_run=ai_free_run(0.8),
        runtime_score_normalization="paper-nonzero-contributors-v3",
    )
    assert signal.action == TradeAction.HOLD


def test_strategy_is_replayable_and_loads_its_filter_timeframes():
    definition = get_strategy_definition(g0())
    assert definition.research_only is False  # FAITHFUL walk-forward
    assert set(required_timeframes_for_genome(g0())) >= {5, 15, 60}
    # Four-hour confirmation can still be explicitly opted into and tested.
    legacy = {
        **g0(),
        "higher_timeframe_entry_filter":
            seed("conservative-day")["higher_timeframe_entry_filter"],
    }
    assert 240 not in required_timeframes_for_genome(legacy)
    opted_in = {
        **legacy,
        "higher_timeframe_entry_filter": {
            **legacy["higher_timeframe_entry_filter"], "enabled": True,
        },
    }
    assert 240 in required_timeframes_for_genome(opted_in)


# ---------------------------------------------------------------- risk guard


def test_agent1_has_no_separate_confidence_veto():
    own = {**g0(), "entry_threshold": 0.1, "min_confidence": 0.9}
    approved = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.2"),
        context=risk_context(own),
        fee_bps=Decimal("10"),
    )
    assert approved.approved is True
    legacy = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.2"),
        context=risk_context(seed("conservative-day"), autonomous_trader=False),
        fee_bps=Decimal("10"),
    )
    assert legacy.reason == "confidence_below_threshold"


def test_missing_ai_confidence_critic_and_news_do_not_block_her():
    context = risk_context(
        g0(),
        critic_block_entry=True,
        critic_risk_level="high",
        event_risk=Decimal("0.95"),
    )
    approval = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.8"),
        context=context,
        fee_bps=Decimal("10"),
    )
    assert approval.approved is True
    # The same context still blocks a normal seed agent.
    normal = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.8"),
        context=risk_context(
            seed("conservative-day"),
            autonomous_trader=False,
            critic_block_entry=True,
        ),
        fee_bps=Decimal("10"),
    )
    assert normal.reason == "critic_entry_block"


@pytest.mark.parametrize(
    "overrides,reason",
    [
        ({"agent_status": "paused"}, "agent_not_active"),
        ({"net_equity_usd": Decimal("0")}, "no_net_equity"),
        ({"cash_balance_usd": Decimal("0")}, "risk_policy_below_min_notional"),
        (
            {
                "entry_market_reference_max_age_seconds": Decimal("10"),
                "market_reference_age_seconds": None,
            },
            "market_data_freshness_unknown",
        ),
        (
            {
                "entry_market_reference_max_age_seconds": Decimal("10"),
                "market_reference_age_seconds": Decimal("30"),
            },
            "market_data_stale",
        ),
        ({"execution_halted": True}, "execution_halted"),
        (
            {"colony_starting_net_equity_usd": Decimal("1000"),
             "colony_current_net_equity_usd": Decimal("850"),
             "colony_max_daily_loss_pct": Decimal("0.10")},
            "colony_daily_loss_guard",
        ),
    ],
)
def test_real_risk_data_is_still_required(overrides, reason):
    base = {"risk_policy_version": "risk-guard-recovery-v1"}
    approval = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.8"),
        context=risk_context(g0(), **{**base, **overrides}),
        fee_bps=Decimal("10"),
    )
    assert approval.approved is False
    assert approval.reason == reason


def test_drawdown_pause_blocks_entries_but_not_exits():
    context = risk_context(
        g0(),
        net_equity_usd=Decimal("899"),
        peak_net_equity_usd=Decimal("1000"),
        position_quantity=Decimal("1"),
    )
    buy = evaluate_risk(action=TradeAction.BUY, confidence=Decimal("0.9"), context=context)
    assert buy.reason == "autonomous_policy_drawdown_pause"
    sell = evaluate_risk(action=TradeAction.SELL, confidence=Decimal("0.9"), context=context)
    assert sell.approved is True


def test_sizing_keeps_planned_stop_loss_cost_within_budget():
    genome = {
        **g0(),
        "risk_per_trade_pct": 0.002,
        "stop_loss_pct": 0.02,
        "entry_cash_pct": 0.15,
        "max_position_pct": 0.15,
    }
    equity = Decimal("10000")
    sizing = autonomous_position_sizing(
        genome=genome,
        net_equity_usd=equity,
        cash_balance_usd=equity,
        existing_position_notional_usd=Decimal("0"),
        fee_bps=Decimal("10"),
        slippage_bps=Decimal("5"),  # below the 10 bps conservative floor
    )
    assert sizing.bottleneck == "RISK_BUDGET"
    fraction = planned_loss_fraction(
        stop_loss_pct=Decimal("0.02"), fee_bps=Decimal("10"), slippage_bps=Decimal("5")
    )
    assert fraction == Decimal("0.024")
    budget = equity * Decimal("0.002")
    assert sizing.base_notional_usd * fraction <= budget + Decimal("1e-18")

    # Simulate the exact round trip at the stop with the configured costs.
    notional = sizing.base_notional_usd
    price, fee, slip, stop = Decimal(100), Decimal("0.001"), Decimal("0.001"), Decimal("0.02")
    quantity = notional / (price * (1 + slip))
    paid = notional * (1 + fee)
    received = quantity * price * (1 - stop) * (1 - slip) * (1 - fee)
    assert paid - received <= budget

    # The minimum of the limits binds: position and cash caps at 15 %.
    big = autonomous_position_sizing(
        genome={**genome, "risk_per_trade_pct": 0.01, "stop_loss_pct": 0.005},
        net_equity_usd=equity,
        cash_balance_usd=Decimal("5000"),
        existing_position_notional_usd=Decimal("1000"),
        fee_bps=Decimal("10"),
        slippage_bps=Decimal("5"),
    )
    assert big.base_notional_usd == min(
        Decimal("1500") - Decimal("1000"),
        Decimal("5000") / Decimal("1.001") * Decimal("0.15"),
    )
    assert big.bottleneck == "POSITION_CAPACITY"


def test_risk_adaptation_is_more_cautious_after_losses_and_capped_on_gains():
    genome = {**g0(), "risk_per_trade_pct": 0.008}
    losses = [{"outcome": "loss", "net_trade_pnl_usd": "-5", "net_return_pct": "-1"}] * 3
    multiplier, audit = risk_adaptation(genome=genome, outcomes=losses, drawdown_pct=Decimal("0"))
    assert multiplier == Decimal("0.5") and "loss_streak" in audit["reasons"]
    wins = [
        {"outcome": "win" if i % 3 else "loss",
         "net_trade_pnl_usd": "10" if i % 3 else "-5",
         "net_return_pct": "1" if i % 3 else "-0.5"}
        for i in range(1, 31)
    ]
    multiplier, audit = risk_adaptation(genome=genome, outcomes=wins, drawdown_pct=Decimal("0"))
    assert multiplier == Decimal("1.5")
    sizing = autonomous_position_sizing(
        genome=genome,
        net_equity_usd=Decimal("1000"),
        cash_balance_usd=Decimal("1000"),
        existing_position_notional_usd=Decimal("0"),
        fee_bps=Decimal("10"),
        slippage_bps=Decimal("5"),
        risk_multiplier=multiplier,
    )
    # 0.8 % * 1.5 = 1.2 % is capped at the fixed 1 %.
    assert Decimal(sizing.audit["effective_risk_per_trade_pct"]) == Decimal("0.01")
    _, audit = risk_adaptation(genome=genome, outcomes=wins, drawdown_pct=Decimal("0.06"))
    assert "drawdown_above_half_policy_limit" in audit["reasons"]


def test_policy_is_fixed_and_paper_only():
    policy = AUTONOMOUS_TRADER_RISK_POLICY
    assert policy.max_risk_per_trade_pct == Decimal("0.01")
    assert policy.max_entry_cash_pct == Decimal("0.15")
    assert policy.max_position_pct == Decimal("0.15")
    assert (policy.min_stop_loss_pct, policy.max_stop_loss_pct) == (
        Decimal("0.005"), Decimal("0.04"))
    assert policy.max_drawdown_pct == Decimal("0.10")
    assert policy.live_trading_allowed is False
    with pytest.raises(Exception):
        policy.max_risk_per_trade_pct = Decimal("0.05")  # frozen


# ---------------------------------------------------------------- identity


def test_identity_needs_flag_uuid_and_agent_number_not_lineage():
    assert resolve_autonomous_trader_identity(agent=agent(), settings=settings())["matched"]
    assert not resolve_autonomous_trader_identity(
        agent=agent(), settings=settings(agent1_autonomous_trader_enabled=False)
    )["matched"]
    # Same lineage, another agent (e.g. her child): never matched.
    child = agent(id=uuid4(), agent_number=9, generation=1)
    assert resolve_autonomous_trader_identity(agent=child, settings=settings())[
        "reason"
    ] == "different_agent"
    assert resolve_autonomous_trader_identity(
        agent=agent(agent_number=2), settings=settings()
    )["reason"] == "agent_number_mismatch"
    assert resolve_autonomous_trader_identity(
        agent=agent(), settings=settings(execution_mode=ExecutionMode.LIVE)
    )["reason"] == "execution_mode_not_paper"


def test_config_requires_explicit_identity_and_parent_flags():
    with pytest.raises(ValueError):
        Settings(agent1_autonomous_trader_enabled=True, _env_file=None)
    with pytest.raises(ValueError):
        Settings(agent1_autonomous_learning_enabled=True, _env_file=None)
    with pytest.raises(ValueError):
        Settings(
            agent1_autonomous_trader_enabled=True,
            agent1_autonomous_trader_agent_id=str(AGENT_ID),
            agent1_autonomous_validation_enabled=True,
            _env_file=None,
        )
    defaults = Settings(_env_file=None)
    assert defaults.agent1_autonomous_trader_enabled is False
    assert defaults.agent1_autonomous_learning_enabled is False
    assert defaults.agent1_autonomous_validation_enabled is False


def test_global_champion_flow_cannot_target_her(monkeypatch):
    from app.services import paper_activation

    monkeypatch.setattr(
        "app.config.get_settings", lambda: settings()
    )
    assert paper_activation.autonomous_trader_protected(AGENT_ID) is True
    assert paper_activation.autonomous_trader_protected(uuid4()) is False
    monkeypatch.setattr(
        "app.config.get_settings",
        lambda: settings(agent1_autonomous_trader_enabled=False),
    )
    assert paper_activation.autonomous_trader_protected(AGENT_ID) is False


# ---------------------------------------------------------------- diagnosis


def test_losses_at_the_stop_produce_bounded_single_parameter_children():
    digest = {
        "outcomes": 12,
        "losses": 9,
        "exit_reasons": {"stop_loss_exit": 8, "take_profit_exit": 3},
        "consecutive_losses": 2,
    }
    hypotheses = diagnose(genome=g0(), digest=digest)
    assert hypotheses[0]["kind"] == "stop_loss_dominated_losses"
    children = build_children(parent=g0(), hypothesis=hypotheses[0])
    assert {child["parameter"] for child in children} == {
        "entry_threshold",
        "stop_loss_pct",
    }
    for child in children:
        assert validate_autonomous_genome(child["genome"]) == []
        assert len(child["diff"]) == 1


def test_too_little_evidence_produces_no_hypothesis():
    assert diagnose(genome=g0(), digest={"outcomes": 3, "losses": 3}) == []


def test_missed_opportunities_lower_the_entry_threshold():
    digest = {
        "outcomes": 0,
        "entries_last_7d": 0,
        "near_miss_holds": 30,
        "near_miss_positive_forward": 20,
        "near_miss_mean_forward_return_pct": "0.6",
    }
    hypotheses = diagnose(genome=g0(), digest=digest)
    assert hypotheses[0]["kind"] == "missed_opportunities"
    assert hypotheses[0]["moves"][0] == {
        "parameter": "entry_threshold",
        "direction": "decrease",
    }


# ---------------------------------------------------------------- colony


class _ColonyRepository:
    def __init__(self, agents):
        self.agents = agents
        self.decisions = []
        self.evaluations = []
        self.claimed = set()

    async def assert_spot_positions_venue_compatible(self, *, venue):
        self.spot_preflight_venue = venue

    async def ensure_seed_agents(self, **kwargs):
        return list(self.agents)

    async def get_active_agents(self):
        return list(self.agents)

    async def claim_cycle(self, **kwargs):
        key = (str(kwargs["agent_id"]), kwargs["decision_context_fingerprint"])
        if key in self.claimed:
            return None
        self.claimed.add(key)
        return {"allocated_ai_cost_usd": Decimal("0")}

    async def allocate_ai_cost(self, **kwargs):
        return None

    async def refresh_agent_equity(self, **kwargs):
        return None

    async def get_latest_market_reference(self, **kwargs):
        return {
            "last_price": Decimal("100"),
            "bid_price": Decimal("99.9"),
            "ask_price": Decimal("100.1"),
            "source": "kraken_ws_v2",
            "observed_at": datetime.now(timezone.utc),
            "market_observation_id": 1,
        }

    async def get_account(self, agent_id):
        return {"cash_balance_usd": Decimal("1000")}

    async def get_position(self, *, agent_id, symbol):
        return None

    async def get_last_trade_at(self, agent_id):
        return None

    async def save_decision(self, **kwargs):
        self.decisions.append(kwargs)
        return uuid4()

    async def save_risk_evaluation(self, **kwargs):
        self.evaluations.append(kwargs)

    async def complete_cycle(self, **kwargs):
        return None

    async def fail_cycle(self, **kwargs):
        raise AssertionError(kwargs["error"])


class _Intelligence:
    async def get_latest_completed_run(self):
        # Critic blocks every entry and the shared AI budget is paused.
        return {
            "id": uuid4(),
            "outputs": [
                {"role": "critic", "output": {"per_symbol": {
                    "BTC/USD": {"risk_level": "high", "block_entry": True}}}},
            ],
            "final_decisions": {
                "decision_engine": "python_agent_strategy_v2",
                "ai_budget_paused": True,
            },
            "total_ai_cost_usd": Decimal("0"),
        }

    async def get_latest_quant_snapshots(self, **kwargs):
        now = datetime.now(timezone.utc)
        return {
            "BTC/USD": {
                tf: {**snap(0.8, int(tf)), "calculated_at": now,
                     "source_candle_open_time": now}
                for tf in ("1", "5", "15", "60", "240", "1440")
            }
        }


class _AutonomousRepository:
    def __init__(self):
        self.bootstrapped = []

    async def ensure_bootstrap(self, *, agent_id, genome, source):
        assert str(agent_id) == str(AGENT_ID)
        self.bootstrapped.append(genome)
        from app.services.knowledge_bank import canonical_fingerprint

        return {
            "id": uuid4(),
            "generation": 0,
            "genome": genome,
            "genome_fingerprint": canonical_fingerprint(genome),
        }

    async def get_closed_outcomes(self, **kwargs):
        return []


def _colony_settings():
    return SimpleNamespace(
        execution_mode=ExecutionMode.PAPER,
        database_backend="supabase",
        database_url="",
        agent_birth_capital_usd=Decimal("1000"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
        market_data_provider="kraken",
        market_data_symbol_list=["BTC/USD"],
        quant_timeframe_list=[1, 5, 15, 60],
        analysis_timeframe_list=[1, 5, 15, 60, 240, 1440],
        quant_history_candles=120,
        quant_min_candles=40,
        paper_score_normalization_policy="paper-nonzero-contributors-v3",
        colony_max_daily_loss_pct=Decimal("0"),
        colony_max_total_exposure_pct=Decimal("0"),
        paper_fee_bps=Decimal("10"),
        paper_slippage_bps=Decimal("5"),
        critic_high_risk_size_multiplier=Decimal("0.50"),
        entry_market_reference_max_age_seconds=10,
        agent1_autonomous_trader_enabled=True,
        agent1_autonomous_trader_agent_id=str(AGENT_ID),
        agent1_autonomous_trader_agent_number=1,
    )


def _colony_agent(agent_id, number, lineage):
    return {
        "id": agent_id,
        "agent_number": number,
        "lineage": lineage,
        "generation": 0,
        "status": "active",
        "execution_mode": "paper",
        "net_equity_usd": Decimal("1000"),
        "peak_net_equity_usd": Decimal("1000"),
        "genome": seed(lineage),
        "execution_role": "evolution",
        "paper_activation_status": "",
        "strategy_version_id": None,
        "trading_style": "day",
    }


def test_colony_cycle_only_agent1_trades_on_her_own_signal(monkeypatch):
    her = _colony_agent(AGENT_ID, 1, "conservative-day")
    other = _colony_agent(uuid4(), 2, "momentum-day")
    other_genome = deepcopy(other["genome"])
    repository = _ColonyRepository([her, other])
    autonomous = _AutonomousRepository()
    executed = []

    async def no_exits(**kwargs):
        return 0

    async def lifecycle(**kwargs):
        return "active"

    async def execute(**kwargs):
        executed.append(kwargs)
        return True

    async def no_knowledge(settings):
        return None, "test"

    monkeypatch.setattr(colony_worker, "get_settings", _colony_settings)
    monkeypatch.setattr(colony_worker, "create_colony_repository", lambda s: repository)
    monkeypatch.setattr(colony_worker, "create_intelligence_repository", lambda s: _Intelligence())
    monkeypatch.setattr(colony_worker, "_process_protective_exits", no_exits)
    monkeypatch.setattr(colony_worker, "_process_lifecycle", lifecycle)
    monkeypatch.setattr(colony_worker, "_execute_approved", execute)
    monkeypatch.setattr(colony_worker, "_knowledge_evidence", no_knowledge)
    monkeypatch.setattr(
        colony_worker,
        "PostgresAutonomousTraderRepository",
        lambda database_url: autonomous,
    )
    # The colony only builds the repository on Postgres; force it here.
    monkeypatch.setattr(
        colony_worker,
        "_autonomous_trader_state",
        _wrap_state(autonomous),
    )

    asyncio.run(colony_worker.run_once())

    by_agent = {str(d["agent_id"]): d for d in repository.decisions}
    mine = by_agent[str(AGENT_ID)]
    assert mine["action"] == TradeAction.BUY
    snapshot = mine["strategy_snapshot"]
    assert snapshot["agent_genome"]["strategy_type"] == "autonomous_trader_v1"
    assert snapshot["autonomous_trader"]["identity"]["matched"] is True
    assert snapshot["autonomous_trader"]["generation"] == 0
    evaluations = {str(e["agent_id"]): e for e in repository.evaluations}
    approval = evaluations[str(AGENT_ID)]["approval"]
    assert approval.approved is True
    assert approval.audit_snapshot["autonomous_risk_policy"]["policy_version"] == (
        "agent1-autonomous-risk-policy-v1"
    )
    assert [str(item["agent"]["id"]) for item in executed] == [str(AGENT_ID)]

    # Agent #2 keeps her old decision chain: shared critic/budget block.
    theirs = evaluations[str(other["id"])]["approval"]
    assert theirs.approved is False
    assert "autonomous_trader" not in by_agent[str(other["id"])]["strategy_snapshot"]
    assert by_agent[str(other["id"])]["strategy_snapshot"]["agent_genome"] == other_genome
    assert other["genome"] == other_genome
    # Her seed genome row is never rewritten.
    assert her["genome"] == seed("conservative-day")


def test_agent1_decides_without_shared_intelligence(monkeypatch):
    her = _colony_agent(AGENT_ID, 1, "conservative-day")
    other = _colony_agent(uuid4(), 2, "momentum-day")
    repository = _ColonyRepository([her, other])
    autonomous = _AutonomousRepository()
    executed = []

    fixed_snapshot_time = datetime.now(timezone.utc)
    # Agent #1 must still trade BTC if a different symbol lacks Quant.
    partial_settings = _colony_settings()
    partial_settings.market_data_symbol_list = ["BTC/USD", "ETH/USD"]

    class MissingSharedIntelligence(_Intelligence):
        async def get_latest_completed_run(self):
            return None

        async def get_latest_quant_snapshots(self, **kwargs):
            return {
                "BTC/USD": {
                    tf: {
                        **snap(0.8, int(tf)),
                        "calculated_at": fixed_snapshot_time,
                        "source_candle_open_time": fixed_snapshot_time,
                    }
                    for tf in ("1", "5", "15", "60", "240", "1440")
                }
            }

    async def no_exits(**kwargs):
        return 0

    async def lifecycle(**kwargs):
        return "active"

    async def execute(**kwargs):
        executed.append(kwargs)
        return True

    async def no_knowledge(settings):
        return None, "test"

    monkeypatch.setattr(colony_worker, "get_settings", lambda: partial_settings)
    monkeypatch.setattr(colony_worker, "create_colony_repository", lambda s: repository)
    monkeypatch.setattr(
        colony_worker, "create_intelligence_repository",
        lambda s: MissingSharedIntelligence(),
    )
    monkeypatch.setattr(colony_worker, "_process_protective_exits", no_exits)
    monkeypatch.setattr(colony_worker, "_process_lifecycle", lifecycle)
    monkeypatch.setattr(colony_worker, "_execute_approved", execute)
    monkeypatch.setattr(colony_worker, "_knowledge_evidence", no_knowledge)
    monkeypatch.setattr(
        colony_worker, "_autonomous_trader_state", _wrap_state(autonomous),
    )

    asyncio.run(colony_worker.run_once())
    assert [str(row["agent_id"]) for row in repository.decisions] == [
        str(AGENT_ID), str(AGENT_ID),
    ]
    assert [(row["symbol"], row["action"]) for row in repository.decisions] == [
        ("BTC/USD", TradeAction.BUY),
        ("ETH/USD", TradeAction.HOLD),
    ]
    assert all(row["intelligence_run_id"] is None for row in repository.decisions)
    assert len(executed) == 1
    assert repository.decisions[0]["strategy_snapshot"][
        "runtime_decision_context"
    ]["source_intelligence_run_id"] is None
    asyncio.run(colony_worker.run_once())
    assert len(repository.decisions) == 2


def _wrap_state(autonomous):
    original = colony_worker._autonomous_trader_state

    async def state(*, agent, settings, repository):
        return await original(agent=agent, settings=settings, repository=autonomous)

    return state


def test_colony_holds_her_when_genome_store_is_unavailable():
    state = asyncio.run(
        colony_worker._autonomous_trader_state(
            agent=_colony_agent(AGENT_ID, 1, "conservative-day"),
            settings=_colony_settings(),
            repository=None,
        )
    )
    assert state["status"] == "unavailable"
    other = asyncio.run(
        colony_worker._autonomous_trader_state(
            agent=_colony_agent(uuid4(), 2, "momentum-day"),
            settings=_colony_settings(),
            repository=None,
        )
    )
    assert other is None


# ---------------------------------------------------------------- validation


def test_autonomous_validation_protocol_retains_execution_base():
    from app.services.autonomous_trader_validation import build_validation_plan
    from app.services.knowledge_bank import canonical_fingerprint

    parent_genome = g0()
    parent_fp = canonical_fingerprint(parent_genome)
    child = mutate_genome(
        parent_genome, parameter="entry_threshold", direction="decrease"
    )
    assert child is not None
    plan = build_validation_plan(
        run={
            "id": uuid4(),
            "agent_id": AGENT_ID,
            "hypothesis_fingerprint": "f" * 64,
            "hypothesis": {"kind": "missed_opportunities"},
        },
        parent={
            "id": (parent_id := uuid4()),
            "generation": 0,
            "genome": parent_genome,
            "genome_fingerprint": parent_fp,
        },
        children=[{
            "id": uuid4(),
            "parent_version_id": parent_id,
            "genome": child,
            "genome_fingerprint": canonical_fingerprint(child),
            "diff": genome_diff(parent_genome, child),
        }],
        settings=Settings(_env_file=None),
    )
    assert plan["execution_protocol"]["base_interval_minutes"] == 1
    assert set(required_timeframes_for_genome(parent_genome)) == {5, 15, 60}


def test_validation_plan_compares_children_with_her_active_genome():
    from app.services.autonomous_trader_validation import build_validation_plan
    from app.services.knowledge_bank import canonical_fingerprint

    parent_genome = g0()
    parent = {
        "id": uuid4(),
        "generation": 0,
        "genome": parent_genome,
        "genome_fingerprint": canonical_fingerprint(parent_genome),
    }
    child_genome = mutate_genome(parent_genome, parameter="entry_threshold", direction="increase")
    child = {
        "id": uuid4(),
        "parent_version_id": parent["id"],
        "genome": child_genome,
        "genome_fingerprint": canonical_fingerprint(child_genome),
        "diff": genome_diff(parent_genome, child_genome),
    }
    run = {"id": uuid4(), "agent_id": AGENT_ID, "hypothesis_fingerprint": "f" * 64,
           "hypothesis": {"kind": "test"}}
    base = Settings(_env_file=None)
    plan = build_validation_plan(run=run, parent=parent, children=[child], settings=base)
    assert plan["lineage"] == "agent1-autonomous-trader"
    assert plan["backtest_mode"] == "faithful"
    assert plan["parent"]["genome"] == parent_genome
    assert [v["mutation"]["parameter"] for v in plan["variants"]] == ["entry_threshold"]
    assert plan["authority"]["paper_activation"] is False

    two_changes = {**child_genome, "stop_loss_pct": 0.02}
    bad = {**child, "genome": two_changes,
           "genome_fingerprint": canonical_fingerprint(two_changes),
           "diff": genome_diff(parent_genome, two_changes)}
    with pytest.raises(Exception):
        build_validation_plan(run=run, parent=parent, children=[bad], settings=base)



def test_preflight_retry_policy_only_allows_transient_errors():
    from app.services.autonomous_trader_validation import (
        _is_retryable_preflight_error,
    )

    assert _is_retryable_preflight_error(ConnectionError("network reset"))
    assert _is_retryable_preflight_error(TimeoutError("timed out"))
    assert not _is_retryable_preflight_error(
        ValueError("Base timeframe must exist in the supplied candle sets")
    )
    assert not _is_retryable_preflight_error(RuntimeError("bad evidence"))


def test_preflight_fault_is_marked_for_one_delayed_retry(monkeypatch):
    from app.services import autonomous_trader_validation as module

    failures = []

    class Repo:
        async def claim_next_validation(self, **kwargs):
            return {
                "id": uuid4(), "agent_id": AGENT_ID,
                "parent_version_id": "p", "candidate_version_ids": ["c"],
                "hypothesis_fingerprint": "h" * 64,
            }

        async def get_versions_by_id(self, **kwargs):
            raise TimeoutError("transient preflight outage")

        async def fail_validation(self, **kwargs):
            failures.append(kwargs["error"])

    config = SimpleNamespace(
        agent1_autonomous_validation_enabled=True,
        research_isolated_runner_enabled=True,
        database_url="postgresql://unused",
        agent1_autonomous_trader_agent_id=str(AGENT_ID),
        research_worker_lease_minutes=10,
    )
    processed = asyncio.run(
        module.process_autonomous_trader_validation_once(
            settings=config, worker_id="w", repository=Repo()
        )
    )
    assert processed == 1
    assert len(failures) == 1
    assert failures[0].startswith("[retryable-preflight] TimeoutError:")



def test_research_validation_never_activates(monkeypatch):
    from app.services import autonomous_trader_validation as module

    calls = []

    class Repo:
        async def claim_next_validation(self, **kwargs):
            return {"id": uuid4(), "agent_id": AGENT_ID, "parent_version_id": "p",
                    "candidate_version_ids": ["c"], "hypothesis_fingerprint": "h" * 64,
                    "hypothesis": {"kind": "k"}}

        async def get_versions_by_id(self, **kwargs):
            return {"p": {"genome_fingerprint": "x"}, "c": {}}

        async def complete_validation(self, **kwargs):
            calls.append(("complete", kwargs["validated_version_id"]))

        async def add_memory(self, **kwargs):
            calls.append(("memory", kwargs["memory_kind"]))
            return True

        async def fail_validation(self, **kwargs):
            calls.append(("fail", kwargs["error"]))

        async def activate(self, **kwargs):  # pragma: no cover - must not run
            raise AssertionError("validation must never activate")

    async def fake_validate(**kwargs):
        return {"classification": "SUCCESS", "decision": "d",
                "validated_version_id": "c", "evidence_policy_status": "EVIDENCE_SUPPORTED",
                "experiments": {}, "comparison_fingerprint": "f"}

    monkeypatch.setattr(module, "build_validation_plan", lambda **kwargs: {"p": 1})
    monkeypatch.setattr(module, "validate_children", fake_validate)
    config = SimpleNamespace(
        agent1_autonomous_validation_enabled=True,
        research_isolated_runner_enabled=True,
        database_url="postgresql://unused",
        agent1_autonomous_trader_agent_id=str(AGENT_ID),
        research_worker_lease_minutes=10,
    )
    processed = asyncio.run(
        module.process_autonomous_trader_validation_once(
            settings=config, worker_id="w", repository=Repo(),
            research_results_repository=object(), learning_repository=object(),
            evidence_repository=object(),
        )
    )
    assert processed == 1
    assert calls[0] == ("complete", "c")
    assert ("memory", "lesson") in calls
    off = SimpleNamespace(**{**vars(config), "agent1_autonomous_validation_enabled": False})
    assert asyncio.run(
        module.process_autonomous_trader_validation_once(settings=off, worker_id="w", repository=Repo())
    ) == 0


def test_learning_step_respects_budget_and_writes_only_her_rows():
    from app.services.autonomous_trader_learning import run_autonomous_trader_learning_once
    from app.services.knowledge_bank import canonical_fingerprint

    genome = g0()
    version_id = uuid4()
    writes = []

    class Repo:
        def __init__(self, last_created_at=None, open_runs=0):
            self.budget = {"open_runs": open_runs, "last_created_at": last_created_at}

        async def get_active_version(self, **kwargs):
            return {"id": version_id, "genome": genome,
                    "genome_fingerprint": canonical_fingerprint(genome)}

        async def get_closed_outcomes(self, **kwargs):
            # Newest first: the latest trade won, so no losing streak.
            return [
                {"id": uuid4(), "outcome": "win", "exit_reason": "take_profit_exit",
                 "net_trade_pnl_usd": "4", "net_return_pct": "3", "mfe_pct": "3.5"}
                for _ in range(3)
            ] + [
                {"id": uuid4(), "outcome": "loss", "exit_reason": "stop_loss_exit",
                 "net_trade_pnl_usd": "-2", "net_return_pct": "-1.5", "mfe_pct": "0.2"}
                for _ in range(9)
            ]

        async def get_hold_review(self, **kwargs):
            return {"entries": 3, "near_miss_holds": 0, "decision_ids": []}

        async def get_learning_references(self, **kwargs):
            return []

        async def validation_budget(self, **kwargs):
            return self.budget

        async def list_memory(self, **kwargs):
            return []

        async def add_memory(self, **kwargs):
            writes.append(kwargs["memory_kind"])
            assert kwargs["agent_id"] == AGENT_ID
            return True

        async def create_candidates_and_queue(self, **kwargs):
            assert kwargs["agent_id"] == AGENT_ID
            assert all(len(child["diff"]) == 1 for child in kwargs["children"])
            return {"id": uuid4()}

    config = SimpleNamespace(
        agent1_autonomous_trader_agent_id=str(AGENT_ID),
        market_data_provider="kraken",
        paper_fee_bps=Decimal("10"),
        paper_slippage_bps=Decimal("5"),
    )
    now = datetime.now(timezone.utc)
    result = asyncio.run(run_autonomous_trader_learning_once(
        settings=config, repository=Repo(), knowledge_reader=None, now=now))
    assert result["status"] == "queued"
    assert result["hypothesis"] == "stop_loss_dominated_losses"
    assert "outcome_digest" in writes and "hypothesis" in writes
    recent = asyncio.run(run_autonomous_trader_learning_once(
        settings=config, repository=Repo(last_created_at=now - timedelta(hours=2)),
        knowledge_reader=None, now=now))
    assert recent["status"] == "daily_budget_used"
    busy = asyncio.run(run_autonomous_trader_learning_once(
        settings=config, repository=Repo(open_runs=1), knowledge_reader=None, now=now))
    assert busy["status"] == "validation_open"


def test_her_genome_runs_in_faithful_replay_with_the_fixed_policy():
    from tests.test_backtest import _candles
    from app.services.backtest import run_multitimeframe_backtest

    end = datetime(2026, 1, 10, tzinfo=timezone.utc)
    genome = {
        **g0(),
        "entry_threshold": 0.2,
        "min_confidence": 0.2,
        "cooldown_minutes": 5,
    }
    genome.pop("higher_timeframe_entry_filter", None)
    result = run_multitimeframe_backtest(
        candle_sets={
            tf: _candles(260, interval_minutes=tf, end=end) for tf in (5, 15, 60)
        },
        genome=genome,
        symbol="BTC/USD",
        base_interval_minutes=5,
        initial_capital_usd=Decimal("1000"),
        fee_bps=Decimal("10"),
        slippage_bps=Decimal("5"),
        assumed_ai_cost_per_15m_usd=Decimal("0"),
    )
    assert result["signal_source"] == "historical_registered_autonomous_trader_v1"
    assert result["backtest_mode"] == "faithful"
    assert result["evaluated_steps"] > 0
    assert result["trade_count"] > 0
    for trade in result["trade_audit"]:
        # Her genome's 5 % entry cash share binds, far below the 15 % caps.
        notional = Decimal(trade["quantity"]) * Decimal(trade["entry_fill_price_usd"])
        cash_bound = max(Decimal("1000"), Decimal(result["ending_net_equity_usd"]))
        assert notional <= cash_bound * Decimal("0.05") + Decimal("0.5")
