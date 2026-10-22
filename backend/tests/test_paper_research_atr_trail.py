"""PAPER runs the ATR chandelier trail for rule-spec Champions; no add-ons.

Decision 2026-10-20, step three of three PAPER exits (with the no-add-on
decision): each colony cycle ratchets the position's stop to the highest
closed base-candle high since entry minus atr_multiple x ATR(14), the stop
only rises, and a stop hit after a raise exits as
research_atr_trailing_stop_exit. A rule-spec Champion with validated exits
never adds to an open position (replay enters only when flat).
"""

import asyncio
import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import psycopg
import pytest

from app.domain.models import TradeAction
from app.services.paper_activation import paper_runtime_compatibility
from app.services.paper_protective_execution import protective_exit_reason
from app.services.paper_research_exits import paper_atr_trail
from app.services.postgres_repositories import (
    PostgresColonyRepository,
    PostgresMarketDataRepository,
)
from app.services.risk import RiskContext, evaluate_risk
from app.workers.colony import (
    _execute_approved,
    _risk_context,
    _update_research_trailing_stops,
    _with_entry_risk_plan,
)
from tests.test_paper_research_max_hold import _trend_v3_genome

DATABASE_URL = os.getenv("TEST_DATABASE_URL")
NOW = datetime(2026, 10, 20, 12, tzinfo=UTC)

def _kraken_market_reference(symbol, price):
    """A Kraken REST-fallback reference with its venue execution context."""
    from app.services.execution_context import build_spot_execution_context

    return {
        "price_usd": str(price),
        "source": "kraken",
        "execution_context": build_spot_execution_context(
            venue="kraken",
            symbol=symbol,
            reference={"last_price": price, "source": "kraken"},
        ).to_snapshot(),
    }



def _policy_genome(policy: dict) -> dict:
    return {**_trend_v3_genome(), "research_exit_policy": policy}


def test_v3_trail_is_the_supported_shape():
    assert paper_atr_trail(_trend_v3_genome()) == {
        "version": "paper-research-atr-trail-v1",
        "atr_multiple": Decimal("3.0"),
        "atr_timeframe": 1440,
        "base_interval_minutes": 1440,
    }
    without = dict(_trend_v3_genome())
    del without["research_exit_policy"]
    assert paper_atr_trail(without) is None


@pytest.mark.parametrize(
    ("policy", "reason"),
    [
        (
            {
                "policy_version": "research-exit-policy-v2",
                "atr_trail": {
                    "atr_multiple": 3.0,
                    "atr_timeframe": 1440,
                    "activation_r": 1.0,
                },
            },
            "research_exit_policy_not_paper_supported:activation_r",
        ),
        (
            {
                "policy_version": "research-exit-policy-v2",
                "atr_trail": {"atr_multiple": 3.0, "atr_timeframe": 1440},
                "breakeven": {"trigger_r": 1.0, "offset_r": 0.0},
            },
            "research_exit_policy_not_paper_supported:breakeven",
        ),
        (
            {
                "policy_version": "profit-protection-trailing-v1",
                "activation_pct": 0.02,
                "trail_pct": 0.06,
            },
            "research_exit_policy_version_not_paper_supported",
        ),
    ],
)
def test_other_exit_policies_are_refused(policy, reason):
    genome = _policy_genome(policy)

    with pytest.raises(ValueError, match=reason):
        paper_atr_trail(genome)
    compatible, reasons = paper_runtime_compatibility(
        genome=genome, strategy_type="research_rule_spec_v1"
    )
    assert compatible is False
    assert reasons == [reason]


def test_trend_v3_is_now_paper_compatible():
    assert paper_runtime_compatibility(
        genome=_trend_v3_genome(), strategy_type="research_rule_spec_v1"
    ) == (True, [])


