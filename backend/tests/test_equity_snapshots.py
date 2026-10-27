"""S1-lite: append-only, hash-chained equity snapshots (migration 116).

docs/self-improving-system-plan.md, "S1. Oföränderlig mätning". Every
agent (every status) and every usable benchmark price gets one row per
whole UTC hour; the database computes the hash chain and refuses UPDATE,
DELETE and TRUNCATE; a stale or missing benchmark price is refused, never
guessed; a rerun in the same hour writes nothing.
"""
import asyncio
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest

from app.services import equity_snapshots as snapshots

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import snapshot_equity as script  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
MIGRATION = Path("postgres/migrations/116_equity_snapshots.sql")
NOW = datetime(2026, 10, 27, 14, 5, 12, tzinfo=timezone.utc)
AGENT = {
    "id": "00000000-0000-0000-0000-0000000000a1", "agent_number": 4,
    "lineage": "balanced-day", "status": "paused", "execution_role": "operator",
    "strategy_version_id": None, "genome": {"strategy_type": "research_rule_spec_v1", "b": 1, "a": 2},
    "birth_capital_usd": "1000", "gross_equity_usd": "990.5", "net_equity_usd": "990.5",
    "peak_net_equity_usd": "1010", "updated_at": NOW - timedelta(minutes=1),
    "cash_balance_usd": "990.5", "reserved_margin_usd": "0", "insolvency_deficit_usd": "0",
    "realized_pnl_usd": "-9.5", "cumulative_exchange_fee_usd": "1.2",
    "cumulative_slippage_cost_usd": "0.3", "cumulative_funding_fee_usd": "0",
    "cumulative_ai_cost_usd": "4", "open_positions": 0,
}


def reference(age=timedelta(seconds=30), last="70000"):
    return {"last_price": last, "bid_price": "69999", "ask_price": "70001",
            "observed_at": NOW - age, "source": "kraken_ws_v2"}


# Pure parts ----------------------------------------------------------------------

def test_captured_hour_is_the_whole_utc_hour():
    assert snapshots.captured_hour(NOW) == datetime(2026, 10, 27, 14, tzinfo=timezone.utc)
    with pytest.raises(ValueError):
        snapshots.captured_hour(NOW.replace(tzinfo=None))


def test_genome_fingerprint_ignores_key_order_and_sees_values():
    a = snapshots.genome_fingerprint({"a": 1, "b": {"y": 2, "x": 1}})
    assert a == snapshots.genome_fingerprint({"b": {"x": 1, "y": 2}, "a": 1})
    assert a == snapshots.genome_fingerprint(json.dumps({"a": 1, "b": {"x": 1, "y": 2}}))
    assert a != snapshots.genome_fingerprint({"a": 2, "b": {"x": 1, "y": 2}})
    assert len(a) == 64


def test_agent_row_copies_what_the_system_stored():
    run_id = uuid4()
    row = snapshots.agent_row(AGENT, run_id=run_id, captured_at=NOW)
    assert row["subject_kind"] == "agent" and row["subject_key"] == AGENT["id"]
    assert row["agent_status"] == "paused" and row["execution_role"] == "operator"
    assert row["net_equity_usd"] == Decimal("990.5") and row["birth_capital_usd"] == Decimal("1000")
    assert row["strategy_type"] == "research_rule_spec_v1"
    assert row["equity_source_updated_at"] == AGENT["updated_at"]
    assert row["currency"] == "USD"


def test_benchmark_price_is_refused_when_missing_or_stale():
    assert snapshots.benchmark_refusal(reference(), now=NOW) is None
    assert snapshots.benchmark_refusal(None, now=NOW) == "price_missing"
    assert snapshots.benchmark_refusal(reference(last="0"), now=NOW) == "price_missing"
    assert snapshots.benchmark_refusal(reference(age=timedelta(minutes=16)), now=NOW) == "price_stale"
    stale_free = dict(reference(), observed_at=None)
    assert snapshots.benchmark_refusal(stale_free, now=NOW) == "price_time_missing"


class FakeRepository:
    def __init__(self):
        self.rows = []

    async def insert_snapshots(self, rows):
        self.rows.extend(rows)
        return len(rows)


