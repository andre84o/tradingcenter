"""Strategy Lab against PostgreSQL (migration 095): idempotent approval and
build, the append-only audit trail, discovery runs and the Capability
Center hand-off. Skipped without TEST_DATABASE_URL."""

import asyncio
import os
import random
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import psycopg
import pytest

from app.config import Settings
from app.services.research_repository import PostgresResearchRepository
from app.services.strategy_candidate_repository import PostgresStrategyCandidateRepository
from app.services.strategy_lab_proposals import (
    CapabilityCenterBridge,
    PostgresStrategyLabRepository,
    approve_and_build,
    build_proposal,
)
from tests.strategy_lab_fakes import stored_proposal

DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not set")
USER = {"id": "11111111-1111-4111-8111-111111111111", "email": "operator@example.com"}


def run(coro):
    return asyncio.run(coro)


def unique_proposal(**changes):
    # A fresh threshold makes every test's spec (and fingerprint) unique.
    low = round(random.uniform(50, 59), 2)
    changes.setdefault("entry_rules", [
        {"feature": "close_price", "operator": "gt", "compare_to": "ema_200"},
        {"feature": "rsi_14", "operator": "between", "value": [low, 70]},
    ])
    row = stored_proposal(**changes)
    return {k: row[k] for k in (
        "status", "spec_fingerprint", "logic_fingerprint", "spec_version", "spec", "name",
        "summary", "why", "risk_management", "symbols", "timeframes", "indicators",
        "market_conditions", "supporting_evidence", "contradicting_evidence", "similar_to",
        "revisit", "duplicate_of", "complexity", "required_capabilities",
        "evidence_fingerprint", "provider", "model", "priority",
    )}


def repositories():
    return (
        PostgresStrategyLabRepository(database_url=DATABASE_URL),
        PostgresStrategyCandidateRepository(database_url=DATABASE_URL),
    )


def test_insert_is_unique_per_spec_and_events_are_append_only():
    repo, _ = repositories()
    proposal = unique_proposal()
    row = run(repo.insert_proposal(proposal=proposal))
    assert row["status"] == "proposed"
    assert run(repo.insert_proposal(proposal=proposal)) is None
    events = run(repo.events(proposal_id=row["id"]))
    assert [e["event_type"] for e in events] == ["proposed"]
    with psycopg.connect(DATABASE_URL) as conn:
        with pytest.raises(psycopg.errors.RaiseException):
            conn.execute("update public.strategy_lab_proposal_events set actor = 'x' where proposal_id = %s",
                         (row["id"],))
    with psycopg.connect(DATABASE_URL) as conn:
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("update public.strategy_lab_proposals set status = 'ready_for_test', decided_at = now() "
                         "where id = %s", (row["id"],))


def test_concurrent_approvals_build_once_with_named_versioned_candidates():
    repo, candidates = repositories()
    row = run(repo.insert_proposal(proposal=unique_proposal(timeframes=[5, 15], symbols=["BTC/USD"])))

    async def both():
        return await asyncio.gather(*[
            approve_and_build(repository=PostgresStrategyLabRepository(database_url=DATABASE_URL),
                              candidate_repository=PostgresStrategyCandidateRepository(database_url=DATABASE_URL),
                              proposal_id=row["id"], user=USER)
            for _ in range(3)
        ], return_exceptions=True)

    results = run(both())
    assert not [r for r in results if isinstance(r, Exception)], results
    final = run(repo.get(proposal_id=row["id"]))
    assert final["status"] == "ready_for_test" and final["decided_by_email"] == USER["email"]
    events = [e["event_type"] for e in run(repo.events(proposal_id=row["id"]))]
    assert events.count("approved") == 1 and events.count("built") == 1
    built = final["build"]["candidates"]
    assert [b["spec_version"] for b in built] == ["v1-5m", "v1-15m"]
    with psycopg.connect(DATABASE_URL) as conn:
        rows = conn.execute(
            "select id, status, origin_type, strategy_number, full_name, evidence->>'origin' "
            "from public.strategy_candidates where lineage = %s order by created_at",
            (final["build"]["lineage"],),
        ).fetchall()
    assert len(rows) == 2
    assert all(r[1] == "draft" and r[2] == "manual" and r[3] > 0 and r[5] == "strategy_lab_ai" for r in rows)
    # Rebuilding is idempotent: the same candidates, no new rows.
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute("update public.strategy_lab_proposals set status = 'build_failed', "
                     "build_error = 'test' where id = %s", (row["id"],))
    rebuilt = run(build_proposal(repository=repo, candidate_repository=candidates,
                                 proposal_id=row["id"], actor="test"))
    assert [b["candidate_id"] for b in rebuilt["build"]["candidates"]] == [b["candidate_id"] for b in built]
    assert all(not b["candidate_created_now"] for b in rebuilt["build"]["candidates"])


