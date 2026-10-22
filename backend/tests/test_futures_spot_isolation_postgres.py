"""FUTURES rows next to SPOT rows: SPOT readers ignore them, the shared
capital base counts them (docs/okx-futures-long-short.md, phase C)."""

import asyncio
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.domain.models import PaperOrderRequest, TradeAction
from app.services.agent_replay_repository import PostgresAgentReplayRepository
from app.services.colony_repository import ColonyRepositoryError
from app.services.execution import PaperExecutionVenue
from app.services.learning import reconstruct_closed_trade_episodes
from app.services.learning_analysis_repository import (
    PostgresLearningAnalysisRepository,
)
from app.services.learning_repository import PostgresLearningRepository
from app.services.paper import PaperTradeError, execute_paper_order
from app.services.postgres_repositories import (
    PostgresColonyRepository,
    PostgresDashboardRepository,
    PostgresMarketDataRepository,
)
from app.services.risk import RiskApproval

DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not DATABASE_URL, reason="TEST_DATABASE_URL is not configured"
)

FUT = "BTC/USD:XPERP"
INSTRUMENT = "BTC-USD_UM_XPERP"
SPOT_PRICE = Decimal("110")
SPOT_QTY = Decimal("2")
FUT_QTY = Decimal("0.01")
FUT_ENTRY = Decimal("40000")
FUT_MARK = Decimal("39000")
FUT_UNREALIZED = Decimal("10")  # SHORT: (40000 - 39000) * 0.01
FUT_MARGIN = Decimal("200")
DEFICIT = Decimal("5")


def _run(coro):
    return asyncio.run(coro)


async def _connect():
    return await AsyncConnection.connect(DATABASE_URL, row_factory=dict_row)