def test_trail_on_a_weighted_genome_is_refused():
    genome = {
        "strategy_type": "weighted_signal_v1",
        "research_exit_policy": _trend_v3_genome()["research_exit_policy"],
    }

    compatible, reasons = paper_runtime_compatibility(
        genome=genome, strategy_type="weighted_signal_v1"
    )
    assert compatible is False
    assert reasons == ["research_exit_policy_not_paper_supported"]


def test_a_raised_stop_exits_as_the_atr_trail():
    position = {
        "stop_loss_price_usd": "110",
        "take_profit_price_usd": None,
        "max_exit_at": (NOW + timedelta(days=80)).isoformat(),
    }

    assert protective_exit_reason(
        position={**position, "stop_source": "atr_trail"},
        trigger_price=Decimal("109.9"),
        now=NOW,
    ) == "research_atr_trailing_stop_exit"
    assert protective_exit_reason(
        position={**position, "stop_source": None},
        trigger_price=Decimal("109.9"),
        now=NOW,
    ) == "stop_loss_exit"
    assert protective_exit_reason(
        position={**position, "stop_source": "atr_trail"},
        trigger_price=Decimal("110.1"),
        now=NOW,
    ) is None


def _buy_with_position(genome: dict, quantity: str):
    context = RiskContext(
        agent_status="active",
        net_equity_usd=Decimal("1000"),
        peak_net_equity_usd=Decimal("1000"),
        cash_balance_usd=Decimal("900"),
        position_quantity=Decimal(quantity),
        market_price_usd=Decimal("100"),
        last_trade_at=None,
        genome={**genome, "cooldown_minutes": 0},
    )
    return evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("1"),
        context=context,
        fee_bps=Decimal("10"),
        now=NOW,
    )


def test_rule_spec_with_research_exits_never_adds_to_a_position():
    v3 = {
        key: value
        for key, value in _trend_v3_genome().items()
        if key != "research_entry_risk"
    }

    assert _buy_with_position(v3, "1").reason == (
        "research_rule_spec_position_open"
    )
    assert _buy_with_position(v3, "0").approved is True
    plain_rule_spec = {
        key: value
        for key, value in v3.items()
        if key not in {"research_exit_policy", "research_max_hold_minutes"}
    }
    # Without validated exits PAPER keeps its previous add-on behaviour.
    assert _buy_with_position(plain_rule_spec, "1").approved is True


# --- Ratchet against PostgreSQL ---------------------------------------------


@pytest.mark.skipif(
    not DATABASE_URL, reason="TEST_DATABASE_URL is not configured"
)
def test_colony_ratchets_the_stop_from_closed_daily_highs():
    asyncio.run(_exercise_ratchet())


