"""Pure SPOT/FUTURES isolation and shared-capital rules (no database)."""

import asyncio
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.domain.models import PaperOrderRequest, TradeAction
from app.services.learning import reconstruct_closed_trade_episodes
from app.services.market_type_isolation import (
    CapitalBaseError,
    agent_equity_usd,
    available_cash_usd,
    futures_position_notional_usd,
    is_futures_row,
    spot_rows_only,
    spot_symbol_items,
    summarize_futures_positions,
)
from app.services.paper import PaperTradeError, execute_paper_order
from app.services.paper_protective_execution import (
    execute_paper_protective_exit,
)
from app.services.risk import RiskContext, evaluate_risk
from app.services.scale_in_research import reconstruct_position_episodes
from app.workers import colony as colony_worker

FUT = "BTC/USD:XPERP"


def _futures_position(**overrides):
    row = {
        "market_type": "FUTURES",
        "symbol": FUT,
        "position_side": "SHORT",
        "quantity": Decimal("0.01"),
        "average_entry_price_usd": Decimal("40000"),
        "last_mark_price": Decimal("39000"),
        "unrealized_pnl_usd": Decimal("10"),
        "initial_margin_usd": Decimal("200"),
    }
    row.update(overrides)
    return row


def test_row_classification_uses_market_type_or_futures_symbol():
    assert is_futures_row({"market_type": "FUTURES", "symbol": FUT})
    assert is_futures_row({"symbol": FUT})  # legacy row shape
    assert not is_futures_row({"market_type": "SPOT", "symbol": "BTC/USD"})
    assert not is_futures_row({"symbol": "BTC/USD"})
    rows = [{"symbol": "BTC/USD"}, {"symbol": FUT, "market_type": "FUTURES"}]
    assert spot_rows_only(rows) == [{"symbol": "BTC/USD"}]
    assert spot_symbol_items({"BTC/USD": 1, FUT: 2}) == {"BTC/USD": 1}


def test_futures_notional_uses_mark_then_entry_and_never_sign():
    assert futures_position_notional_usd(_futures_position()) == Decimal("390")
    assert futures_position_notional_usd(
        _futures_position(last_mark_price=None)
    ) == Decimal("400")


def test_futures_summary_reports_unmarked_positions_as_zero_pnl():
    summary = summarize_futures_positions([
        _futures_position(),
        _futures_position(symbol="ETH/USD:XPERP", unrealized_pnl_usd=None,
                          last_mark_price=None, quantity=Decimal("1"),
                          average_entry_price_usd=Decimal("2000")),
        {"symbol": "BTC/USD", "quantity": Decimal("5")},  # spot is ignored
    ])
    assert summary.positions == 2
    assert summary.unrealized_pnl_usd == Decimal("10")
    assert summary.unmarked_positions == 1
    assert summary.notional_usd == Decimal("2390")
    assert summary.initial_margin_usd == Decimal("400")


def test_equity_formula_adds_unrealized_never_notional_and_subtracts_deficit():
    gross, net = agent_equity_usd(
        cash_balance_usd=Decimal("1000"),
        spot_market_value_usd=Decimal("220"),
        futures_unrealized_pnl_usd=Decimal("-30"),
        cumulative_funding_fee_usd=Decimal("1"),
        cumulative_data_cost_usd=Decimal("2"),
        futures_deficit_usd=Decimal("5"),
    )
    assert gross == Decimal("1190")
    assert net == Decimal("1182")
    # Without futures it is the SPOT formula.
    gross, net = agent_equity_usd(
        cash_balance_usd=Decimal("10"),
        spot_market_value_usd=Decimal("0"),
        futures_unrealized_pnl_usd=Decimal("0"),
        cumulative_funding_fee_usd=Decimal("20"),
        cumulative_data_cost_usd=Decimal("0"),
        futures_deficit_usd=Decimal("0"),
    )
    assert (gross, net) == (Decimal("10"), Decimal("0"))