async def _setup():
    colony = PostgresColonyRepository(database_url=DATABASE_URL)
    market = PostgresMarketDataRepository(database_url=DATABASE_URL)
    spot = f"ISO{uuid4().hex[:6].upper()}/USD"
    lineage = f"futures-isolation-{uuid4().hex[:8]}"
    await market.upsert_realtime_price({
        "exchange": "kraken",
        "symbol": spot,
        "observed_at": datetime.now(timezone.utc),
        "last_price": SPOT_PRICE,
        "bid_price": SPOT_PRICE,
        "ask_price": SPOT_PRICE,
        "source": "test",
    })
    agent_id = uuid4()
    now = datetime.now(timezone.utc)
    async with await _connect() as conn:
        async with conn.transaction():
            await conn.execute(
                """
                insert into public.agents (
                  id, lineage, model_provider, model_name, birth_capital_usd,
                  gross_equity_usd, net_equity_usd, peak_net_equity_usd
                ) values (%s, %s, 'python', 'weighted', 1000, 1000, 1000, 1000)
                """,
                (agent_id, lineage),
            )
            await conn.execute(
                """
                insert into public.paper_accounts (
                  agent_id, cash_balance_usd, reserved_margin_usd,
                  futures_deficit_usd
                ) values (%s, 1000, %s, %s)
                on conflict (agent_id) do update
                   set cash_balance_usd = 1000,
                       reserved_margin_usd = excluded.reserved_margin_usd,
                       futures_deficit_usd = excluded.futures_deficit_usd
                """,
                (agent_id, FUT_MARGIN, DEFICIT),
            )
            # SPOT: open long + its buy fill.
            spot_episode = (await (await conn.execute(
                """
                insert into public.position_episodes (agent_id, symbol, opened_at)
                values (%s, %s, %s) returning id
                """,
                (agent_id, spot, now - timedelta(hours=1)),
            )).fetchone())["id"]
            await conn.execute(
                """
                insert into public.paper_positions (
                  agent_id, symbol, quantity, average_entry_price_usd,
                  opened_at, max_exit_at, position_episode_id
                ) values (%s, %s, %s, 100, %s, %s, %s)
                """,
                (agent_id, spot, SPOT_QTY, now - timedelta(hours=1),
                 now + timedelta(days=1), spot_episode),
            )
            await conn.execute(
                """
                insert into public.trades (
                  agent_id, exchange, symbol, side, quantity, average_price,
                  gross_notional_usd, position_episode_id, opened_at, created_at
                ) values (%s, 'kraken', %s, 'buy', %s, 100, 200, %s, %s, %s)
                """,
                (agent_id, spot, SPOT_QTY, spot_episode,
                 now - timedelta(hours=1), now - timedelta(hours=1)),
            )
            await conn.execute(
                """
                insert into public.agent_decisions (
                  agent_id, symbol, action, confidence, strategy_score
                ) values (%s, %s, 'buy', 0.5, 0.5)
                """,
                (agent_id, spot),
            )
            # FUTURES: a SHORT opened by a SELL (order, fill, trade).
            futures_decision = (await (await conn.execute(
                """
                insert into public.agent_decisions (
                  agent_id, symbol, action, confidence, strategy_score
                ) values (%s, %s, 'sell', 0.5, 0.5) returning id
                """,
                (agent_id, FUT),
            )).fetchone())["id"]
            futures_episode = (await (await conn.execute(
                """
                insert into public.position_episodes (
                  agent_id, symbol, opened_at, market_type, position_side,
                  venue, instrument_id
                ) values (%s, %s, %s, 'FUTURES', 'SHORT', 'okx', %s)
                returning id
                """,
                (agent_id, FUT, now - timedelta(minutes=30), INSTRUMENT),
            )).fetchone())["id"]
            await conn.execute(
                """
                insert into public.paper_positions (
                  agent_id, symbol, quantity, average_entry_price_usd,
                  opened_at, max_exit_at, position_episode_id,
                  market_type, position_side, venue, instrument_id,
                  contract_quantity, contract_size, leverage,
                  initial_margin_usd, maintenance_margin_usd,
                  liquidation_price_usd, instrument_metadata_fingerprint,
                  price_currency, settle_currency, last_mark_price,
                  last_marked_at, unrealized_pnl_usd,
                  stop_loss_price_usd, take_profit_price_usd
                ) values (
                  %s, %s, %s, %s, %s, %s, %s,
                  'FUTURES', 'SHORT', 'okx', %s,
                  1, 0.01, 2, %s, 2.5, 59000, 'fp-test',
                  'USD', 'USDC', %s, %s, %s,
                  1, 1
                )
                """,
                (agent_id, FUT, FUT_QTY, FUT_ENTRY,
                 now - timedelta(minutes=30), now - timedelta(minutes=1),
                 futures_episode, INSTRUMENT, FUT_MARGIN, FUT_MARK, now,
                 FUT_UNREALIZED),
            )
            order_id = (await (await conn.execute(
                """
                insert into public.execution_orders (
                  decision_id, agent_id, position_episode_id, exchange,
                  symbol, side, execution_mode, simulated,
                  client_order_id, requested_quantity,
                  requested_notional_usd, status, market_type,
                  position_side, position_effect, reduce_only, venue,
                  instrument_id, contract_quantity, leverage, time_in_force
                ) values (
                  %s, %s, %s, 'okx', %s, 'sell', 'paper', true, %s,
                  %s, 400, 'filled', 'FUTURES', 'SHORT', 'OPEN', false,
                  'okx', %s, 1, 2, 'IOC'
                ) returning id
                """,
                (futures_decision, agent_id, futures_episode, FUT,
                 f"paper-futures:{futures_decision}", FUT_QTY, INSTRUMENT),
            )).fetchone())["id"]
            fx = (
                "taker", Decimal("5"), "USDC", Decimal("0"), Decimal("0.2"),
                Decimal("1.0001"), "ask", now, "test-fx",
            )
            fill_id = (await (await conn.execute(
                """
                insert into public.execution_fills (
                  order_id, decision_id, agent_id, position_episode_id,
                  exchange, symbol, side, quantity, fill_price_usd,
                  gross_notional_usd, exchange_fee_usd, filled_at,
                  market_type, position_side, position_effect, reduce_only,
                  venue, instrument_id, contract_quantity,
                  liquidity, fee_bps, settle_currency, settle_realized_pnl,
                  settle_fee, fx_rate_to_usd, fx_side, fx_observed_at,
                  fx_source
                ) values (
                  %s, %s, %s, %s, 'okx', %s, 'sell', %s, %s, 400, 0.2, %s,
                  'FUTURES', 'SHORT', 'OPEN', false, 'okx', %s, 1,
                  %s, %s, %s, %s, %s, %s, %s, %s, %s
                ) returning id
                """,
                (order_id, futures_decision, agent_id, futures_episode, FUT,
                 FUT_QTY, FUT_ENTRY, now, INSTRUMENT, *fx),
            )).fetchone())["id"]
            await conn.execute(
                """
                insert into public.trades (
                  agent_id, decision_id, exchange, symbol, side, quantity,
                  average_price, gross_notional_usd, exchange_fee_usd,
                  position_episode_id, execution_order_id,
                  execution_fill_id, opened_at, market_type, position_side,
                  position_effect, reduce_only, venue, instrument_id,
                  contract_quantity, liquidity, fee_bps, settle_currency,
                  settle_realized_pnl, settle_fee, fx_rate_to_usd, fx_side,
                  fx_observed_at, fx_source
                ) values (
                  %s, %s, 'okx', %s, 'sell', %s, %s, 400, 0.2, %s, %s, %s,
                  %s, 'FUTURES', 'SHORT', 'OPEN', false, 'okx', %s, 1,
                  %s, %s, %s, %s, %s, %s, %s, %s, %s
                )
                """,
                (agent_id, futures_decision, FUT, FUT_QTY, FUT_ENTRY,
                 futures_episode, order_id, fill_id, now, INSTRUMENT, *fx),
            )
    return SimpleNamespace(
        colony=colony, agent_id=agent_id, spot=spot, lineage=lineage
    )


