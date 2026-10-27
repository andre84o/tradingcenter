"""P6: every reader of trades, position_episodes and execution_fills says
which market it reads.

docs/multi-venue-inventory.md, "Marknadstypsfilter för läsare (P6)". A
reader with SPOT semantics (a buy opens, long only, a spot price) filters
``market_type = 'SPOT'``; a reader that is market-neutral on purpose is
listed below with the reason. A new reader that does neither fails here, so
futures rows can never leak into SPOT learning, replay, dashboards or
reports once futures write them.
"""
import ast
import os
import re
from pathlib import Path
from uuid import uuid4

import pytest

BACKEND = Path(__file__).resolve().parents[1]
READ = re.compile(
    r"\b(?:from|join)\s+(?:public\.)?(?:trades|position_episodes|execution_fills)\b",
    re.IGNORECASE,
)

# (file, function) -> why it reads every market on purpose.
MARKET_NEUTRAL = {
    ("app/services/postgres_repositories.py", "count_closed_trades_since"):
        "a risk class review counts the agent's closed trades in every market "
        "(app.services.risk_classes); the class covers the whole agent",
    ("app/services/decision_provenance_repository.py", "get_decision_provenance"):
        "the provenance of one decision shows every trade and fill it produced",
    ("app/services/futures_paper_repository.py", "find_order"):
        "the fills of one futures order, by its id",
    ("app/services/knowledge_forward_repository.py", "get_paper_trade_outcomes"):
        "trades by id from trade_learning_outcomes, which come only from "
        "SPOT trades (get_all_paper_trades filters SPOT)",
    ("app/services/learning_analysis_repository.py", "get_paper_observations"):
        "trades by id from trade_learning_outcomes (SPOT only, as above)",
    ("app/services/learning_repository.py", "get_pending_paper_venue_shadow_outcomes"):
        "trades by id from trade_learning_outcomes (SPOT only, as above)",
}


def _readers():
    found = set()
    for root in ("app", "scripts"):
        for path in sorted((BACKEND / root).rglob("*.py")):
            relative = path.relative_to(BACKEND).as_posix()
            tree = ast.parse(path.read_text())
            for function in ast.walk(tree):
                if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                for node in ast.walk(function):
                    if (
                        isinstance(node, ast.Constant)
                        and isinstance(node.value, str)
                        and READ.search(node.value)
                    ):
                        found.add(
                            (relative, function.name, "market_type" in node.value)
                        )
    return found


def test_every_reader_names_its_market_or_is_listed():
    unfiltered = {
        (path, name) for path, name, filtered in _readers() if not filtered
    }
    unexplained = sorted(unfiltered - set(MARKET_NEUTRAL))
    assert not unexplained, (
        "Readers of trades/position_episodes/execution_fills without a "
        f"market_type filter: {unexplained}. Filter market_type = 'SPOT' "
        "or list the reader in MARKET_NEUTRAL with the reason."
    )


def test_the_market_neutral_list_has_no_stale_entries():
    unfiltered = {
        (path, name) for path, name, filtered in _readers() if not filtered
    }
    assert not set(MARKET_NEUTRAL) - unfiltered


@pytest.mark.parametrize(
    "path, fragment",
    [
        ("app/services/learning_repository.py", "and market_type = 'SPOT'"),
        ("app/services/postgres_repositories.py", "and market_type = 'SPOT'\n                   and opened_at <= %s"),
        ("app/services/agent_replay_repository.py", "and x.market_type = 'SPOT'"),
        ("app/services/autonomous_trader_repository.py", "and market_type = 'SPOT'"),
    ],
)
def test_spot_learning_replay_and_agent1_read_spot_only(path, fragment):
    assert fragment in (BACKEND / path).read_text()


DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_spot_learning_never_sees_a_futures_trade():
    """A FUTURES trade row (a SHORT opened with a sell) is invisible to the
    SPOT learning and replay readers. One rolled-back transaction."""
    import asyncio
    from contextlib import asynccontextmanager
    from datetime import datetime, timezone

    from psycopg import AsyncConnection
    from psycopg.rows import dict_row

    from app.services.learning_repository import PostgresLearningRepository
    from app.services.postgres_repositories import PostgresColonyRepository

    async def run():
        conn = await AsyncConnection.connect(DATABASE_URL, row_factory=dict_row)
        try:
            agent_id = uuid4()
            now = datetime.now(timezone.utc)
            await conn.execute(
                """
                insert into public.agents (
                  id, lineage, model_provider, model_name, birth_capital_usd,
                  gross_equity_usd, net_equity_usd, peak_net_equity_usd
                ) values (%s, 'momentum-day', 'python', 'weighted', 1000,
                          1000, 1000, 1000)
                """,
                (agent_id,),
            )
            tag = uuid4().hex[:6].upper()
            for symbol, extra_columns, extra_values in (
                (f"S{tag}/USD", "", ()),
                (
                    f"F{tag}/USD:XPERP",
                    ", market_type, position_side, position_effect, venue, "
                    "instrument_id, contract_quantity, reduce_only",
                    ("FUTURES", "SHORT", "OPEN", "okx", "X-TEST", 1, False),
                ),
            ):
                await conn.execute(
                    f"""
                    insert into public.trades (
                      agent_id, exchange, symbol, side, quantity,
                      average_price, gross_notional_usd, execution_mode,
                      simulated, opened_at{extra_columns}
                    ) values (
                      %s, 'paper', %s, 'sell', 1, 100, 100, 'paper', true,
                      %s{", %s" * len(extra_values)}
                    )
                    """,
                    (agent_id, symbol, now, *extra_values),
                )

            @asynccontextmanager
            async def same_transaction():
                yield conn

            learning = PostgresLearningRepository(database_url=DATABASE_URL)
            learning._connection = same_transaction
            colony = PostgresColonyRepository(database_url=DATABASE_URL)
            colony._connection = same_transaction

            learned = {
                row["symbol"]
                for row in await learning.get_all_paper_trades()
                if str(row["agent_id"]) == str(agent_id)
            }
            assert learned == {f"S{tag}/USD"}
            replayed = {
                row["symbol"]
                for row in await colony.list_paper_trades_until(
                    end_at=now, limit=100000
                )
                if str(row["agent_id"]) == str(agent_id)
            }
            assert replayed == {f"S{tag}/USD"}
        finally:
            await conn.rollback()
            await conn.close()

    asyncio.run(run())