async def _exercise_ratchet() -> None:
    colony = PostgresColonyRepository(database_url=DATABASE_URL)
    market = PostgresMarketDataRepository(database_url=DATABASE_URL)
    exchange = f"ci-trail-{uuid4().hex[:8]}"
    genome = {
        **_trend_v3_genome(),
        "lineage": f"ci-atr-trail-{uuid4().hex[:10]}",
    }
    agents = await colony.ensure_seed_agents(
        seed_genomes=[genome],
        birth_capital_usd=Decimal("1000"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )
    agent = next(row for row in agents if row["lineage"] == genome["lineage"])
    price = Decimal("100")
    snapshots = {"1440": {"atr_14": "2.5"}}
    context, _ = await _risk_context(
        repository=colony, agent=agent, symbol="BTC/USD", price=price
    )
    context = _with_entry_risk_plan(
        context=context,
        action=TradeAction.BUY,
        price=price,
        symbol_snapshots=snapshots,
    )
    approval = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("1"),
        context=context,
        fee_bps=Decimal("0"),
    )
    decision_id = await colony.save_decision(
        agent_id=agent["id"],
        symbol="BTC/USD",
        action=TradeAction.BUY,
        confidence=Decimal("1"),
        rationale="atr trail e2e",
        strategy_score=Decimal("1"),
        strategy_snapshot={},
        intelligence_run_id=None,
        market_snapshot={"price_usd": "100", "source": "pytest"},
    )
    await colony.save_risk_evaluation(
        decision_id=decision_id,
        agent_id=agent["id"],
        symbol="BTC/USD",
        approval=approval,
        snapshot={"test": "paper-research-atr-trail"},
    )
    assert await _execute_approved(
        repository=colony,
        agent=agent,
        symbol="BTC/USD",
        price=price,
        decision_id=decision_id,
        approval=approval,
        market_reference=_kraken_market_reference("BTC/USD", price),
    ) is True
    try:
        position = await colony.get_position(
            agent_id=agent["id"], symbol="BTC/USD"
        )
        opened_at = position["opened_at"]
        assert Decimal(str(position["stop_loss_price_usd"])) == Decimal("92.5")
        assert position["stop_source"] is None

        day = opened_at.replace(hour=0, minute=0, second=0, microsecond=0)

        def candle(offset_days: int, high: str) -> dict:
            return {
                "exchange": exchange,
                "symbol": "BTC/USD",
                "interval_minutes": 1440,
                "open_time": (day + timedelta(days=offset_days)).isoformat(),
                "open": "100",
                "high": high,
                "low": "99",
                "close": "100",
                "vwap": "100",
                "volume_base": "1",
                "trade_count": 1,
                "updated_at": None,
            }

        # Day 0 closes after the entry; day 3 is still forming at `now`.
        await market.upsert_candles(
            [
                candle(-2, "500"),
                candle(0, "104"),
                candle(1, "110"),
                candle(2, "108"),
                candle(3, "200"),
            ]
        )
        now = day + timedelta(days=3, hours=6)
        quant_context = {"BTC/USD": {"1440": {"atr_14": "2.5"}}}
        refreshed = await colony.get_agent(agent["id"])

        raised = await _update_research_trailing_stops(
            repository=colony,
            agents=[refreshed],
            quant_context=quant_context,
            exchange=exchange,
            now=now,
        )
        position = await colony.get_position(
            agent_id=agent["id"], symbol="BTC/USD"
        )
        assert raised == 1
        # Highest closed high since entry 110, minus 3 x 2.5.
        assert Decimal(str(position["research_high_water_usd"])) == Decimal(
            "110"
        )
        assert Decimal(str(position["stop_loss_price_usd"])) == Decimal("102.5")
        assert position["stop_source"] == "atr_trail"

        # A wider ATR would lower the stop: it stays.
        assert await _update_research_trailing_stops(
            repository=colony,
            agents=[refreshed],
            quant_context={"BTC/USD": {"1440": {"atr_14": "5"}}},
            exchange=exchange,
            now=now,
        ) == 0
        # Missing ATR holds the stop.
        assert await _update_research_trailing_stops(
            repository=colony,
            agents=[refreshed],
            quant_context={},
            exchange=exchange,
            now=now,
        ) == 0
        position = await colony.get_position(
            agent_id=agent["id"], symbol="BTC/USD"
        )
        assert Decimal(str(position["stop_loss_price_usd"])) == Decimal("102.5")

        realtime = [
            row
            for row in await colony.get_realtime_open_positions(
                symbol="BTC/USD"
            )
            if str(row["agent_id"]) == str(agent["id"])
        ]
        assert realtime[0]["stop_source"] == "atr_trail"
        assert protective_exit_reason(
            position=realtime[0],
            trigger_price=Decimal("102"),
            now=now,
        ) == "research_atr_trailing_stop_exit"
    finally:
        # Other repository tests assume no open positions in the database.
        async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
            await conn.execute(
                "delete from public.paper_positions where agent_id = %s",
                (agent["id"],),
            )
            await conn.execute(
                "delete from public.market_candles where exchange = %s",
                (exchange,),
            )
            await conn.execute(
                "update public.agents set status = 'paused' where id = %s",
                (agent["id"],),
            )
