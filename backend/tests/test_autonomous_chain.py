"""The self-running chain (owner decision 2026-10-27).

Discovery -> test -> full validation -> Challenger without a person:
the autopilot queues the full validation itself and frees discovery of
stale thesis-less proposals; the paper-shadow worker promotes a validated
candidate with a system decision that the Promotion Gate honours exactly
like the operator's. Every refusal and gate is the unchanged one.
"""
import asyncio
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest

from app.config import Settings
from app.services import strategy_lab_autopilot as autopilot
from app.services.promotion_gate import _evidence_policy_substitute
from app.services.research_queue import Queue
from tests.strategy_lab_fakes import ChainLabRepository, FakeCandidateRepository, thesis_proposal

NOW = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)
SUBSTITUTE = {"kind": "paper_shadow_and_promotion_gate", "policy_version": "x",
              "applies_only_without_evaluation": True}


def run(coro):
    return asyncio.run(coro)


# Promotion Gate ---------------------------------------------------------------

def test_gate_honours_the_system_decision_like_the_operators():
    operator = _evidence_policy_substitute(
        source_kind="manual",
        challenger_provenance={"evidence_policy_substitute": SUBSTITUTE,
                               "operator_decision": {"operator_approved": True, "operator_id": "andre",
                                                     "decided_at": "t"}},
    )
    system = _evidence_policy_substitute(
        source_kind="manual",
        challenger_provenance={"evidence_policy_substitute": SUBSTITUTE,
                               "system_decision": {"system_approved": True, "actor": "system:autonomous-chain",
                                                   "decided_at": "t"}},
    )
    assert operator["operator_id"] == "andre"
    assert system["operator_id"] == "system:autonomous-chain"
    assert _evidence_policy_substitute(
        source_kind="manual",
        challenger_provenance={"evidence_policy_substitute": SUBSTITUTE,
                               "system_decision": {"system_approved": False}},
    ) is None
    assert _evidence_policy_substitute(
        source_kind="strategy_candidate",
        challenger_provenance={"evidence_policy_substitute": SUBSTITUTE,
                               "system_decision": {"system_approved": True}},
    ) is None


# Autopilot step 0 --------------------------------------------------------------

def test_stale_thesis_less_proposals_are_rejected_and_fresh_or_thesis_ones_kept():
    from tests.strategy_lab_fakes import stored_proposal

    stale = stored_proposal()
    stale.update(status="proposed", thesis=None, created_at=NOW - timedelta(days=8))
    fresh = stored_proposal()
    fresh.update(id=uuid4(), status="proposed", thesis=None, created_at=NOW - timedelta(days=2))
    with_thesis = thesis_proposal()
    with_thesis.update(id=uuid4(), created_at=NOW - timedelta(days=30))
    repo = ChainLabRepository([stale, fresh, with_thesis])
    out = run(autopilot.reject_stale_proposals(repository=repo, rows=run(repo.list(limit=50)), now=NOW))
    assert [o["status"] for o in out] == ["rejected"]
    statuses = {str(r["id"]): r["status"] for r in run(repo.list(limit=50))}
    assert statuses[str(stale["id"])] == "rejected"
    assert statuses[str(fresh["id"])] == "proposed"
    assert statuses[str(with_thesis["id"])] == "proposed"


# Autopilot step 5 --------------------------------------------------------------

