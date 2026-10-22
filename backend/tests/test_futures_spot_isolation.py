"""SPOT PAPER stays identical next to futures PAPER (phase C).

Unit tests: free cash in the SPOT Risk Guard context and the SPOT venue.
PostgreSQL tests (TEST_DATABASE_URL): SPOT readers never see FUTURES rows,
agent equity and colony exposure include futures at mark.
"""
import asyncio
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.domain.models import TradeAction
from app.services.execution import PaperExecutionVenue
from app.services.paper import execute_paper_order
from app.services.paper_protective_execution import execute_paper_protective_exit
from app.services.risk import RiskApproval
from app.workers import colony

D = Decimal
DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pg = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
AGENT = {
    "id": str(uuid4()),
    "status": "active",
    "net_equity_usd": "1000",
    "peak_net_equity_usd": "1000",
    "genome": {},
    "trading_style": "day",
}


class FakeRepository:
    def __init__(self, account, position=None):
        self.account = account
        self.position = position
        self.applied = []

    async def get_account(self, agent_id):
        return dict(self.account)

    async def get_position(self, *, agent_id, symbol):
        return self.position

    async def get_last_trade_at(self, agent_id):
        return None

    async def apply_fill(self, *, decision_id, agent, fill, approval):
        self.applied.append(fill)


def _settings(fee="40", slippage="5"):
    return SimpleNamespace(
        execution_mode="paper",
        exchange_provider="paper",
        market_data_provider="kraken",
        paper_fee_bps=D(fee),
        paper_slippage_bps=D(slippage),
    )


def _kraken_context(price="100"):
    from app.services.execution_context import build_spot_execution_context

    return build_spot_execution_context(
        venue="kraken",
        symbol="BTC/USD",
        reference={"last_price": D(price), "source": "kraken_ws_v2"},
    )


def _approval(action, notional):
    return RiskApproval(
        approved=True,
        requested_action=action,
        approved_action=action,
        reason="approved",
        confidence=D("1"),
        drawdown_pct=D("0"),
        requested_notional_usd=D(notional),
        approved_notional_usd=D(notional),
        stop_loss_price_usd=None,
        take_profit_price_usd=None,
    )


def _context(account):
    context, _ = asyncio.run(
        colony._risk_context(
            repository=FakeRepository(account),
            agent=AGENT,
            symbol="BTC/USD",
            price=D("100"),
        )
    )
    return context


def test_risk_context_cash_identical_without_reserved_margin():
    legacy = _context({"cash_balance_usd": D("1000.12345678")})
    zero = _context(
        {"cash_balance_usd": D("1000.12345678"), "reserved_margin_usd": D("0E-8")}
    )
    assert legacy.cash_balance_usd == D("1000.12345678")
    assert str(zero.cash_balance_usd) == str(legacy.cash_balance_usd)
    assert legacy == zero


def test_risk_context_uses_free_cash_when_margin_is_reserved():
    context = _context(
        {"cash_balance_usd": D("1000"), "reserved_margin_usd": D("300")}
    )
    assert context.cash_balance_usd == D("700")


def _buy(account, notional="500", settings=None):
    repository = FakeRepository(account)
    executed = asyncio.run(
        PaperExecutionVenue().execute_approved(
            repository=repository,
            agent=AGENT,
            symbol="BTC/USD",
            market_price_usd=D("100"),
            decision_id=uuid4(),
            approval=_approval(TradeAction.BUY, notional),
            settings=settings or _settings(),
            execution_context=_kraken_context(),
        )
    )
    return executed, repository.applied


def test_venue_buy_identical_with_zero_reserved_margin():
    _, legacy = _buy({"cash_balance_usd": D("1000")})
    _, zero = _buy({"cash_balance_usd": D("1000"), "reserved_margin_usd": D("0")})
    assert legacy == zero
    fill = legacy[0]
    assert fill.cash_balance_before_usd == D("1000")
    assert fill.cash_balance_after_usd == D("1000") - D("500") - D("2")


def test_venue_buy_refused_when_it_would_spend_reserved_margin():
    # 500 notional + 2 fee > 1000 - 600 free cash.
    executed, applied = _buy(
        {"cash_balance_usd": D("1000"), "reserved_margin_usd": D("600")}
    )
    assert executed is False and applied == []
    # Exactly the free cash is allowed; the fill math still sees the full
    # cash (the PaperFill is unchanged) and the DB CHECK is the backstop.
    executed, applied = _buy(
        {"cash_balance_usd": D("1000"), "reserved_margin_usd": D("498")}
    )
    assert executed is True
    assert applied[0].cash_balance_after_usd == D("498")


