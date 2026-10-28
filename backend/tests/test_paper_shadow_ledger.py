"""PAPER Shadow as a paper account (S4 step A, migration 120).

docs/architecture.md, "PAPER Shadow ledger". Each side of a Shadow run trades
its decisions through PAPER's Risk Guard and fill function with PAPER's fee
and slippage; the steps and events are append-only.
"""
import asyncio
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from app.services.paper_shadow_ledger import (
    LedgerParams,
    initial_state,
    net_equity,
    side_account_id,
    step_side,
)

NOW = datetime(2026, 10, 28, 12, 0, tzinfo=timezone.utc)
RUN_ID = uuid4()


def params(**overrides):
    values = dict(
        birth_capital_usd=Decimal("1000"),
        fee_bps=Decimal("20"),
        fee_source="OKX SPOT taker (test)",
        slippage_bps=Decimal("5"),
        max_holding_minutes=1080,
        risk_classes_enabled=False,
        partial_exit_enabled=False,
    )
    values.update(overrides)
    return LedgerParams(**values)


def genome(**overrides):
    values = {
        "lineage": "ci-shadow-ledger",
        "trading_style": "day",
        "entry_threshold": 0.40,
        "exit_threshold": 0.50,
        "min_confidence": 0.30,
        "risk_per_trade_pct": 0.01,
        "max_position_pct": 0.25,
        "entry_cash_pct": 0.10,
        "stop_loss_pct": 0.02,
        "take_profit_rr": 2.0,
        "max_drawdown_pct": 0.20,
        "cooldown_minutes": 0,
    }
    values.update(overrides)
    return values


def decision(action, price):
    return {
        "action": action,
        "confidence": "0.90000000",
        "score": "0.80000000",
        "snapshot": {},
        "reference_price_usd": str(price),
    }


def step(state, decisions, *, now=NOW, ledger=None, g=None, high_water=None):
    return step_side(
        state=state,
        params=ledger or params(),
        genome=g or genome(),
        strategy_version_id="11111111-1111-1111-1111-111111111111",
        account_id=side_account_id(RUN_ID, "challenger"),
        now=now,
        decisions=decisions,
        snapshots={symbol: {} for symbol in decisions},
        candle_high_water=high_water,
    )


def fills(events):
    return [event for event in events if event["event_kind"] == "fill"]


def test_buy_is_sized_by_risk_guard_and_charged_paper_fee_and_slippage():
    state, events = step(None, {"BTC/USD": decision("BUY", 100)})
    (fill,) = fills(events)
    assert fill["action"] == "BUY"
    # min(25 % of equity, 1 % risk / 2 % stop, 10 % of cash) = 10 % of cash.
    assert fill["gross_notional_usd"] == pytest.approx(
        Decimal("1000") / Decimal("1.002") * Decimal("0.10"), rel=Decimal("1e-9")
    )
    assert fill["fill_price_usd"] == Decimal("100.05")
    assert fill["exchange_fee_usd"] == fill["gross_notional_usd"] * Decimal("0.002")
    assert fill["fee_source"] == "OKX SPOT taker (test)"
    position = state["positions"]["BTC/USD"]
    assert Decimal(position["stop_loss_price_usd"]) == Decimal("98.00")
    assert Decimal(position["take_profit_price_usd"]) == Decimal("104.00")
    net, value = net_equity(state)
    # Marked at the decision price: the fee and slippage are already lost.
    assert net < Decimal("1000")
    assert Decimal(state["cumulative_exchange_fee_usd"]) == fill["exchange_fee_usd"]


def test_stop_loss_closes_the_position_before_the_next_decision():
    state, _ = step(None, {"BTC/USD": decision("BUY", 100)})
    state, events = step(
        state,
        {"BTC/USD": decision("BUY", 97)},
        now=NOW + timedelta(hours=1),
    )
    (fill,) = fills(events)
    assert fill["action"] == "CLOSE"
    assert fill["reason"] == "stop_loss_exit"
    assert fill["realized_pnl_usd"] < 0
    assert state["positions"] == {}
    assert state["closed_trades"] == 1


def test_take_profit_and_maximum_holding_time_exit_like_paper():
    state, _ = step(None, {"BTC/USD": decision("BUY", 100)})
    _, events = step(state, {"BTC/USD": decision("HOLD", 105)}, now=NOW + timedelta(hours=1))
    assert fills(events)[0]["reason"] == "take_profit_exit"
    _, events = step(state, {"BTC/USD": decision("HOLD", 101)}, now=NOW + timedelta(minutes=1080))
    assert fills(events)[0]["reason"] == "maximum_holding_time_exit"


def test_strategy_sell_closes_and_hold_does_nothing():
    state, _ = step(None, {"BTC/USD": decision("BUY", 100)})
    same, events = step(state, {"BTC/USD": decision("HOLD", 101)}, now=NOW + timedelta(hours=1))
    assert events == [] and same["positions"]
    _, events = step(state, {"BTC/USD": decision("SELL", 101)}, now=NOW + timedelta(hours=1))
    (fill,) = fills(events)
    assert fill["action"] == "CLOSE" and fill["reason"] == "strategy_signal"