def test_full_validation_is_queued_once_when_nothing_refuses_it(tmp_path, monkeypatch):
    from app.services import full_candidate_validation as fcv

    candidate_id = str(uuid4())
    row = thesis_proposal()
    row.update(status="ready_for_test", build={"candidates": [{"candidate_id": candidate_id}]})
    repo = ChainLabRepository([row])
    candidates = FakeCandidateRepository()
    candidates.rows[candidate_id] = {
        "id": candidate_id, "status": "draft", "origin_type": "manual",
        "strategy_type": "research_rule_spec_v1", "genome": {"strategy_type": "research_rule_spec_v1"},
    }
    batches = [{"symbol": "BTC/USD", "strategy_family": "lab-x", "spec_version": "v1", "batch_id": "b1",
                "generation": 0, "parameter_overrides": None},
               {"symbol": "ETH/USD", "strategy_family": "lab-x", "spec_version": "v1", "batch_id": "b2",
                "generation": 0, "parameter_overrides": None}]
    monkeypatch.setattr(fcv, "candidate_batches", lambda summaries, cid: batches)
    seen = []

    def refusals(**kwargs):
        seen.append(kwargs)
        return [] if not kwargs["entries"] else ["full_validation_already_queued"]

    monkeypatch.setattr(fcv, "full_validation_refusals", refusals)
    monkeypatch.setattr(fcv, "paper_compatibility_of", lambda c: (True, []))
    queue = Queue(tmp_path / "queue.json")
    cfg = Settings(_env_file=None, strategy_lab_autopilot_enabled=True)

    first = run(autopilot.queue_full_validations(
        queue=queue, repository=repo, candidate_repository=candidates, rows=run(repo.list(limit=50)),
        settings=cfg, max_pending=4))
    assert [o["status"] for o in first] == ["queued"]
    entry = queue.load()["entries"][0]
    assert entry["kind"] == "candidate_validation" and entry["requested_by"] == autopilot.ACTOR
    assert entry["candidate_id"] == candidate_id and entry["symbols"] == ["BTC/USD", "ETH/USD"]
    assert entry["validation_context"]["holdout_independent"] is False
    events = run(repo.events_of_type(event_type=autopilot.FULL_VALIDATION_EVENT))
    assert len(events) == 1 and events[0]["detail"]["entry_id"] == entry["id"]
    # The same refusals the API uses saw the candidate and the batches.
    assert seen[0]["candidate"]["id"] == candidate_id and seen[0]["batches"] == batches

    again = run(autopilot.queue_full_validations(
        queue=queue, repository=repo, candidate_repository=candidates, rows=run(repo.list(limit=50)),
        settings=cfg, max_pending=4))
    assert again == [] and len(queue.load()["entries"]) == 1


def test_the_pending_cap_defers_a_full_validation(tmp_path, monkeypatch):
    from app.services import full_candidate_validation as fcv

    candidate_id = str(uuid4())
    row = thesis_proposal()
    row.update(status="ready_for_test", build={"candidates": [{"candidate_id": candidate_id}]})
    candidates = FakeCandidateRepository()
    candidates.rows[candidate_id] = {"id": candidate_id, "status": "draft", "origin_type": "manual",
                                     "strategy_type": "research_rule_spec_v1", "genome": {"a": 1}}
    monkeypatch.setattr(fcv, "candidate_batches", lambda summaries, cid: [
        {"symbol": "BTC/USD", "strategy_family": "f", "spec_version": "v1", "batch_id": "b"}])
    monkeypatch.setattr(fcv, "full_validation_refusals", lambda **kwargs: [])
    monkeypatch.setattr(fcv, "paper_compatibility_of", lambda c: (True, []))
    out = run(autopilot.queue_full_validations(
        queue=Queue(tmp_path / "queue.json"), repository=ChainLabRepository([row]),
        candidate_repository=candidates, rows=[row],
        settings=Settings(_env_file=None, strategy_lab_autopilot_enabled=True), max_pending=0))
    assert out == [{"candidate_id": candidate_id, "status": "deferred", "reason": "pending_test_cap"}]


def test_autopilot_still_imports_no_paper_code():
    import inspect

    source = inspect.getsource(autopilot).lower()
    assert "import paper_" not in source and "public.paper_" not in source


# Flag ----------------------------------------------------------------------------

def test_promotion_flag_defaults_off_and_the_worker_does_nothing_without_it():
    from app.workers.paper_shadow import promote_validated_candidates

    cfg = Settings(_env_file=None)
    assert cfg.autonomous_challenger_promotion_enabled is False
    assert cfg.autonomous_challenger_max_per_cycle == 1
    assert run(promote_validated_candidates(cfg)) == []


# PostgreSQL ---------------------------------------------------------------------

DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_postgres_system_promotion_creates_a_challenger_and_never_a_failed_strategy():
    import psycopg
    from psycopg.types.json import Jsonb

    from app.services.operator_manual_challenger import (
        AUTONOMOUS_PROMOTION_VERSION,
        OperatorManualChallengerError,
        PostgresOperatorManualChallengerService,
        SYSTEM_ACTOR,
    )
    from tests.test_operator_manual_challenger import _candidate, _insert, _trend_v3_genome

    service = PostgresOperatorManualChallengerService(database_url=DATABASE_URL)

    async def scenario():
        lineage = f"ci-auto-{uuid4().hex[:8]}"
        candidate = _candidate(lineage=lineage, genome={**_trend_v3_genome(), "lineage": lineage})
        await _insert(candidate)
        promotable = await service.list_promotable_candidates(limit=50)
        assert candidate["id"] in {str(c["id"]) for c in promotable}
        result = await service.promote_autonomously(candidate_id=candidate["id"], now=NOW)
        again = await service.promote_autonomously(candidate_id=candidate["id"], now=NOW)
        after = await service.list_promotable_candidates(limit=50)

        # A second validated candidate whose strategy failed in PAPER.
        failed_lineage = f"ci-failed-{uuid4().hex[:8]}"
        failed = _candidate(lineage=failed_lineage, genome={**_trend_v3_genome(), "lineage": failed_lineage})
        await _insert(failed)
        async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """insert into public.agents (lineage, model_provider, model_name, birth_capital_usd,
                           gross_equity_usd, net_equity_usd, peak_net_equity_usd, status, genome,
                           execution_mode, trading_style, max_holding_minutes)
                       values ('auto-chain-test', 'shared-ai', 'intelligence-v1', 100, 100, 100, 100,
                               'paused', %s, 'paper', 'day', 1080) returning id""",
                    (Jsonb({"strategy_type": "research_rule_spec_v1"}),),
                )
                (agent_id,) = await cur.fetchone()
                await cur.execute(
                    """insert into public.strategy_versions (lineage, version, strategy_type,
                           source_candidate_id, config_snapshot)
                       values (%s, 'old', 'research_rule_spec_v1', %s, %s) returning id""",
                    (failed_lineage + "-old", failed["id"], Jsonb(failed["genome"])),
                )
                (old_version,) = await cur.fetchone()
                await cur.execute(
                    """insert into public.strategy_paper_verdicts
                           (strategy_version_id, candidate_id, agent_id, verdict, policy_version, evidence)
                       values (%s, %s, %s, 'failed_in_paper', 'risk-class-policy-v2', '{}')""",
                    (old_version, failed["id"], agent_id),
                )
            await conn.commit()
        listed = {str(c["id"]) for c in await service.list_promotable_candidates(limit=50)}
        try:
            await service.promote_autonomously(candidate_id=failed["id"], now=NOW)
            refused = None
        except OperatorManualChallengerError as exc:
            refused = str(exc)
        async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "select c.source_kind, c.provenance, sc.status from public.challengers c"
                    " join public.strategy_candidates sc on sc.id = c.source_candidate_id"
                    " where c.id = %s", (result["challenger_id"],))
                challenger = await cur.fetchone()
                await cur.execute(
                    "select event_type, source_ref from public.challenger_events where challenger_id = %s"
                    " order by created_at", (result["challenger_id"],))
                events = await cur.fetchall()
        return candidate, result, again, after, failed, listed, refused, challenger, events

    candidate, result, again, after, failed, listed, refused, challenger, events = run(scenario())
    assert result["created"] is True and result["system_decision"]["actor"] == SYSTEM_ACTOR
    assert result["system_decision"]["policy_version"] == AUTONOMOUS_PROMOTION_VERSION
    assert result["system_decision"]["validation_fingerprint_sha256"]
    assert again["created"] is False and again["challenger_id"] == result["challenger_id"]
    assert candidate["id"] not in {str(c["id"]) for c in after}
    source_kind, provenance, status = challenger
    assert source_kind == "manual" and status == "challenger"
    assert provenance["decision_actor"] == SYSTEM_ACTOR and "operator_decision" not in provenance
    assert provenance["evidence_policy_substitute"]["kind"] == "paper_shadow_and_promotion_gate"
    assert [e[0] for e in events] == ["created", "validation_passed", "marked_eligible"]
    assert events[0][1]["actor"] == SYSTEM_ACTOR
    assert failed["id"] not in listed
    assert refused and "failed in PAPER" in refused