def test_the_lab_runner_loads_the_built_candidate_from_the_database():
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "lab_runner_pg", Path(__file__).resolve().parents[1] / "scripts" / "run_strategy_lab_candidates.py")
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    repo, candidates = repositories()
    row = run(repo.insert_proposal(proposal=unique_proposal(symbols=["BTC/USD"])))
    built = run(approve_and_build(repository=repo, candidate_repository=candidates,
                                  proposal_id=row["id"], user=USER))
    item = built["build"]["candidates"][0]
    rows = run(runner._fetch(DATABASE_URL, built["build"]["lineage"], item["spec_version"]))
    loaded = runner.load_candidates(built["build"]["lineage"], item["spec_version"], fetch=lambda f, s: rows)
    assert str(loaded[0]["id"]) == item["candidate_id"]
    assert loaded[0]["fingerprint"] == item["fingerprint"]


def test_stale_builds_are_resumed():
    repo, candidates = repositories()
    row = run(repo.insert_proposal(proposal=unique_proposal()))
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute("update public.strategy_lab_proposals set status = 'building', decided_at = now(), "
                     "build_started_at = now() where id = %s", (row["id"],))
    assert row["id"] not in {r["id"] for r in run(repo.builds_to_resume())}
    untouched = run(build_proposal(repository=repo, candidate_repository=candidates,
                                   proposal_id=row["id"], actor="test"))
    assert untouched["status"] == "building"
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute("update public.strategy_lab_proposals set build_started_at = now() - interval '1 hour' "
                     "where id = %s", (row["id"],))
    assert row["id"] in {r["id"] for r in run(repo.builds_to_resume())}
    assert run(build_proposal(repository=repo, candidate_repository=candidates,
                              proposal_id=row["id"], actor="test"))["status"] == "ready_for_test"


def test_discovery_runs_are_single_flight_and_cost_is_counted():
    repo, _ = repositories()
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute("update public.strategy_lab_discovery_runs set status = 'failed', finished_at = now(), "
                     "error = 'test cleanup' where status = 'running'")
    first = run(repo.start_run(trigger="manual"))
    assert first is not None and run(repo.start_run(trigger="manual")) is None
    before = run(repo.ai_cost_today(purpose_prefix="strategy_lab:"))
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute("insert into public.ai_usage (provider, model, cost_usd, purpose) values "
                     "('deepseek', 'deepseek-flash', 0.0123, 'strategy_lab:discovery'), "
                     "('deepseek', 'deepseek-flash', 5, 'research:proposal')")
    assert run(repo.ai_cost_today(purpose_prefix="strategy_lab:")) - before == Decimal("0.0123")
    done = run(repo.finish_run(run_id=first["id"], status="completed", ai_calls=1,
                               lessons=[{"ref": "L1"}], estimated_cost_usd=Decimal("0.0123")))
    assert done["status"] == "completed" and done["finished_at"] is not None
    assert run(repo.last_completed_run())["id"] == first["id"]
    # A run that died is failed after the stale window, so the next can start.
    stale = run(repo.start_run(trigger="manual"))
    assert run(repo.start_run(trigger="manual", stale_after=timedelta(seconds=0))) is not None
    with psycopg.connect(DATABASE_URL) as conn:
        status = conn.execute("select status from public.strategy_lab_discovery_runs where id = %s",
                              (stale["id"],)).fetchone()[0]
        conn.execute("update public.strategy_lab_discovery_runs set status = 'failed', finished_at = now(), "
                     "error = 'test cleanup' where status = 'running'")
    assert status == "failed"