def test_available_cash_refuses_inconsistent_margin():
    assert available_cash_usd(
        cash_balance_usd=Decimal("100"), reserved_margin_usd=Decimal("40")
    ) == Decimal("60")
    assert available_cash_usd(
        cash_balance_usd=Decimal("100"), reserved_margin_usd=None
    ) == Decimal("100")
    with pytest.raises(CapitalBaseError):
        available_cash_usd(
            cash_balance_usd=Decimal("10"), reserved_margin_usd=Decimal("11")
        )


def _buy(notional, cash, reserved):
    return PaperOrderRequest(
        agent_id=uuid4(),
        symbol="BTC/USD",
        action=TradeAction.BUY,
        market_price_usd=Decimal("100"),
        notional_usd=Decimal(notional),
        cash_balance_usd=Decimal(cash),
        reserved_margin_usd=Decimal(reserved),
    )


def test_spot_paper_buy_uses_cash_minus_reserved_margin():
    fill = execute_paper_order(_buy("60", "100", "40"))
    assert fill.cash_balance_after_usd == Decimal("40")  # reserved untouched
    with pytest.raises(PaperTradeError, match="reserved as futures margin"):
        execute_paper_order(_buy("61", "100", "40"))
    # Unchanged when nothing is reserved.
    with pytest.raises(PaperTradeError, match="Insufficient paper cash"):
        execute_paper_order(_buy("101", "100", "0"))


def test_paper_order_request_is_spot_only():
    with pytest.raises(ValidationError):
        PaperOrderRequest(
            agent_id=uuid4(), symbol=FUT, action=TradeAction.BUY,
            market_price_usd=Decimal("1"), notional_usd=Decimal("1"),
            cash_balance_usd=Decimal("10"),
        )
    with pytest.raises(ValidationError):
        _buy("1", "10", "11")


def _risk_context(**overrides):
    values = {
        "agent_status": "active",
        "net_equity_usd": Decimal("1000"),
        "peak_net_equity_usd": Decimal("1000"),
        "cash_balance_usd": Decimal("800"),
        "position_quantity": Decimal("0"),
        "market_price_usd": Decimal("100"),
        "last_trade_at": None,
        "genome": {
            "min_confidence": 0.30,
            "risk_per_trade_pct": 0.01,
            "max_position_pct": 0.50,
            "stop_loss_pct": 0.02,
            "take_profit_rr": 2.0,
            "max_drawdown_pct": 0.20,
            "cooldown_minutes": 30,
            "entry_cash_pct": 0.10,
        },
    }
    values.update(overrides)
    return RiskContext(**values)


def test_risk_entry_cash_capacity_excludes_reserved_margin():
    base = evaluate_risk(
        action=TradeAction.BUY, confidence=Decimal("0.7"),
        context=_risk_context(), fee_bps=Decimal("0"),
    )
    assert base.approved and base.approved_notional_usd == Decimal("80.0")
    reduced = evaluate_risk(
        action=TradeAction.BUY, confidence=Decimal("0.7"),
        context=_risk_context(reserved_margin_usd=Decimal("300")),
        fee_bps=Decimal("0"),
    )
    assert reduced.approved and reduced.approved_notional_usd == Decimal("50.0")
    blocked = evaluate_risk(
        action=TradeAction.BUY, confidence=Decimal("0.7"),
        context=_risk_context(reserved_margin_usd=Decimal("800")),
        fee_bps=Decimal("0"),
    )
    assert not blocked.approved
    assert blocked.reason == "insufficient_available_cash_reserved_margin"
    inconsistent = evaluate_risk(
        action=TradeAction.BUY, confidence=Decimal("0.7"),
        context=_risk_context(reserved_margin_usd=Decimal("801")),
        fee_bps=Decimal("0"),
    )
    assert inconsistent.reason == "reserved_margin_inconsistent"