async def _teardown(agent_id):
    async with await _connect() as conn:
        async with conn.transaction():
            await conn.execute(
                "delete from public.paper_positions where agent_id = %s",
                (agent_id,),
            )
            await conn.execute(
                """
                update public.position_episodes set closed_at = now()
                 where agent_id = %s and closed_at is null
                """,
                (agent_id,),
            )
            await conn.execute(
                """
                update public.paper_accounts
                   set reserved_margin_usd = 0, futures_deficit_usd = 0
                 where agent_id = %s
                """,
                (agent_id,),
            )
            await conn.execute(
                "update public.agents set status = 'dead' where id = %s",
                (agent_id,),
            )


@pytest.fixture(scope="module")
def world():
    state = _run(_setup())
    try:
        yield state
    finally:
        _run(_teardown(state.agent_id))


def test_spot_position_readers_never_see_futures(world):
    colony = world.colony

    async def body():
        positions = await colony.get_open_positions(world.agent_id)
        assert [row["symbol"] for row in positions] == [world.spot]
        assert all(row["market_type"] == "SPOT" for row in positions)
        assert not [
            row for row in await colony.get_realtime_open_positions(symbol=FUT)
            if row["agent_id"] == world.agent_id
        ]
        assert [
            row["symbol"]
            for row in await colony.get_realtime_open_positions(
                symbol=world.spot
            )
            if row["agent_id"] == world.agent_id
        ] == [world.spot]
        assert await colony.raise_research_atr_trailing_stop(
            agent_id=world.agent_id,
            symbol=FUT,
            exchange="okx",
            base_interval_minutes=15,
            atr_value=Decimal("100"),
            atr_multiple=Decimal("2"),
            now=datetime.now(timezone.utc),
        ) is None
        futures = await colony.get_open_futures_positions_for_capital(
            world.agent_id
        )
        assert [row["symbol"] for row in futures] == [FUT]
        assert futures[0]["position_side"] == "SHORT"

    _run(body())


def test_equity_counts_futures_unrealized_and_deficit_never_notional(world):
    colony = world.colony

    async def body():
        agent = await colony.get_agent(world.agent_id)
        await colony.refresh_agent_equity(agent=agent, exchange="kraken")
        account = await colony.get_account(world.agent_id)
        cash = Decimal(str(account["cash_balance_usd"]))
        spot_qty = Decimal(str((await colony.get_position(
            agent_id=world.agent_id, symbol=world.spot
        ))["quantity"]))
        refreshed = await colony.get_agent(world.agent_id)
        expected_gross = cash + spot_qty * SPOT_PRICE + FUT_UNREALIZED
        assert Decimal(str(refreshed["gross_equity_usd"])) == expected_gross
        assert Decimal(str(refreshed["net_equity_usd"])) == (
            expected_gross - DEFICIT
        )

        # An unmarked position counts 0, never its notional.
        async with await _connect() as conn:
            await conn.execute(
                """
                update public.paper_positions
                   set unrealized_pnl_usd = null
                 where agent_id = %s and symbol = %s
                """,
                (world.agent_id, FUT),
            )
            await conn.commit()
        try:
            await colony.refresh_agent_equity(agent=refreshed, exchange="kraken")
            again = await colony.get_agent(world.agent_id)
            assert Decimal(str(again["gross_equity_usd"])) == (
                cash + spot_qty * SPOT_PRICE
            )
        finally:
            async with await _connect() as conn:
                await conn.execute(
                    """
                    update public.paper_positions
                       set unrealized_pnl_usd = %s
                     where agent_id = %s and symbol = %s
                    """,
                    (FUT_UNREALIZED, world.agent_id, FUT),
                )
                await conn.commit()

    _run(body())