def test_insolvency_deficit_is_repaid_before_cash_backs_new_exposure():
    from app.services.futures_paper_types import FuturesAccountState

    # Cash pinned at reserved 0 after an insolvency, then a 1000 SPOT sale:
    # only 500 is really free.
    account = {
        "cash_balance_usd": D("1000"),
        "reserved_margin_usd": D("0"),
        "insolvency_deficit_usd": D("500"),
    }
    assert _context(account).cash_balance_usd == D("500")
    executed, applied = _buy(account, notional="600")
    assert executed is False and applied == []
    executed, _ = _buy(account, notional="400")
    assert executed is True
    state = FuturesAccountState(
        agent_id="a", cash_balance_usd=D("1000"), reserved_margin_usd=D("200"),
        realized_pnl_usd=D("0"), insolvency_deficit_usd=D("900"),
    )
    assert state.free_cash_usd == D("0")


def test_venue_sell_unaffected_by_reserved_margin():
    position = {"quantity": D("5"), "average_entry_price_usd": D("90")}
    results = []
    for reserved in (D("0"), D("999")):
        repository = FakeRepository(
            {"cash_balance_usd": D("1000"), "reserved_margin_usd": reserved},
            position=position,
        )
        executed = asyncio.run(
            PaperExecutionVenue().execute_approved(
                repository=repository,
                agent=AGENT,
                symbol="BTC/USD",
                market_price_usd=D("100"),
                decision_id=uuid4(),
                approval=_approval(TradeAction.CLOSE, "500"),
                settings=_settings(),
                execution_context=_kraken_context(),
            )
        )
        assert executed is True
        results.append(repository.applied[0])
    assert results[0] == results[1]


def test_protective_exit_never_acts_on_futures_rows():
    position = {
        "symbol": "BTC/USD:XPERP",
        "market_type": "FUTURES",
        "stop_loss_price_usd": D("1000000"),
        "take_profit_price_usd": None,
        "max_exit_at": "2000-01-01T00:00:00+00:00",
    }
    assert asyncio.run(
        execute_paper_protective_exit(
            repository=None,
            agent=AGENT,
            position=position,
            exchange="kraken",
            trigger_price=D("1"),
            execution_price=D("1"),
            settings=_settings(),
            source="test",
            execution_context=None,
        )
    ) is False


def test_lifecycle_close_all_waits_for_open_futures():
    class Repo:
        async def get_open_positions(self, agent_id):
            return []

        async def get_open_futures_positions(self, agent_id):
            return [{"symbol": "BTC/USD:XPERP"}]

    assert asyncio.run(
        colony._close_all_positions_for_lifecycle(
            repository=Repo(),
            agent=AGENT,
            exchange="kraken",
            settings=_settings(),
            forced_exit_reason="lifecycle_death_exit",
        )
    ) is False


# PostgreSQL -------------------------------------------------------------------


async def _seed(*, cash="1000", reserved="0", deficit="0"):
    from psycopg import AsyncConnection

    agent_id = uuid4()
    tag = uuid4().hex[:6].upper()
    spot = f"T{tag}/USD"
    long_symbol = f"L{tag}/USD:XPERP"
    short_symbol = f"S{tag}/USD:XPERP"
    async with await AsyncConnection.connect(DATABASE_URL) as conn:
        await conn.execute(
            """
            insert into public.agents (
              id, lineage, model_provider, model_name, birth_capital_usd,
              gross_equity_usd, net_equity_usd, peak_net_equity_usd
            ) values (%s, 'momentum-day', 'python', 'weighted', 1000, 1000, 1000, 1000)
            """,
            (agent_id,),
        )
        await conn.execute(
            """
            insert into public.paper_accounts (agent_id, cash_balance_usd)
            values (%s, %s)
            on conflict (agent_id) do update set cash_balance_usd = excluded.cash_balance_usd
            """,
            (agent_id, D(cash)),
        )
        await conn.execute(
            """
            update public.paper_accounts
               set reserved_margin_usd = %s, insolvency_deficit_usd = %s
             where agent_id = %s
            """,
            (D(reserved), D(deficit), agent_id),
        )
        now = datetime.now(timezone.utc)
        spot_episode = uuid4()
        await conn.execute(
            "insert into public.position_episodes (id, agent_id, symbol, opened_at) values (%s, %s, %s, %s)",
            (spot_episode, agent_id, spot, now),
        )
        await conn.execute(
            """
            insert into public.paper_positions (
              agent_id, symbol, quantity, average_entry_price_usd, opened_at,
              max_exit_at, position_episode_id
            ) values (%s, %s, 2, 100, %s, %s, %s)
            """,
            (agent_id, spot, now, now + timedelta(days=1), spot_episode),
        )
        for symbol, side in ((long_symbol, "LONG"), (short_symbol, "SHORT")):
            episode = uuid4()
            await conn.execute(
                """
                insert into public.position_episodes (
                  id, agent_id, symbol, opened_at, market_type, position_side,
                  venue, instrument_id
                ) values (%s, %s, %s, %s, 'FUTURES', %s, 'okx', 'X-TEST')
                """,
                (episode, agent_id, symbol, now, side),
            )
            # base quantity 0.1 at 1 000 USD entry, leverage 2, margin 50.
            await conn.execute(
                """
                insert into public.paper_positions (
                  agent_id, symbol, quantity, average_entry_price_usd, opened_at,
                  max_exit_at, position_episode_id, market_type, position_side,
                  venue, instrument_id, contract_quantity, contract_size,
                  leverage, initial_margin_usd, maintenance_margin_usd,
                  instrument_metadata_fingerprint, price_currency,
                  settle_currency, average_entry_price_native
                ) values (
                  %s, %s, 0.1, 1000, %s, %s, %s, 'FUTURES', %s, 'okx',
                  'X-TEST', 100, 0.001, 2, 50, 1, 'fp', 'USD', 'USD', 1000
                )
                """,
                (agent_id, symbol, now, now + timedelta(days=1), episode, side),
            )
        await conn.commit()
    return agent_id, spot, long_symbol, short_symbol


