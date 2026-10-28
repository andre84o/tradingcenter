"""S4 step C: PAPER probation against the strategy contract.

Owner decision 2026-10-28 (docs/architecture.md, "PAPER probation against
the strategy contract"): after 90 days on a validated version, a trailing
90-day loss deeper than the worst validated window, or under 70 % of the
contract's trades, fails the strategy in PAPER like a risk class breach.
"""
import asyncio
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

import app.workers.colony as colony
from app.services.strategy_probation import (
    PROBATION_POLICY_VERSION,
    evaluate_probation,
)

NOW = datetime(2027, 3, 1, tzinfo=timezone.utc)
CONTRACT = {
    "contract_version": "strategy-contract-v1",
    "expected_trades_per_day": "0.1",  # 9 trades in 90 days
    "worst_window_return_pct": "-6",
}


def judge(**overrides):
    values = dict(
        contract=CONTRACT,
        version_started_at=NOW - timedelta(days=120),
        now=NOW,
        net_equity_usd="1000",
        net_equity_window_start_usd="1000",
        closed_trades_in_window=9,
    )
    values.update(overrides)
    return evaluate_probation(**values)


def test_no_contract_or_start_is_not_judged():
    assert judge(contract=None)["status"] == "not_applicable"
    assert judge(version_started_at=None)["status"] == "not_applicable"


def test_first_ninety_days_are_probation_only():
    result = judge(version_started_at=NOW - timedelta(days=89), net_equity_usd="500")
    assert result["status"] == "in_probation"


def test_missing_equity_ninety_days_back_is_no_evidence():
    assert judge(net_equity_window_start_usd=None)["status"] == "no_evidence"


def test_a_quiet_or_ordinary_quarter_keeps_the_contract():
    assert judge(net_equity_usd="980")["status"] == "kept"  # -2 %, validation saw -6 %
    assert judge(net_equity_usd="1100")["status"] == "kept"


def test_a_loss_deeper_than_any_validated_window_breaches():
    result = judge(net_equity_usd="930")  # -7 %
    assert result["status"] == "breached"
    assert result["reasons"] == ["contract_breach_loss"]


def test_a_positive_worst_window_still_needs_an_actual_loss():
    contract = {**CONTRACT, "worst_window_return_pct": "2"}
    assert judge(contract=contract, net_equity_usd="1005")["status"] == "kept"
    assert judge(contract=contract, net_equity_usd="999")["reasons"] == ["contract_breach_loss"]


def test_trading_far_below_the_contract_breaches_but_rare_strategies_do_not():
    assert judge(closed_trades_in_window=6)["reasons"] == ["contract_breach_inactive"]
    assert judge(closed_trades_in_window=7)["status"] == "kept"  # 70 % of 9 = 6.3
    rare = {**CONTRACT, "expected_trades_per_day": "0.04"}  # 3.6 per 90 days
    assert judge(contract=rare, closed_trades_in_window=0)["status"] == "kept"


class FakeRepository:
    def __init__(self, inputs):
        self.inputs = inputs
        self.paused = []
        self.verdicts = []

    async def get_strategy_probation_inputs(self, *, agent_id, strategy_version_id, window_start):
        return self.inputs

    async def get_open_positions(self, agent_id):
        return []

    async def refresh_agent_equity(self, *, agent, exchange):
        return None

    async def record_strategy_paper_verdict(self, **values):
        self.verdicts.append(values)
        return values

    async def pause_agent_for_risk_class(self, **values):
        self.paused.append(values)


def run(repository, agents, enabled=True):
    settings = SimpleNamespace(paper_strategy_probation_enabled=enabled)
    return asyncio.run(colony._process_strategy_probation(
        repository=repository, agents=agents, exchange="kraken", settings=settings,
    ))


def inputs(**overrides):
    values = {
        "contract": CONTRACT,
        "version_started_at": datetime.now(timezone.utc) - timedelta(days=100),
        "net_equity_window_start_usd": Decimal("1000"),
        "window_start_snapshot_at": None,
        "closed_trades_in_window": 9,
    }
    values.update(overrides)
    return values


def agent(**overrides):
    values = {"id": str(uuid4()), "lineage": "x", "net_equity_usd": "900",
              "strategy_version_id": str(uuid4()), "execution_role": "operator"}
    values.update(overrides)
    return values


def test_colony_fails_a_breaching_strategy_like_a_risk_class_failure():
    repository = FakeRepository(inputs())
    breaching = agent()
    assert run(repository, [breaching]) == []
    assert repository.verdicts[0]["verdict"] == "failed_in_paper"
    assert repository.verdicts[0]["policy_version"] == PROBATION_POLICY_VERSION
    assert repository.paused[0]["reason"] == "contract_breach_loss"
    assert repository.paused[0]["policy_version"].startswith("strategy-probation-")


def test_colony_leaves_kept_champion_agent1_and_flag_off_alone():
    repository = FakeRepository(inputs())
    kept = agent(net_equity_usd="1000")
    champion = agent(execution_role="champion")
    agent1 = agent(genome={"strategy_type": "autonomous_trader_v1"})
    assert run(repository, [kept, champion, agent1]) == [kept, champion, agent1]
    assert run(repository, [agent()], enabled=False) != []
    assert repository.verdicts == [] and repository.paused == []


def test_replacement_picks_up_a_probation_pause():
    from app.services import autonomous_replacement as ar

    assert any(PROBATION_POLICY_VERSION.startswith(prefix) for prefix in ar.PAUSE_POLICY_PREFIXES)


def test_flag_requires_risk_classes():
    from app.config import Settings

    assert Settings(_env_file=None).paper_strategy_probation_enabled is False
    with pytest.raises(ValueError, match="PAPER_RISK_CLASSES_ENABLED"):
        Settings(_env_file=None, paper_strategy_probation_enabled=True)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_postgres_contract_falls_back_to_the_validated_candidate():
    import psycopg
    from psycopg.rows import dict_row
    from psycopg.types.json import Jsonb

    from app.services.strategy_contract import ensure_strategy_contract
    from tests.test_shadow_ledger_gate import summary

    async def scenario():
        async with await psycopg.AsyncConnection.connect(DATABASE_URL, row_factory=dict_row) as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    insert into public.strategy_candidates
                      (origin_type, title, strategy_type, lineage, hypothesis,
                       genome, evidence, status, validation_summary)
                    values ('manual', 'probation test', 'research_rule_spec_v1', %s,
                            '{}'::jsonb, %s, '{}'::jsonb, 'validated', %s)
                    returning id
                    """,
                    (f"ci-probation-{uuid4().hex[:8]}", Jsonb({"lineage": "ci"}), Jsonb(summary())),
                )
                candidate = await cur.fetchone()
                await cur.execute(
                    """
                    insert into public.strategy_versions
                      (lineage, version, strategy_type, source_candidate_id, config_snapshot, provenance)
                    values (%s, 'operator-candidate', 'research_rule_spec_v1', %s, %s, %s)
                    returning id
                    """,
                    (f"ci-probation-{uuid4().hex[:8]}", candidate["id"], Jsonb({"lineage": "ci"}),
                     Jsonb({"source": "operator-strategy-assignment-v1"})),
                )
                version = await cur.fetchone()
                contract = await ensure_strategy_contract(cur, version["id"])
            await conn.commit()
        return contract

    contract = asyncio.run(scenario())
    assert contract["source"] == "strategy_candidates.validation_summary"
    assert Decimal(contract["expected_trades_per_day"]) > 0