def test_colony_exposure_includes_futures_notional_under_its_own_key(world):
    colony = world.colony

    async def body():
        by_symbol = await colony.get_colony_exposure_by_symbol_usd(
            exchange="kraken"
        )
        spot_qty = Decimal(str((await colony.get_position(
            agent_id=world.agent_id, symbol=world.spot
        ))["quantity"]))
        assert by_symbol[world.spot] == spot_qty * SPOT_PRICE
        assert FUT in by_symbol and "BTC/USD" not in by_symbol
        total = await colony.get_colony_total_exposure_usd(exchange="kraken")
        assert total == sum(by_symbol.values(), Decimal("0"))

        # Futures notional is |base| x mark (390), or x entry without mark.
        mine = FUT_QTY * FUT_MARK
        others = by_symbol[FUT] - mine
        async with await _connect() as conn:
            await conn.execute(
                """
                update public.paper_positions
                   set last_mark_price = null, last_marked_at = null
                 where agent_id = %s and symbol = %s
                """,
                (world.agent_id, FUT),
            )
            await conn.commit()
        try:
            unmarked = await colony.get_colony_exposure_by_symbol_usd(
                exchange="kraken"
            )
            assert unmarked[FUT] - others == FUT_QTY * FUT_ENTRY
        finally:
            async with await _connect() as conn:
                await conn.execute(
                    """
                    update public.paper_positions
                       set last_mark_price = %s, last_marked_at = now()
                     where agent_id = %s and symbol = %s
                    """,
                    (FUT_MARK, world.agent_id, FUT),
                )
                await conn.commit()
        assert others >= 0

    _run(body())


def test_learning_replay_and_ledgers_ignore_futures_trades(world):
    learning = PostgresLearningRepository(database_url=DATABASE_URL)
    analysis = PostgresLearningAnalysisRepository(database_url=DATABASE_URL)
    replay = PostgresAgentReplayRepository(database_url=DATABASE_URL)

    async def body():
        trades = [
            row for row in await learning.get_all_paper_trades()
            if str(row["agent_id"]) == str(world.agent_id)
        ]
        assert [row["symbol"] for row in trades] == [world.spot]
        assert all(
            episode["symbol"] != FUT
            for episode in reconstruct_closed_trade_episodes(trades)
        )
        ledger = [
            row for row in await world.colony.list_paper_trades_until(
                end_at=datetime.now(timezone.utc) + timedelta(minutes=1)
            )
            if str(row["agent_id"]) == str(world.agent_id)
        ]
        assert [row["symbol"] for row in ledger] == [world.spot]
        targets = {
            (row["lineage"], row["symbol"])
            for row in await analysis.get_paper_parent_epoch_targets()
        }
        assert (world.lineage, world.spot) in targets
        assert (world.lineage, FUT) not in targets
        assert not [
            row for row in await replay.get_open_positions(symbol=FUT)
            if str(row["agent_id"]) == str(world.agent_id)
        ]
        now = datetime.now(timezone.utc)
        assert not [
            row for row in await replay.get_recent_executions(
                symbol=FUT, start=now - timedelta(days=1),
                end=now + timedelta(minutes=1),
            )
            if str(row["agent_id"]) == str(world.agent_id)
        ]

    _run(body())


