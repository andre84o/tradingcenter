"""S2: a trading agent's genome must be its strategy version.

docs/self-improving-system-plan.md, "S2. Stäng sidodörrarna"
(PAPER_STRATEGY_VERSION_REQUIRED). Only a BUY is held; exits pass.
"""
import asyncio
import os
from decimal import Decimal
from uuid import uuid4

import pytest

from app.domain.models import TradeAction
from app.services.agent_strategy import AgentSignal
from app.workers import colony

GENOME = {"strategy_type": "research_rule_spec_v1", "entry": {"rsi_below": 30}}


def agent(**overrides):
    return {
        "strategy_version_id": "11111111-1111-1111-1111-111111111111",
        "strategy_version_config_snapshot": dict(GENOME),
        "genome": dict(GENOME),
        **overrides,
    }


def signal(action=TradeAction.BUY):
    return AgentSignal(
        action=action, confidence=Decimal("0.8"), score=Decimal("0.6"),
        rationale="entry", snapshot={"strategy_type": "research_rule_spec_v1"},
    )


def gate(agent_row, action=TradeAction.BUY, enabled=True, autonomous=False):
    return colony._apply_strategy_version_gate(
        agent=agent_row, signal=signal(action), enabled=enabled,
        autonomous_trader=autonomous,
    )


def test_bound_agent_buys():
    result = gate(agent())
    assert result.action == TradeAction.BUY
    assert result.snapshot["strategy_version_binding"]["bound"] is True


@pytest.mark.parametrize(
    "overrides, reason",
    [
        ({"strategy_version_id": None}, "strategy_version_missing"),
        ({"strategy_version_config_snapshot": None}, "strategy_version_snapshot_unavailable"),
        ({"genome": {**GENOME, "entry": {"rsi_below": 25}}}, "genome_differs_from_strategy_version"),
    ],
)
def test_unbound_agent_buy_is_held(overrides, reason):
    result = gate(agent(**overrides))
    assert result.action == TradeAction.HOLD
    assert result.snapshot["paper_entry_allowed"] is False
    assert result.snapshot["strategy_version_binding"]["reason"] == reason
    assert f"strategy_version_gate={reason}" in result.rationale


def test_flag_off_records_but_never_holds():
    result = gate(agent(strategy_version_id=None), enabled=False)
    assert result.action == TradeAction.BUY
    binding = result.snapshot["strategy_version_binding"]
    assert binding["enforced"] is False and binding["reason"] == "strategy_version_missing"


@pytest.mark.parametrize("action", [TradeAction.SELL, TradeAction.HOLD])
def test_exits_and_holds_are_never_touched(action):
    result = gate(agent(strategy_version_id=None), action=action)
    assert result.action == action and "strategy_version_binding" not in result.snapshot


def test_autonomous_trader_is_exempt():
    result = gate(agent(strategy_version_id=None), autonomous=True)
    assert result.action == TradeAction.BUY


def test_key_order_does_not_matter():
    reordered = {"entry": {"rsi_below": 30}, "strategy_type": "research_rule_spec_v1"}
    assert colony.strategy_version_binding_refusal(agent(genome=reordered)) is None


def test_flag_defaults_off():
    from app.config import Settings

    assert Settings(_env_file=None).paper_strategy_version_required is False


DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_postgres_active_agents_carry_the_version_snapshot():
    import psycopg
    from psycopg.types.json import Jsonb

    from app.services.postgres_repositories import PostgresColonyRepository

    async def scenario():
        async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """insert into public.strategy_versions
                           (lineage, version, strategy_type, config_snapshot)
                       values (%s, 'v1', 'research_rule_spec_v1', %s) returning id""",
                    (f"binding-test-{uuid4().hex[:8]}", Jsonb(GENOME)),
                )
                (version_id,) = await cur.fetchone()
                ids = []
                for genome, version in ((GENOME, version_id), (GENOME, None)):
                    await cur.execute(
                        """insert into public.agents (lineage, model_provider, model_name,
                               birth_capital_usd, gross_equity_usd, net_equity_usd,
                               peak_net_equity_usd, status, genome, execution_mode,
                               trading_style, max_holding_minutes, strategy_version_id)
                           values ('binding-test', 'shared-ai', 'intelligence-v1', 1000, 1000,
                                   1000, 1000, 'active', %s, 'paper', 'day', 1080, %s)
                           returning id""",
                        (Jsonb(genome), version),
                    )
                    ids.append(str((await cur.fetchone())[0]))
            await conn.commit()
        rows = await PostgresColonyRepository(database_url=DATABASE_URL).get_active_agents()
        return {str(row["id"]): row for row in rows if str(row["id"]) in ids}, ids

    rows, (bound_id, unbound_id) = asyncio.run(scenario())
    assert rows[bound_id]["strategy_version_config_snapshot"] == GENOME
    assert colony.strategy_version_binding_refusal(rows[bound_id]) is None
    assert rows[unbound_id]["strategy_version_config_snapshot"] is None
    assert colony.strategy_version_binding_refusal(rows[unbound_id]) == "strategy_version_missing"
