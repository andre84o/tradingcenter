"""Research-only genome fields: trailing exit policy and ATR entry risk.

Both are read by candidate validation and the walk-forward runner only.
PAPER/LIVE keep the genome stop_loss_pct/take_profit_rr and Risk Guard.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.config import Settings
from app.domain.models import BacktestMode, TradeAction
from app.services.backtest import run_multitimeframe_backtest
from app.services.backtest_analysis import build_research_entry_risk_plan
from app.services.research_validation import validate_strategy_candidate
from app.services.research_validation_checkpoint import (
    validation_checkpoint_fingerprint,
)
from app.services.risk import RiskContext, evaluate_risk
from app.services.strategy_registry import (
    normalize_research_entry_risk,
    normalize_research_exit_policy,
    required_timeframes_for_genome,
    research_entry_risk_for_genome,
    research_exit_policy_for_genome,
)
from app.services.walk_forward_runner import (
    build_walk_forward_execution_protocol,
    execute_walk_forward,
)
from tests.prepared_backtests import REPLAY_GROUP, prepared_series

pytestmark = REPLAY_GROUP

START = datetime(2026, 1, 1, tzinfo=timezone.utc)
EXIT_POLICY = {
    "policy_version": "profit-protection-trailing-v1",
    "activation_pct": 0.01,
    "trail_pct": 0.01,
}
ENTRY_RISK = {
    "policy_version": "atr-entry-risk-v1",
    "atr_timeframe_minutes": 15,
    "atr_multiple": 2,
    "take_profit_rr": None,
}


def _genome(**overrides) -> dict:
    genome = {
        "lineage": "research-exit-risk-test",
        "strategy_type": "research_rule_spec_v1",
        "research_only": True,
        "trading_style": "day",
        "stop_loss_pct": 0.02,
        "take_profit_rr": 1.5,
        "risk_per_trade_pct": 0.01,
        "max_position_pct": 0.2,
        "max_drawdown_pct": 0.5,
        "cooldown_minutes": 0,
        "min_confidence": 0.1,
        "rule_spec": {
            "version": "research_rule_spec_v1",
            "direction": "long",
            "entry_logic": "all",
            "exit_logic": "any",
            "required_features": [],
            "entry_rules": [
                {
                    "timeframe_minutes": 15,
                    "feature": "candle_color",
                    "operator": "eq",
                    "value": "bullish",
                }
            ],
            "exit_rules": [],
        },
    }
    genome.update(overrides)
    return genome


def _candles(interval: int, count: int) -> list[dict]:
    """40 candles up, 40 down (range 10 on 100); ATR(14) is 2."""
    rows = []
    opened = START
    for index in range(count):
        step = index % 80
        price = Decimal(100) + Decimal(
            step if step < 40 else 80 - step
        ) * Decimal("0.25")
        rows.append(
            {
                "open_time": opened.isoformat(),
                "open": str(price),
                "high": str(price + 1),
                "low": str(price - 1),
                "close": str(price + Decimal("0.2")),
                "vwap": str(price),
                "volume_base": "100",
                "trade_count": 100,
            }
        )
        opened += timedelta(minutes=interval)
    return rows


# --- validation of the specs -----------------------------------------------


def test_exit_policy_is_normalized_to_strings():
    assert normalize_research_exit_policy(EXIT_POLICY) == {
        "policy_version": "profit-protection-trailing-v1",
        "activation_pct": "0.01",
        "trail_pct": "0.01",
    }
    assert research_exit_policy_for_genome(_genome()) is None


@pytest.mark.parametrize(
    "policy",
    [
        {**EXIT_POLICY, "policy_version": "other"},
        {**EXIT_POLICY, "trail_pct": 1},
        {**EXIT_POLICY, "activation_pct": 0},
        {**EXIT_POLICY, "trail_pct": "nan"},
        {**EXIT_POLICY, "extra": 1},
        {"policy_version": "profit-protection-trailing-v1"},
        "profit-protection-trailing-v1",
    ],
)
def test_invalid_exit_policy_fails_closed(policy):
    with pytest.raises(ValueError, match="research_exit_policy"):
        research_exit_policy_for_genome(
            _genome(research_exit_policy=policy)
        )


def test_entry_risk_is_normalized_and_allows_no_fixed_target():
    assert normalize_research_entry_risk(ENTRY_RISK) == {
        "policy_version": "atr-entry-risk-v1",
        "atr_timeframe_minutes": 15,
        "atr_multiple": "2",
        "take_profit_rr": None,
    }
    assert normalize_research_entry_risk(
        {**ENTRY_RISK, "take_profit_rr": 1.5}
    )["take_profit_rr"] == "1.5"
    absent = {k: v for k, v in ENTRY_RISK.items() if k != "take_profit_rr"}
    assert normalize_research_entry_risk(absent)["take_profit_rr"] is None
    assert research_entry_risk_for_genome(_genome()) is None


@pytest.mark.parametrize(
    "spec",
    [
        {**ENTRY_RISK, "policy_version": "other"},
        {**ENTRY_RISK, "atr_timeframe_minutes": 0},
        {**ENTRY_RISK, "atr_timeframe_minutes": "60"},
        {**ENTRY_RISK, "atr_timeframe_minutes": True},
        {**ENTRY_RISK, "atr_multiple": 0},
        {**ENTRY_RISK, "take_profit_rr": 0},
        {**ENTRY_RISK, "stop_loss_pct": 0.02},
        [],
    ],
)
def test_invalid_entry_risk_fails_closed(spec):
    with pytest.raises(ValueError, match="research_entry_risk"):
        research_entry_risk_for_genome(_genome(research_entry_risk=spec))


def test_atr_timeframe_is_loaded_for_the_replay():
    plain = _genome()
    with_risk = _genome(
        research_entry_risk={**ENTRY_RISK, "atr_timeframe_minutes": 60}
    )

    assert required_timeframes_for_genome(plain) == (15,)
    assert required_timeframes_for_genome(with_risk) == (15, 60)


def test_checkpoint_identity_includes_both_fields():
    settings = Settings()

    def fingerprint(genome):
        return validation_checkpoint_fingerprint(
            candidate={
                "id": "88888888-8888-8888-8888-888888888888",
                "lineage": "research-exit-risk-test",
                "strategy_type": "research_rule_spec_v1",
                "genome": genome,
            },
            settings=settings,
        )

    baseline = fingerprint(_genome())
    assert fingerprint(_genome(research_exit_policy=EXIT_POLICY)) != baseline
    assert fingerprint(_genome(research_entry_risk=ENTRY_RISK)) != baseline


@pytest.mark.parametrize(
    "field,value,reason",
    [
        (
            "research_exit_policy",
            {**EXIT_POLICY, "trail_pct": 2},
            "invalid_research_exit_policy",
        ),
        (
            "research_entry_risk",
            {**ENTRY_RISK, "atr_multiple": -1},
            "invalid_research_entry_risk",
        ),
    ],
)
def test_candidate_validation_rejects_invalid_fields(field, value, reason):
    class NoDataRepository:
        pass

    status, summary = asyncio.run(
        validate_strategy_candidate(
            candidate={
                "id": "99999999-9999-9999-9999-999999999999",
                "lineage": "research-exit-risk-test",
                "strategy_type": "research_rule_spec_v1",
                "genome": _genome(**{field: value}),
            },
            settings=Settings(),
            backtest_repository=NoDataRepository(),
        )
    )

    assert status == "rejected"
    assert summary["rejection_reason"] == reason


@pytest.mark.parametrize(
    "kwargs,match",
    [
        (
            {
                "research_exit_policy": {
                    **EXIT_POLICY,
                    "trail_pct": 0.02,
                }
            },
            "research_exit_policy",
        ),
        (
            {"research_entry_risk": {**ENTRY_RISK, "atr_multiple": 3}},
            "research_entry_risk",
        ),
    ],
)
def test_runner_fails_closed_when_argument_differs_from_genome(
    kwargs, match
):
    genome = _genome(
        research_exit_policy=EXIT_POLICY,
        research_entry_risk=ENTRY_RISK,
    )
    with pytest.raises(ValueError, match=match):
        asyncio.run(
            execute_walk_forward(
                settings=Settings(),
                symbol="BTC/USD",
                lineage="research-exit-risk-test",
                genome=genome,
                evaluation_start=START,
                evaluation_end=START + timedelta(days=3),
                train_days=1,
                test_days=1,
                purge_minutes=0,
                embargo_days=0,
                benchmark_interval_minutes=240,
                benchmark_sma_lookback=20,
                structure_cache_mode="off",
                execution_protocol=build_walk_forward_execution_protocol(
                    Settings(), genome=genome
                ),
                project_knowledge_on_completion=False,
                **kwargs,
            )
        )


# --- replay behaviour -------------------------------------------------------


def _run(genome: dict, **kwargs) -> dict:
    candles = _candles(15, 1200)
    return run_multitimeframe_backtest(
        candle_sets={15: candles},
        genome=genome,
        symbol="BTC/USD",
        base_interval_minutes=15,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("10"),
        slippage_bps=Decimal("5"),
        mode=BacktestMode.RESEARCH,
        evaluation_interval_minutes=15,
        history_candles=120,
        min_candles=40,
        prepared=prepared_series(candles, interval=15),
        **kwargs,
    )


def test_atr_stop_and_trailing_exit_replace_fixed_stop_and_target():
    genome = _genome(
        research_exit_policy=EXIT_POLICY,
        research_entry_risk=ENTRY_RISK,
    )
    result = _run(
        genome,
        entry_risk_plan=build_research_entry_risk_plan(
            genome["research_entry_risk"]
        ),
        research_exit_policy=genome["research_exit_policy"],
    )

    assert result["trade_count"] > 0
    assert result["entry_risk_plan_enabled"] is True
    reasons = set(result["exit_reason_counts"])
    assert "research_trailing_stop_exit" in reasons
    assert "take_profit_exit" not in reasons
    for trade in result["trade_audit"]:
        plan = trade["entry_risk_plan"]
        assert plan["reason"] == "approved_atr_entry_risk_plan"
        assert plan["take_profit_price_usd"] is None
        assert trade["take_profit_price_usd"] is None
        entry = Decimal(trade["entry_market_price_usd"])
        # Stop 2 x ATR(14) = 4 below the entry, not the genome's 2 %.
        assert Decimal(trade["stop_loss_price_usd"]) == entry - Decimal("4")


def test_fixed_target_from_entry_risk_still_applies_when_set():
    genome = _genome(
        research_entry_risk={**ENTRY_RISK, "take_profit_rr": 1},
    )
    result = _run(
        genome,
        entry_risk_plan=build_research_entry_risk_plan(
            genome["research_entry_risk"]
        ),
    )

    assert result["trade_count"] > 0
    assert "take_profit_exit" in result["exit_reason_counts"]
    trade = result["trade_audit"][0]
    entry = Decimal(trade["entry_market_price_usd"])
    assert Decimal(trade["take_profit_price_usd"]) == entry + Decimal("4")


def test_without_the_fields_the_replay_is_unchanged():
    genome = _genome()
    result = _run(genome)

    assert result["entry_risk_plan_enabled"] is False
    assert result["research_exit_policy"] is None
    trade = result["trade_audit"][0]
    entry = Decimal(trade["entry_market_price_usd"])
    assert Decimal(trade["stop_loss_price_usd"]) == entry * Decimal("0.98")


# --- Risk Guard reads no genome research field ------------------------------
# PAPER executes research_entry_risk by passing the colony's ATR plan on the
# context (tests/test_paper_research_entry_risk.py); the genome alone, as
# replay passes it, leaves Risk Guard unchanged.


def test_risk_guard_ignores_the_research_fields():
    def approval(genome):
        context = RiskContext(
            agent_status="active",
            net_equity_usd=Decimal("100"),
            peak_net_equity_usd=Decimal("100"),
            cash_balance_usd=Decimal("100"),
            position_quantity=Decimal("0"),
            market_price_usd=Decimal("100"),
            last_trade_at=None,
            genome=genome,
        )
        return evaluate_risk(
            action=TradeAction.BUY,
            confidence=Decimal("1"),
            context=context,
            fee_bps=Decimal("10"),
            now=START,
        )

    plain = approval(_genome())
    with_fields = approval(
        _genome(
            research_exit_policy=EXIT_POLICY,
            research_entry_risk=ENTRY_RISK,
        )
    )

    assert plain.approved and with_fields.approved
    assert with_fields.stop_loss_price_usd == plain.stop_loss_price_usd
    assert with_fields.take_profit_price_usd == plain.take_profit_price_usd
    assert plain.stop_loss_price_usd == Decimal("98")


def test_entry_risk_rejection_reason_is_preserved_in_checkpoint_strategy():
    import json

    genome = _genome(research_entry_risk=ENTRY_RISK)
    result = run_multitimeframe_backtest(
        candle_sets={15: _candles(15, 100)},
        genome=genome,
        symbol="BTC/USD",
        base_interval_minutes=15,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("10"),
        slippage_bps=Decimal("5"),
        mode=BacktestMode.RESEARCH,
        evaluation_interval_minutes=15,
        history_candles=100,
        min_candles=40,
        entry_risk_plan=lambda context: {
            "approved": False,
            "reason": "missing_atr_for_dynamic_stop",
        },
    )
    assert result["trade_count"] == 0
    assert result["entry_risk_plan_rejections"] > 10
    details = result["entry_risk_plan_rejections_detail"]
    assert len(details) == 10
    assert result["entry_risk_plan_rejections_omitted_count"] == (
        result["entry_risk_plan_rejections"] - len(details)
    )
    assert all(
        row["rejection_reason"] == "missing_atr_for_dynamic_stop"
        and row["timestamp"]
        and row["entry_price"]
        and Decimal(row["atr_value"]) > 0
        for row in details
    )
    # The unchanged checkpoint writer persists window_result as result.
    checkpoint = json.loads(json.dumps({"result": {"strategy": result}}))
    assert checkpoint["result"]["strategy"][
        "entry_risk_plan_rejections_detail"
    ] == details


def test_structure_rejection_detail_shows_matching_prior_high_and_atr_distance():
    from app.services.backtest import _entry_risk_rejection_detail

    last = START + timedelta(hours=20)
    history = [
        {
            "open_time": (START + timedelta(hours=i)).isoformat(),
            "high": "100" if i < 20 else "104",
        }
        for i in range(21)
    ]
    genome = _genome(research_entry_risk={
        "policy_version": "structure-20-atr-research-v1",
        "atr_timeframe_minutes": 60,
        "reference": "prior_high_20",
        "buffer_atr_multiple": "0.5",
        "min_distance_atr": "1",
        "max_distance_atr": "2.5",
        "take_profit_rr": None,
    })
    detail = _entry_risk_rejection_detail(
        now=last + timedelta(hours=1),
        price=Decimal("100.4"),
        genome=genome,
        snapshots={60: {
            "atr_14": "2",
            "source_candle_open_time": last.isoformat(),
        }},
        feature_history={60: history},
        rejected_plan={
            "approved": False,
            "reason": "structure_stop_outside_atr_bounds",
        },
    )
    assert detail["rejection_reason"] == "structure_stop_outside_atr_bounds"
    assert detail["atr_value"] == "2"
    assert detail["prior_high"] == "100"
    assert Decimal(detail["stop_distance_atr"]) == Decimal("0.7")