def test_risk_class_low_sizes_the_entry_and_records_the_class():
    ledger = params(risk_classes_enabled=True)
    state, events = step(None, {"BTC/USD": decision("BUY", 100)}, ledger=ledger,
                         g=genome(entry_cash_pct=1.0, max_position_pct=0.75, risk_per_trade_pct=0.05))
    kinds = [event["event_kind"] for event in events]
    assert kinds[0] == "risk_class" and events[0]["details"]["risk_class"] == "LOW"
    (fill,) = fills(events)
    # LOW: 0.5 % risk / 2 % stop = 25 % of equity, also LOW's largest position.
    assert fill["gross_notional_usd"] <= Decimal("250")
    assert fill["gross_notional_usd"] > Decimal("240")
    assert state["risk_class"]["risk_class"] == "LOW"


def test_class_drawdown_breach_fails_the_side_and_closes_its_positions():
    ledger = params(risk_classes_enabled=True)
    state, _ = step(None, {"BTC/USD": decision("BUY", 100)}, ledger=ledger,
                    g=genome(stop_loss_pct=0.9, take_profit_rr=10.0))
    # Equity at a 15 % class drawdown: a fall the position alone cannot
    # cause, so simulate the account having lost cash earlier.
    state = {**state, "cash_balance_usd": str(Decimal(state["cash_balance_usd"]) - Decimal("200"))}
    state, events = step(state, {"BTC/USD": decision("BUY", 99)}, now=NOW + timedelta(hours=1),
                         ledger=ledger, g=genome(stop_loss_pct=0.9, take_profit_rr=10.0))
    assert [event["event_kind"] for event in events][-1] == "failed"
    assert fills(events)[0]["reason"] == "risk_class_failed_exit"
    assert state["failed"] is True and state["positions"] == {}
    state, events = step(state, {"BTC/USD": decision("BUY", 99)}, now=NOW + timedelta(hours=2),
                         ledger=ledger)
    assert fills(events) == []


def test_atr_trail_ratchets_the_stop_from_the_candle_high_water():
    rule_genome = {
        "strategy_type": "research_rule_spec_v1",
        "lineage": "ci-trail",
        "rule_spec": {"timeframes": [240]},
        "research_exit_policy": {
            "policy_version": "research-exit-policy-v2",
            "atr_trail": {"atr_multiple": 2, "atr_timeframe": 240},
        },
    }
    state = initial_state(params())
    state["positions"] = {
        "BTC/USD": {
            "quantity": "1", "average_entry_price_usd": "100",
            "stop_loss_price_usd": "95", "take_profit_price_usd": None,
            "opened_at": NOW.isoformat(),
            "max_exit_at": (NOW + timedelta(days=7)).isoformat(),
            "stop_source": None, "high_water_usd": None,
            "partial_exit_price_usd": None, "partial_exit_taken": False,
        }
    }
    state["cash_balance_usd"] = "900"
    new_state, events = step_side(
        state=state, params=params(), genome=rule_genome,
        strategy_version_id="11111111-1111-1111-1111-111111111111",
        account_id=side_account_id(RUN_ID, "challenger"),
        now=NOW + timedelta(hours=8),
        decisions={"BTC/USD": decision("HOLD", 108)},
        snapshots={"BTC/USD": {"240": {"atr_14": "2"}}},
        candle_high_water={"BTC/USD": Decimal("110")},
    )
    position = new_state["positions"]["BTC/USD"]
    assert Decimal(position["stop_loss_price_usd"]) == Decimal("106")
    assert position["stop_source"] == "atr_trail"
    assert events[0]["event_kind"] == "stop_update"


def test_steps_are_deterministic_and_never_mutate_the_previous_state():
    state, _ = step(None, {"BTC/USD": decision("BUY", 100)})
    snapshot = repr(state)
    again_a = step(state, {"BTC/USD": decision("HOLD", 97)}, now=NOW + timedelta(hours=1))
    again_b = step(state, {"BTC/USD": decision("HOLD", 97)}, now=NOW + timedelta(hours=1))
    assert repr(state) == snapshot
    assert again_a == again_b


DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_postgres_ledger_steps_are_unique_and_append_only():
    import psycopg

    from app.services.challenger_repository import PostgresChallengerRepository
    from app.services.paper_shadow import PostgresPaperShadowRepository

    async def scenario():
        suffix = uuid4().hex[:10]
        registry = PostgresChallengerRepository(database_url=DATABASE_URL)
        repository = PostgresPaperShadowRepository(database_url=DATABASE_URL)
        provenance = {"test": True}
        champion = await registry.create_strategy_version(
            lineage=f"ci-ledger-champion-{suffix}", version="v1",
            strategy_type="weighted_signal_v1", config_snapshot=genome(), provenance=provenance,
        )
        version = await registry.create_strategy_version(
            lineage=f"ci-ledger-challenger-{suffix}", version="v1",
            strategy_type="weighted_signal_v1", config_snapshot=genome(), provenance=provenance,
        )
        challenger = await registry.create_challenger(
            strategy_version_id=version["id"], parent_champion_version_id=champion["id"],
            source_kind="manual", provenance=provenance,
        )
        run = await registry.create_paper_shadow_run(
            challenger_id=challenger["id"], champion_strategy_version_id=champion["id"],
            challenger_strategy_version_id=version["id"],
            provenance={"execution_authority": False},
        )
        state, events = step(None, {"BTC/USD": decision("BUY", 100)})
        intelligence_run_id = uuid4()
        kwargs = dict(
            paper_shadow_run_id=run["id"], side="challenger",
            strategy_version_id=version["id"], intelligence_run_id=intelligence_run_id,
            stepped_at=NOW, state=state, events=events,
        )
        first = await repository.record_ledger_step(**kwargs)
        second = await repository.record_ledger_step(**kwargs)
        latest = await repository.latest_ledger_step(paper_shadow_run_id=run["id"], side="challenger")
        refused = []
        async with await psycopg.AsyncConnection.connect(DATABASE_URL, autocommit=True) as conn:
            for sql in (
                "update public.paper_shadow_ledger_steps set failed = true where id = %s",
                "delete from public.paper_shadow_ledger_steps where id = %s",
                "update public.paper_shadow_ledger_events set reason = 'x' where step_id = %s",
            ):
                try:
                    await conn.execute(sql, (latest["id"],))
                except psycopg.Error as exc:
                    refused.append("append-only" in str(exc))
        async with await psycopg.AsyncConnection.connect(DATABASE_URL, autocommit=True) as conn:
            cur = await conn.execute(
                "select event_kind, action, fee_bps from public.paper_shadow_ledger_events"
                " where step_id = %s order by id", (latest["id"],),
            )
            rows = await cur.fetchall()
        return first, second, latest, refused, rows

    first, second, latest, refused, rows = asyncio.run(scenario())
    assert first is True and second is False
    assert latest["open_positions"] == 1 and latest["execution_authority"] is False
    assert Decimal(str(latest["net_equity_usd"])) < Decimal("1000")
    assert refused == [True, True, True]
    assert rows == [("fill", "BUY", Decimal("20.0000"))]


class FakeLedgerRepository:
    def __init__(self):
        self.steps = []

    async def latest_ledger_step(self, *, paper_shadow_run_id, side):
        rows = [row for row in self.steps if row["side"] == side]
        return rows[-1] if rows else None

    async def ledger_candle_high_water(self, **_):
        return None

    async def record_ledger_step(self, **kwargs):
        self.steps.append({**kwargs, "intelligence_run_id": kwargs["intelligence_run_id"]})
        return True


def test_worker_steps_each_side_once_per_intelligence_run():
    from types import SimpleNamespace

    from app.workers.paper_shadow import step_shadow_ledger

    settings = SimpleNamespace(
        market_data_provider="kraken", agent_birth_capital_usd=Decimal("1000"),
        paper_slippage_bps=Decimal("5"), day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320, paper_risk_classes_enabled=True,
        paper_research_partial_exit_enabled=False, fee_model="okx-fees-v1",
        okx_shadow_taker_fee_bps=Decimal("20"), okx_shadow_profile_version="test",
        paper_fee_bps=Decimal("40"),
    )
    run = {
        "id": RUN_ID, "champion_config": genome(), "challenger_config": genome(),
        "champion_strategy_version_id": uuid4(), "challenger_strategy_version_id": uuid4(),
    }
    inputs = {
        side: {"decisions": {"BTC/USD": decision("BUY", 100)}, "snapshots": {"BTC/USD": {}}}
        for side in ("champion", "challenger")
    }
    intelligence_run = {"id": uuid4(), "completed_at": NOW, "exchange": "kraken"}
    repository = FakeLedgerRepository()

    async def scenario():
        first = await step_shadow_ledger(repository=repository, run=run,
                                         intelligence_run=intelligence_run, inputs=inputs,
                                         settings=settings)
        again = await step_shadow_ledger(repository=repository, run=run,
                                         intelligence_run=intelligence_run, inputs=inputs,
                                         settings=settings)
        return first, again

    first, again = asyncio.run(scenario())
    assert (first, again) == (2, 0)
    assert {row["side"] for row in repository.steps} == {"champion", "challenger"}
    challenger = next(row for row in repository.steps if row["side"] == "challenger")
    (fill,) = fills(challenger["events"])
    assert fill["fee_bps"] == Decimal("20") and "OKX" in fill["fee_source"]
    assert challenger["state"]["risk_class"]["risk_class"] == "LOW"