def test_a_missing_capability_is_recorded_in_the_capability_center():
    repo, candidates = repositories()
    name = f"keltner_squeeze_{uuid4().hex[:6]}"
    proposal = unique_proposal(
        entry_rules=[{"feature": name, "operator": "eq", "value": True},
                     {"feature": "rsi_14", "operator": "gt", "value": round(random.uniform(40, 60), 2)}],
        new_capabilities=[{"name": name, "description": "Bollinger inuti Keltner-kanalen", "why": "squeeze"}],
    )
    row = run(repo.insert_proposal(proposal=proposal))
    bridge = CapabilityCenterBridge(
        research_repository=PostgresResearchRepository(database_url=DATABASE_URL),
        candidate_repository=candidates,
        settings=Settings(_env_file=None, database_backend="postgres", database_url=DATABASE_URL),
    )
    result = run(approve_and_build(repository=repo, candidate_repository=candidates,
                                   proposal_id=row["id"], user=USER, capability_center=bridge))
    assert result["status"] == "awaiting_code_approval", result.get("build_error")
    analysis = result["capability_analysis"]
    assert analysis["missing"] == [name] and analysis["analysis"][0]["gap_code"]
    with psycopg.connect(DATABASE_URL) as conn:
        gaps = conn.execute(
            "select g.status, c.status from public.research_feature_gaps g "
            "join public.strategy_candidates c on c.id = g.candidate_id "
            "where g.normalized_feature_key = %s", (name,),
        ).fetchall()
        events = conn.execute(
            "select count(*) from public.research_capability_gap_events where normalized_feature_key = %s",
            (name,),
        ).fetchone()[0]
    assert gaps and gaps[0][1] == "needs_feature" and events >= 1


def test_concurrent_reservations_never_share_the_same_budget():
    repo, _ = repositories()
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute("update public.strategy_lab_discovery_runs set status = 'failed', finished_at = now(), "
                     "error = 'test cleanup' where status = 'running'")
    current = run(repo.start_run(trigger="manual"))
    used = run(repo.ai_budget_used_today(purpose_prefix="strategy_lab:"))
    amount = Decimal("0.01")
    limit = used + Decimal("0.035")  # room for three reservations, not four

    async def many():
        return await asyncio.gather(*(
            repo.reserve_ai_budget(run_id=current["id"], amount=amount, limit=limit,
                                   purpose_prefix="strategy_lab:")
            for _ in range(8)
        ))

    results = run(many())
    assert sum(1 for r in results if r["reserved"]) == 3
    assert run(repo.ai_budget_used_today(purpose_prefix="strategy_lab:")) == used + Decimal("0.03")
    # A completed call releases its hold; an unknown outcome keeps counting.
    run(repo.settle_ai_reservation(run_id=current["id"], amount=amount, unsettled=False))
    run(repo.settle_ai_reservation(run_id=current["id"], amount=amount, unsettled=True))
    assert run(repo.ai_budget_used_today(purpose_prefix="strategy_lab:")) == used + Decimal("0.02")
    # A run that ends or dies with an open hold keeps it as spent.
    done = run(repo.finish_run(run_id=current["id"], status="failed", error="test"))
    assert done["reserved_cost_usd"] == 0 and done["unsettled_cost_usd"] == Decimal("0.02")
    assert run(repo.ai_budget_used_today(purpose_prefix="strategy_lab:")) == used + Decimal("0.02")
    # A reservation for a run that is not running is refused.
    assert run(repo.reserve_ai_budget(run_id=current["id"], amount=amount, limit=limit + 1,
                                      purpose_prefix="strategy_lab:"))["reserved"] is False


def test_an_interrupted_run_keeps_its_reservation_as_spent():
    repo, _ = repositories()
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute("update public.strategy_lab_discovery_runs set status = 'failed', finished_at = now(), "
                     "error = 'test cleanup' where status = 'running'")
    current = run(repo.start_run(trigger="manual"))
    used = run(repo.ai_budget_used_today(purpose_prefix="strategy_lab:"))
    assert run(repo.reserve_ai_budget(run_id=current["id"], amount=Decimal("0.02"), limit=used + 1,
                                      purpose_prefix="strategy_lab:"))["reserved"]
    # The worker died; the next start fails the stale run.
    run(repo.start_run(trigger="manual", stale_after=timedelta(seconds=0)))
    with psycopg.connect(DATABASE_URL) as conn:
        reserved, unsettled = conn.execute(
            "select reserved_cost_usd, unsettled_cost_usd from public.strategy_lab_discovery_runs where id = %s",
            (current["id"],)).fetchone()
        conn.execute("update public.strategy_lab_discovery_runs set status = 'failed', finished_at = now(), "
                     "error = 'test cleanup' where status = 'running'")
    assert (reserved, unsettled) == (0, Decimal("0.02"))