async def _mark(symbol, price, *, age_seconds=1):
    from psycopg import AsyncConnection

    at = datetime.now(timezone.utc) - timedelta(seconds=age_seconds)
    async with await AsyncConnection.connect(DATABASE_URL) as conn:
        await conn.execute(
            """
            insert into public.futures_market_snapshots (
              venue, internal_symbol, instrument_id, price_currency, mark_price,
              mark_observed_at, funding_status, source, observed_at
            ) values ('okx', %s, 'X-TEST', 'USD', %s, %s, 'no_rate_published', 'test', %s)
            """,
            (symbol, D(price), at, at),
        )
        await conn.commit()


async def _cleanup(agent_id, symbols):
    from psycopg import AsyncConnection

    async with await AsyncConnection.connect(DATABASE_URL) as conn:
        await conn.execute("delete from public.paper_positions where agent_id = %s", (agent_id,))
        # Episodes are append-preserving; the test removes only its own,
        # with the guard disabled inside this one transaction.
        await conn.execute(
            "alter table public.position_episodes disable trigger position_episodes_integrity"
        )
        await conn.execute("delete from public.position_episodes where agent_id = %s", (agent_id,))
        await conn.execute(
            "alter table public.position_episodes enable trigger position_episodes_integrity"
        )
        await conn.execute("delete from public.paper_accounts where agent_id = %s", (agent_id,))
        await conn.execute("delete from public.agents where id = %s", (agent_id,))
        await conn.execute(
            "delete from public.futures_market_snapshots where internal_symbol = any(%s)",
            (list(symbols),),
        )
        await conn.commit()


def _repository():
    from app.services.postgres_repositories import PostgresColonyRepository

    repository = PostgresColonyRepository(database_url=DATABASE_URL)

    async def price(*, exchange, symbol):
        if ":" in symbol:
            raise AssertionError(f"futures symbol valued as SPOT: {symbol}")
        return D("100")

    repository.get_latest_market_price = price
    return repository


def _run(body, **seed):
    async def main():
        seeded = await _seed(**seed)
        try:
            await body(*seeded)
        finally:
            await _cleanup(seeded[0], seeded[1:])

    asyncio.run(main())


