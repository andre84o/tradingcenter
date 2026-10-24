"""Research-only maximum hold (``research_max_hold_minutes``)."""

import asyncio
from decimal import Decimal

import pytest

from app.config import Settings
from app.domain.models import BacktestMode
from app.services.backtest import run_multitimeframe_backtest
from app.services.research_validation import validate_strategy_candidate
from app.services.research_validation_checkpoint import (
    validation_checkpoint_fingerprint,
)
from app.services.strategy_registry import (
    RESEARCH_MAX_HOLD_MINUTES_MAX,
    research_max_hold_minutes_for_genome,
)
from tests.test_research_exit_and_entry_risk import _candles, _genome
from tests.prepared_backtests import REPLAY_GROUP, prepared_series

pytestmark = REPLAY_GROUP


def test_default_follows_trading_style_when_absent():
    assert research_max_hold_minutes_for_genome({}, default=4320) == 4320
    assert research_max_hold_minutes_for_genome(
        {"research_max_hold_minutes": 43200}, default=4320
    ) == 43200


@pytest.mark.parametrize(
    "value",
    [0, -1, "43200", 43200.0, True, RESEARCH_MAX_HOLD_MINUTES_MAX + 1],
)
def test_invalid_values_fail_closed(value):
    with pytest.raises(ValueError, match="research_max_hold_minutes"):
        research_max_hold_minutes_for_genome(
            {"research_max_hold_minutes": value}, default=4320
        )


def _run(genome: dict, mode=BacktestMode.RESEARCH, count: int = 1200) -> dict:
    candles = _candles(15, count)
    return run_multitimeframe_backtest(
        candle_sets={15: candles},
        genome=genome,
        symbol="BTC/USD",
        base_interval_minutes=15,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("10"),
        slippage_bps=Decimal("5"),
        mode=mode,
        evaluation_interval_minutes=15,
        history_candles=120,
        min_candles=40,
        prepared=prepared_series(candles, interval=15),
    )


def test_replay_uses_the_research_max_hold():
    # Always-true entry, wide stop, far target: only the hold limit exits.
    # risk 5 % / stop 50 % sizes 10 USD, above the 5 USD minimum notional.
    base = _genome(
        trading_style="swing",
        stop_loss_pct=0.5,
        take_profit_rr=10,
        risk_per_trade_pct=0.05,
        cooldown_minutes=0,
    )
    default = _run(base)
    longer = _run({**base, "research_max_hold_minutes": 6 * 24 * 60})

    assert default["max_hold_minutes"] == 4320
    assert longer["max_hold_minutes"] == 8640
    assert default["exit_reason_counts"].get("maximum_holding_time_exit", 0) > 0
    assert max(t["holding_minutes"] for t in default["trade_audit"]) <= 4320
    assert max(t["holding_minutes"] for t in longer["trade_audit"]) > 4320
    assert longer["trade_count"] < default["trade_count"]


def test_field_is_rejected_outside_research_mode():
    # A weighted genome: research_rule_spec_v1 is refused in FAITHFUL mode
    # before the hold field is read.
    genome = {
        "lineage": "weighted-max-hold-test",
        "trading_style": "day",
        "timeframe_weights": {"15": 1.0},
        "weights": {"quant": 1.0, "news": 0.0, "macro": 0.0, "chief": 0.0},
        "entry_threshold": 0.35,
        "exit_threshold": 0.30,
        "stop_loss_pct": 0.02,
        "take_profit_rr": 2.0,
        "research_max_hold_minutes": 43200,
    }
    # The refusal does not depend on the series length; a short series
    # keeps the test from replaying 1200 candles first.
    with pytest.raises(ValueError, match="research_max_hold_minutes"):
        _run(genome, mode=BacktestMode.FAITHFUL, count=200)


def test_checkpoint_identity_and_validation_cover_the_field():
    settings = Settings()

    def fingerprint(genome):
        return validation_checkpoint_fingerprint(
            candidate={
                "id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                "lineage": "research-exit-risk-test",
                "strategy_type": "research_rule_spec_v1",
                "genome": genome,
            },
            settings=settings,
        )

    assert fingerprint(_genome(research_max_hold_minutes=43200)) != (
        fingerprint(_genome())
    )

    class NoDataRepository:
        pass

    status, summary = asyncio.run(
        validate_strategy_candidate(
            candidate={
                "id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                "lineage": "research-exit-risk-test",
                "strategy_type": "research_rule_spec_v1",
                "genome": _genome(research_max_hold_minutes=0),
            },
            settings=settings,
            backtest_repository=NoDataRepository(),
        )
    )
    assert status == "rejected"
    assert summary["rejection_reason"] == "invalid_research_max_hold_minutes"