def test_overview_keeps_positions_spot_and_lists_futures_separately(world):
    dashboard = PostgresDashboardRepository(database_url=DATABASE_URL)

    async def body():
        overview = await dashboard.get_overview()
        assert all(":" not in row["symbol"] for row in overview["positions"])
        assert all(":" not in row["symbol"] for row in overview["recent_trades"])
        assert any(
            str(row["agent_id"]) == str(world.agent_id)
            for row in overview["positions"]
        )
        futures = [
            row for row in overview["futures_positions"]
            if str(row["agent_id"]) == str(world.agent_id)
        ]
        assert len(futures) == 1
        row = futures[0]
        assert row["symbol"] == FUT and row["side"] == "SHORT"
        assert Decimal(str(row["contracts"])) == 1
        assert Decimal(str(row["entry_price"])) == FUT_ENTRY
        assert Decimal(str(row["last_mark_price"])) == FUT_MARK
        assert Decimal(str(row["leverage"])) == 2
        assert Decimal(str(row["margin_usd"])) == FUT_MARGIN
        assert Decimal(str(row["liquidation_price"])) == 59000
        assert Decimal(str(row["unrealized_pnl_usd"])) == FUT_UNREALIZED
        agent = next(
            item for item in overview["agents"]
            if str(item["id"]) == str(world.agent_id)
        )
        assert Decimal(str(agent["reserved_margin_usd"])) == FUT_MARGIN
        assert Decimal(str(agent["futures_deficit_usd"])) == DEFICIT
        # A futures SELL (opening a short) is not the agent's last SPOT trade.
        assert agent["last_trade_side"] == "BUY"

    _run(body())


def test_spot_buy_uses_cash_minus_reserved_margin(world):
    colony = world.colony
    venue = PaperExecutionVenue()
    settings = SimpleNamespace(paper_fee_bps="0", paper_slippage_bps="0")

    def approval(notional):
        return RiskApproval(
            approved=True,
            requested_action=TradeAction.BUY,
            approved_action=TradeAction.BUY,
            reason="approved_entry",
            confidence=Decimal("0.9"),
            drawdown_pct=Decimal("0"),
            requested_notional_usd=Decimal(notional),
            approved_notional_usd=Decimal(notional),
            stop_loss_price_usd=Decimal("100"),
            take_profit_price_usd=Decimal("130"),
        )

    async def decision():
        return await colony.save_decision(
            agent_id=world.agent_id,
            symbol=world.spot,
            action=TradeAction.BUY,
            confidence=Decimal("0.9"),
            rationale="isolation-test",
            strategy_score=Decimal("0.9"),
            strategy_snapshot={},
            intelligence_run_id=None,
            market_snapshot={"price_usd": str(SPOT_PRICE)},
        )

    async def body():
        agent = await colony.get_agent(world.agent_id)
        before = await colony.get_account(world.agent_id)
        cash = Decimal(str(before["cash_balance_usd"]))
        reserved = Decimal(str(before["reserved_margin_usd"]))
        assert reserved == FUT_MARGIN

        # More than cash - reserved: refused before anything is booked.
        with pytest.raises(PaperTradeError, match="futures margin"):
            await venue.execute_approved(
                repository=colony, agent=agent, symbol=world.spot,
                market_price_usd=SPOT_PRICE, decision_id=await decision(),
                approval=approval(str(cash - reserved + 1)),
                settings=settings,
            )
        assert Decimal(str(
            (await colony.get_account(world.agent_id))["cash_balance_usd"]
        )) == cash

        # The repository refuses a fill priced without the reservation.
        bypass = execute_paper_order(PaperOrderRequest(
            agent_id=world.agent_id, symbol=world.spot,
            action=TradeAction.BUY, market_price_usd=SPOT_PRICE,
            notional_usd=cash - reserved + 1, cash_balance_usd=cash,
            position_quantity=SPOT_QTY,
            average_entry_price_usd=Decimal("100"),
        ))
        with pytest.raises(ColonyRepositoryError, match="reserved futures margin"):
            await colony.apply_fill(
                decision_id=await decision(), agent=agent, fill=bypass,
                approval=approval(str(cash - reserved + 1)),
            )

        # Within the available cash: filled, reservation untouched.
        assert await venue.execute_approved(
            repository=colony, agent=agent, symbol=world.spot,
            market_price_usd=SPOT_PRICE, decision_id=await decision(),
            approval=approval("55"), settings=settings,
        ) is True
        after = await colony.get_account(world.agent_id)
        assert Decimal(str(after["cash_balance_usd"])) == cash - 55
        assert Decimal(str(after["reserved_margin_usd"])) == FUT_MARGIN
        position = await colony.get_position(
            agent_id=world.agent_id, symbol=world.spot
        )
        assert Decimal(str(position["quantity"])) == SPOT_QTY + Decimal("0.5")

        # The SPOT venue never books a futures symbol.
        with pytest.raises(Exception, match="futures"):
            await venue.execute_approved(
                repository=colony, agent=agent, symbol=FUT,
                market_price_usd=FUT_MARK, decision_id=await decision(),
                approval=approval("10"), settings=settings,
            )

    _run(body())