def test_reserved_margin_never_blocks_a_spot_exit():
    approval = evaluate_risk(
        action=TradeAction.CLOSE, confidence=Decimal("1"),
        context=_risk_context(
            position_quantity=Decimal("1"), reserved_margin_usd=Decimal("800")
        ),
    )
    assert approval.approved and approval.approved_action == TradeAction.CLOSE


def test_learning_reconstruction_ignores_futures_fills():
    agent = str(uuid4())
    rows = [
        {"id": "1", "agent_id": agent, "symbol": "BTC/USD", "side": "buy",
         "quantity": "1", "average_price": "100", "created_at": "2026-10-01T00:00:00+00:00",
         "market_type": "SPOT", "realized_pnl_usd": "0", "exchange_fee_usd": "0",
         "slippage_cost_usd": "0", "decision_id": None, "position_episode_id": None},
        {"id": "2", "agent_id": agent, "symbol": "BTC/USD", "side": "sell",
         "quantity": "1", "average_price": "110", "created_at": "2026-10-01T01:00:00+00:00",
         "market_type": "SPOT", "realized_pnl_usd": "10", "exchange_fee_usd": "0",
         "slippage_cost_usd": "0", "decision_id": None, "position_episode_id": None},
        # A SHORT: sell opens, buy closes. Long-only logic must never see it.
        {"id": "3", "agent_id": agent, "symbol": FUT, "side": "sell",
         "quantity": "0.01", "average_price": "40000", "created_at": "2026-10-01T02:00:00+00:00",
         "market_type": "FUTURES", "realized_pnl_usd": "0", "exchange_fee_usd": "0",
         "slippage_cost_usd": "0", "decision_id": None, "position_episode_id": None},
        {"id": "4", "agent_id": agent, "symbol": FUT, "side": "buy",
         "quantity": "0.01", "average_price": "39000", "created_at": "2026-10-01T03:00:00+00:00",
         "market_type": "FUTURES", "realized_pnl_usd": "10", "exchange_fee_usd": "0",
         "slippage_cost_usd": "0", "decision_id": None, "position_episode_id": None},
    ]
    episodes = reconstruct_closed_trade_episodes(rows)
    assert {episode["symbol"] for episode in episodes} == {"BTC/USD"}
    assert {
        episode["symbol"] for episode in reconstruct_position_episodes(rows)
    } == {"BTC/USD"}


def test_protective_exit_never_acts_on_a_futures_position():
    class Repo:
        def __getattr__(self, name):  # any repository call is a failure
            raise AssertionError(f"unexpected repository call {name}")

    closed = asyncio.run(execute_paper_protective_exit(
        repository=Repo(),
        agent={"id": uuid4()},
        position={**_futures_position(), "stop_loss_price_usd": Decimal("50000")},
        exchange="okx",
        trigger_price=Decimal("39000"),
        execution_price=Decimal("39000"),
        settings=None,
        source="test",
    ))
    assert closed is False


def test_lifecycle_close_waits_while_futures_positions_are_open():
    class Repo:
        def __init__(self, futures):
            self.futures = futures

        async def get_open_positions(self, agent_id):
            return []

        async def get_open_futures_positions_for_capital(self, agent_id):
            return self.futures

    async def close(futures):
        return await colony_worker._close_all_positions_for_lifecycle(
            repository=Repo(futures),
            agent={"id": uuid4()},
            exchange="okx",
            settings=None,
            forced_exit_reason="lifecycle_death_exit",
        )

    assert asyncio.run(close([_futures_position()])) is False
    assert asyncio.run(close([])) is True


def test_reproduction_cash_excludes_reserved_margin():
    assert colony_worker._available_cash(
        {"cash_balance_usd": "1000", "reserved_margin_usd": "300"}
    ) == Decimal("700")
    assert colony_worker._available_cash(
        {"cash_balance_usd": "1000"}
    ) == Decimal("1000")