@pg
def test_spot_readers_exclude_futures_rows():
    from app.services.agent_replay_repository import PostgresAgentReplayRepository
    from app.services.learning_analysis_repository import (
        PostgresLearningAnalysisRepository,
    )

    async def body(agent_id, spot, long_symbol, short_symbol):
        repository = _repository()
        open_spot = await repository.get_open_positions(agent_id)
        assert [row["symbol"] for row in open_spot] == [spot]
        assert await repository.get_position(agent_id=agent_id, symbol=long_symbol) is None
        assert (await repository.get_position(agent_id=agent_id, symbol=spot))["symbol"] == spot
        assert await repository.get_realtime_open_positions(symbol=long_symbol) == []
        futures = await repository.get_open_futures_positions(agent_id)
        assert sorted(row["symbol"] for row in futures) == sorted([long_symbol, short_symbol])
        spot_exposure = await repository.get_agent_spot_exposure(agent_id, exchange="test")
        assert spot_exposure.gross_notional_usd == D("200")
        replay = PostgresAgentReplayRepository(database_url=DATABASE_URL)
        assert await replay.get_open_positions(symbol=long_symbol) == []
        targets = await PostgresLearningAnalysisRepository(
            database_url=DATABASE_URL
        ).get_paper_parent_epoch_targets()
        symbols = {row["symbol"] for row in targets}
        assert long_symbol not in symbols and short_symbol not in symbols
        facts = await repository.get_futures_agent_facts(agent_id)
        assert facts.status == "active" and facts.net_equity_usd == D("1000")
        assert facts.max_position_pct == D("0.20")

    _run(body)


@pg
def test_refresh_agent_equity_values_long_short_and_deficit():
    async def body(agent_id, spot, long_symbol, short_symbol):
        repository = _repository()
        await _mark(long_symbol, "1100")   # LONG  +0.1 x 100 = +10
        await _mark(short_symbol, "1050")  # SHORT -0.1 x 50  = -5
        agent = await repository.get_agent(agent_id)
        await repository.refresh_agent_equity(agent=agent, exchange="test")
        refreshed = await repository.get_agent(agent_id)
        # cash 1000 + spot 2 x 100 + 10 - 5 - deficit 30
        assert D(str(refreshed["gross_equity_usd"])) == D("1175")
        assert D(str(refreshed["net_equity_usd"])) == D("1175")

    _run(body, deficit="30")


@pg
def test_refresh_agent_equity_skips_on_stale_futures_mark():
    async def body(agent_id, spot, long_symbol, short_symbol):
        repository = _repository()
        await _mark(long_symbol, "500")  # a big loss, but stale
        await _mark(short_symbol, "1000")
        await _mark(long_symbol, "400", age_seconds=10_000)
        agent = await repository.get_agent(agent_id)
        before = dict(agent)
        # Latest LONG mark (by mark time) is 500 and fresh -> valued.
        await repository.refresh_agent_equity(agent=agent, exchange="test")
        valued = await repository.get_agent(agent_id)
        assert D(str(valued["gross_equity_usd"])) == D("1000") + D("200") - D("50")
        # Make every mark stale: nothing is refreshed, the loss is not hidden
        # behind an entry-price valuation.
        from psycopg import AsyncConnection

        async with await AsyncConnection.connect(DATABASE_URL) as conn:
            await conn.execute(
                "update public.agents set gross_equity_usd = %s, net_equity_usd = %s where id = %s",
                (before["gross_equity_usd"], before["net_equity_usd"], agent_id),
            )
            await conn.execute(
                """
                update public.futures_market_snapshots
                   set mark_observed_at = mark_observed_at - interval '1 day',
                       observed_at = observed_at - interval '1 day'
                 where internal_symbol = any(%s)
                """,
                ([long_symbol, short_symbol],),
            )
            await conn.commit()
        await repository.refresh_agent_equity(agent=agent, exchange="test")
        unchanged = await repository.get_agent(agent_id)
        assert unchanged["gross_equity_usd"] == before["gross_equity_usd"]
        assert unchanged["net_equity_usd"] == before["net_equity_usd"]
        valuations = await repository.get_futures_position_valuations(agent_id)
        assert {item.reason for item in valuations} == {"mark_stale"}
        assert all(item.conservative_notional_usd > 0 for item in valuations)

    _run(body)


@pg
def test_colony_exposure_includes_futures_notional():
    async def body(agent_id, spot, long_symbol, short_symbol):
        repository = _repository()
        await _mark(long_symbol, "1100")
        # SHORT has no mark: counted at its conservative entry notional.
        with_futures = await repository.get_colony_total_exposure_usd(exchange="test")
        valuations = {
            item.symbol: item
            for item in await repository.get_futures_position_valuations(agent_id)
        }
        assert valuations[long_symbol].notional_usd == D("110")
        assert valuations[short_symbol].notional_usd is None
        assert valuations[short_symbol].conservative_notional_usd == D("100")
        from psycopg import AsyncConnection

        async with await AsyncConnection.connect(DATABASE_URL) as conn:
            await conn.execute(
                "delete from public.paper_positions where agent_id = %s and market_type = 'FUTURES'",
                (agent_id,),
            )
            await conn.commit()
        without_futures = await repository.get_colony_total_exposure_usd(exchange="test")
        assert with_futures - without_futures == D("210")

    _run(body)