def _run(apply=True, references=None):
    references = references or {"BTC/USD": reference(), "ETH/USD": reference(last="2500")}
    repository = FakeRepository()

    async def latest(symbol):
        value = references.get(symbol)
        if isinstance(value, Exception):
            raise value
        return value

    report = asyncio.run(snapshots.run_snapshot(
        agents=[AGENT], latest_reference=latest, repository=repository,
        venue="kraken", now=NOW, apply=apply,
    ))
    return report, repository


def test_one_run_writes_every_agent_and_both_benchmarks():
    report, repository = _run()
    assert report["ok"] is True and report["agents"] == 1 and report["benchmarks"] == 2
    assert report["inserted"] == 3 and report["captured_at"] == "2026-10-27T14:00:00+00:00"
    keys = {row["subject_key"] for row in repository.rows}
    assert keys == {AGENT["id"], "kraken:BTC/USD", "kraken:ETH/USD"}
    assert len({row["snapshot_run_id"] for row in repository.rows}) == 1


def test_dry_run_writes_nothing():
    report, repository = _run(apply=False)
    assert report["inserted"] == 0 and repository.rows == []


def test_a_refused_benchmark_never_blocks_the_agent_rows():
    report, repository = _run(references={
        "BTC/USD": reference(age=timedelta(hours=2)),
        "ETH/USD": RuntimeError("no row"),
    })
    assert report["ok"] is False
    assert {r["reason"] for r in report["refused_benchmarks"]} == {"price_stale", "price_unavailable:RuntimeError"}
    assert [row["subject_kind"] for row in repository.rows] == ["agent"]


def test_module_writes_no_sql_and_imports_no_trading_code():
    import ast

    source = Path(snapshots.__file__).read_text()
    for forbidden in ("insert into", "update public", "delete from"):
        assert forbidden not in source.lower()
    imported = {
        node.module for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.ImportFrom) and node.module
    }
    assert not any(name.startswith("app.") for name in imported)


# Migration and deployment ---------------------------------------------------------

def test_migration_116_is_additive_and_chains_in_the_database():
    sql = MIGRATION.read_text()
    manifest = Path("postgres/migrations/manifest.txt").read_text().split()
    assert manifest.index("116_equity_snapshots.sql") == manifest.index("115_paper_research_partial_exit.sql") + 1
    lowered = sql.lower()
    assert "create table if not exists public.equity_snapshots" in lowered
    for forbidden in ("alter table public.", "drop table", "update public.", "delete from"):
        assert forbidden not in lowered, forbidden
    assert "before insert on public.equity_snapshots" in lowered
    assert "before update or delete on public.equity_snapshots" in lowered
    assert "before truncate on public.equity_snapshots" in lowered
    assert "new.row_hash := encode(" in lowered and "sha256(" in lowered
    assert "new.captured_at <= previous.captured_at" in lowered


def test_units_run_hourly_and_bootstrap_never_enables_them():
    service = (ROOT / "deploy/systemd/tradingcenter-equity-snapshot.service").read_text()
    timer = (ROOT / "deploy/systemd/tradingcenter-equity-snapshot.timer").read_text()
    assert "Type=oneshot" in service and "scripts/snapshot_equity.py --apply" in service
    assert "OnCalendar=*-*-* *:05:00" in timer and "Persistent=true" in timer
    bootstrap = (ROOT / "deploy/bootstrap-vps.sh").read_text()
    assert "tradingcenter-equity-snapshot.timer" in bootstrap
    assert "enabled_services+=(tradingcenter-equity-snapshot" not in bootstrap
    setup = (ROOT / "deploy/setup-equity-snapshot.sh").read_text()
    assert 'ROOT="/opt/tradingcenter/releases/$SHA"' in setup
    assert "/opt/tradingcenter/app/deploy" not in setup
    assert 'systemctl enable --now "$UNIT.timer"' in setup
    body = setup.split("set -euo pipefail", 1)[1]
    for forbidden in ("apply-postgres-migrations", "tc-env-set", "/etc/tradingcenter/.env"):
        assert forbidden not in body, forbidden


def test_script_modes_are_exclusive():
    assert script.parser().parse_args([]).apply is False
    assert script.parser().parse_args(["--verify"]).verify is True
    with pytest.raises(SystemExit):
        script.parser().parse_args(["--apply", "--verify"])


# PostgreSQL -----------------------------------------------------------------------

DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_postgres_chain_rerun_append_only_and_tamper_detection():
    import psycopg
    from psycopg.types.json import Jsonb

    from app.services.postgres_repositories import (
        PostgresColonyRepository,
        PostgresEquitySnapshotRepository,
    )

    repository = PostgresEquitySnapshotRepository(database_url=DATABASE_URL)
    colony = PostgresColonyRepository(database_url=DATABASE_URL)
    venue = f"test{uuid4().hex[:8]}"

    # Ten minutes into the current hour, so the rerun one minute later stays
    # in the same hour, and the prices are observed relative to it, not to
    # the wall clock, so the run an hour later always finds them stale.
    now = snapshots.captured_hour(datetime.now(timezone.utc)) + timedelta(minutes=10)

    async def scenario():
        async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    insert into public.agents (lineage, model_provider, model_name, birth_capital_usd,
                        gross_equity_usd, net_equity_usd, peak_net_equity_usd, status, genome,
                        execution_mode, trading_style, max_holding_minutes)
                    values ('snapshot-test', 'shared-ai', 'intelligence-v1', 1000, 990, 990, 1000,
                            'paused', %s, 'paper', 'day', 1080)
                    returning id
                    """,
                    (Jsonb({"strategy_type": "weighted_signal_v1"}),),
                )
                (agent_id,) = await cur.fetchone()
                await cur.execute(
                    "insert into public.paper_accounts (agent_id, cash_balance_usd) values (%s, 990)",
                    (agent_id,),
                )
                for symbol, price in (("BTC/USD", "70000"), ("ETH/USD", "2500")):
                    await cur.execute(
                        """insert into public.market_snapshots (exchange, symbol, last_price, bid_price,
                               ask_price, vwap_24h, low_24h, high_24h, open_24h, source, observed_at)
                           values (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'pytest', %s)""",
                        (venue, symbol, *([price] * 7), now - timedelta(minutes=1)),
                    )
            await conn.commit()

        async def latest(symbol):
            return await colony.get_latest_market_reference(exchange=venue, symbol=symbol)

        runs = []
        for at in (now, now + timedelta(minutes=1)):
            runs.append(await snapshots.run_snapshot(
                agents=await repository.snapshot_agents(), latest_reference=latest,
                repository=repository, venue=venue, now=at, apply=True,
            ))
        later = await snapshots.run_snapshot(
            agents=await repository.snapshot_agents(), latest_reference=latest,
            repository=repository, venue=venue, now=now + timedelta(hours=1), apply=True,
        )
        return str(agent_id), runs, later

    agent_id, (first, rerun), later = asyncio.run(scenario())
    assert first["ok"] and first["benchmarks"] == 2 and first["inserted"] >= 3
    assert rerun["inserted"] == 0
    # An hour later the only market price is an hour old: the benchmarks
    # are refused, the agent rows are still written.
    assert later["ok"] is False and later["benchmarks"] == 0 and later["inserted"] >= 1
    chains = {
        (c["subject_kind"], c["subject_key"]): c
        for c in asyncio.run(repository.chain_status())
    }
    mine = chains[("agent", agent_id)]
    assert mine["rows"] == 2 and mine["broken"] == 0
    assert chains[("benchmark", f"{venue}:BTC/USD")]["rows"] == 1
    assert chains[("benchmark", f"{venue}:BTC/USD")]["broken"] == 0

    async def tamper():
        async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
            async with conn.cursor() as cur:
                for statement in (
                    "update public.equity_snapshots set net_equity_usd = 5000 where agent_id = %s",
                    "delete from public.equity_snapshots where agent_id = %s",
                ):
                    with pytest.raises(psycopg.errors.RaiseException):
                        await cur.execute(statement, (agent_id,))
                    await conn.rollback()
                # Only an owner who disables the trigger can rewrite a row;
                # the chain then shows it.
                await cur.execute(
                    "alter table public.equity_snapshots disable trigger equity_snapshots_no_update_delete")
                await cur.execute(
                    "update public.equity_snapshots set net_equity_usd = 5000 where agent_id = %s "
                    "and id = (select min(id) from public.equity_snapshots where agent_id = %s)",
                    (agent_id, agent_id),
                )
                await cur.execute(
                    "alter table public.equity_snapshots enable trigger equity_snapshots_no_update_delete")
            await conn.commit()

    asyncio.run(tamper())
    after = {
        (c["subject_kind"], c["subject_key"]): c
        for c in asyncio.run(repository.chain_status())
    }
    assert after[("agent", agent_id)]["broken"] == 1
    report = asyncio.run(script.verify(repository))
    assert report["broken"] >= 1
