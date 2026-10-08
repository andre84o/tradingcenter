"""PostgreSQL integration proof for Autonomous Strategy Evolution v1.

Exercises the real migration, queue, canonical proposal bridge, PAPER Shadow
pickup, Promotion Gate and PAPER activation boundary. No walk-forward runs
and no AI provider calls happen here.
"""

from __future__ import annotations

import asyncio
import os
import random
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from psycopg import AsyncConnection
from psycopg.errors import CheckViolation
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.autonomous_challenger_bridge import (
    BRIDGE_VERSION,
    build_bridge_input,
    process_autonomous_challenger_bridge_once,
)
from app.services.challenger_repository import (
    PostgresChallengerRepository,
)
from app.services.closed_learning_evolution_repository import (
    PostgresClosedLearningEvolutionRepository,
)
from app.services.paper_activation import (
    ACTIVE,
    PENDING,
    PaperActivationError,
    PostgresPaperActivationRepository,
)
from app.services.paper_shadow import PostgresPaperShadowRepository
from app.services.promotion_gate import PostgresPromotionGateRepository
from app.services.strategy_candidate_repository import (
    PostgresStrategyCandidateRepository,
)
from app.services.strategy_proposal import PostgresStrategyProposalService
from tests.test_autonomous_challenger_bridge import parameter_run


DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


async def _connect() -> AsyncConnection:
    assert DATABASE_URL is not None
    return await AsyncConnection.connect(DATABASE_URL, row_factory=dict_row)


async def _create_candidate() -> dict:
    repository = PostgresStrategyCandidateRepository(
        database_url=DATABASE_URL
    )
    row, created = await repository.create_post_trade_candidate(
        candidate_id=uuid4(),
        source_analysis_run_id=uuid4(),
        title="CI autonomous evolution candidate",
        strategy_type="weighted_signal_v1",
        lineage="momentum-day",
        hypothesis={
            "autonomous_evolution": {
                "version": "autonomous-strategy-evolution-v1",
            }
        },
        evidence={"ci": True},
    )
    assert created is True
    return row


async def _insert_experiment(cur, *, symbol: str, version: str) -> str:
    experiment_id = uuid4()
    await cur.execute(
        """
        insert into public.research_experiments (
          id, name, experiment_type, status, symbol, lineage,
          strategy_type, mode, evaluation_start, evaluation_end,
          strategy_version, config_snapshot, completed_at
        )
        values (
          %s, %s, 'autonomous_parameter_evolution', 'completed', %s,
          'momentum-day', 'weighted_signal_v1', 'faithful',
          '2019-01-01T00:00:00Z', '2022-10-01T00:00:00Z', %s,
          '{}'::jsonb, now()
        )
        """,
        (experiment_id, f"CI autonomous {symbol}", symbol, version),
    )
    return str(experiment_id)


async def _completed_success_run(candidate_id: UUID) -> dict:
    run = parameter_run(
        child_value=round(0.27 + random.randint(1, 900000) / 1e9, 9)
    )
    run["source_candidate_id"] = candidate_id
    artifacts = run["artifacts"]
    child_version = artifacts["p5_comparison"]["child_strategy_version"]
    key = artifacts["p5_comparison"]["selected_variant_key"]
    evolution = PostgresClosedLearningEvolutionRepository(
        database_url=DATABASE_URL
    )
    identity = uuid4().hex + uuid4().hex
    queued = await evolution.enqueue_parameter_run(
        source_candidate_id=candidate_id,
        trigger_fingerprint=uuid4().hex + uuid4().hex,
        synthesis_fingerprint=uuid4().hex + uuid4().hex,
        hypothesis_identity_fingerprint=identity,
    )
    conn = await _connect()
    try:
        async with conn.cursor() as cur:
            for stage in ("p2_discovery", "p4_holdout"):
                for symbol, rows in artifacts[stage]["results"].items():
                    rows[key]["experiment_id"] = await _insert_experiment(
                        cur,
                        symbol=symbol,
                        version=child_version,
                    )
                    rows["parent"]["experiment_id"] = (
                        await _insert_experiment(
                            cur,
                            symbol=symbol,
                            version="momentum-day",
                        )
                    )
            await cur.execute(
                """
                update public.closed_learning_evolution_runs
                   set status = 'completed',
                       stage = 'completed',
                       artifacts = %s,
                       updated_at = now()
                 where id = %s
                returning *
                """,
                (Jsonb(artifacts), queued["id"]),
            )
            row = dict(await cur.fetchone())
        await conn.commit()
    finally:
        await conn.close()
    return row


async def _support_evidence(*, version: str, status: str) -> None:
    analysis_run_id = uuid4()
    conn = await _connect()
    try:
        async with conn.cursor() as cur:
            experiment_id = await _insert_experiment(
                cur,
                symbol="BTC/USD",
                version=version,
            )
            await cur.execute(
                """
                insert into public.learning_analysis_runs (
                  id, analyzer_version, analysis_policy_version,
                  feature_registry_version, strategy_version, data_source,
                  lineage, symbol, sample_size, features_tested,
                  comparisons_performed, evidence_quality, config_snapshot,
                  result_json, research_experiment_id
                )
                values (
                  %s, 'learning-analyzer-v1.3', 'descriptive-v1',
                  'decision-features-v1', %s, 'historical_validation',
                  'momentum-day', 'BTC/USD', 40, 20, 18, 'weak',
                  '{}'::jsonb, '{}'::jsonb, %s
                )
                """,
                (analysis_run_id, version, experiment_id),
            )
            await cur.execute(
                """
                insert into public.learning_evidence_policy_evaluations (
                  learning_analysis_run_id, evidence_policy_version,
                  evidence_set_fingerprint, status, lineage,
                  strategy_version, primary_symbol, analysis_run_ids,
                  policy_snapshot, result_json
                )
                values (
                  %s, 'evidence-policy-v1', %s, %s, 'momentum-day', %s,
                  'BTC/USD', %s, '{}'::jsonb, '{}'::jsonb
                )
                """,
                (
                    analysis_run_id,
                    uuid4().hex + uuid4().hex,
                    status,
                    version,
                    Jsonb([str(analysis_run_id)]),
                ),
            )
        await conn.commit()
    finally:
        await conn.close()


def test_parameter_queue_is_idempotent_and_track_scoped() -> None:
    asyncio.run(_parameter_queue_is_idempotent())


async def _parameter_queue_is_idempotent() -> None:
    evolution = PostgresClosedLearningEvolutionRepository(
        database_url=DATABASE_URL
    )
    first_candidate = await _create_candidate()
    second_candidate = await _create_candidate()
    identity = uuid4().hex + uuid4().hex
    kwargs = {
        "trigger_fingerprint": uuid4().hex + uuid4().hex,
        "synthesis_fingerprint": uuid4().hex + uuid4().hex,
        "hypothesis_identity_fingerprint": identity,
    }
    created = await evolution.enqueue_parameter_run(
        source_candidate_id=first_candidate["id"],
        **kwargs,
    )
    assert created["reused"] is False
    assert created["evolution_track"] == "parameter_genome"
    assert created["trigger_id"] is None

    again = await evolution.enqueue_parameter_run(
        source_candidate_id=first_candidate["id"],
        **kwargs,
    )
    assert again["reused"] is True
    assert again["id"] == created["id"]

    # The same hypothesis from a newer dataset/candidate is never re-queued.
    duplicate = await evolution.enqueue_parameter_run(
        source_candidate_id=second_candidate["id"],
        trigger_fingerprint=uuid4().hex + uuid4().hex,
        synthesis_fingerprint=uuid4().hex + uuid4().hex,
        hypothesis_identity_fingerprint=identity,
    )
    assert duplicate["reused"] is True
    assert duplicate["id"] == created["id"]
    lookup = await evolution.get_parameter_hypothesis_run(
        hypothesis_identity_fingerprint=identity
    )
    assert lookup["id"] == created["id"]

    conn = await _connect()
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                select count(*) as n
                  from public.closed_learning_evolution_runs
                 where hypothesis_identity_fingerprint = %s
                """,
                (identity,),
            )
            assert (await cur.fetchone())["n"] == 1
            with pytest.raises(CheckViolation):
                await cur.execute(
                    """
                    insert into public.closed_learning_evolution_runs (
                      evolution_track, trigger_fingerprint,
                      synthesis_fingerprint,
                      hypothesis_identity_fingerprint
                    )
                    values ('parameter_genome', %s, %s, %s)
                    """,
                    (
                        uuid4().hex + uuid4().hex,
                        uuid4().hex + uuid4().hex,
                        uuid4().hex + uuid4().hex,
                    ),
                )
        await conn.rollback()
    finally:
        await conn.close()

    worker = f"ci-autonomous-{uuid4().hex[:8]}"
    try:
        # Default claim (flag off) never claims parameter-genome work.
        for _ in range(200):
            claimed = await evolution.claim_next(
                worker_id=worker,
                lease_minutes=10,
            )
            if claimed is None:
                break
            assert claimed["evolution_track"] == "rule_knowledge"
        found = False
        for _ in range(500):
            claimed = await evolution.claim_next(
                worker_id=worker,
                lease_minutes=10,
                tracks=("parameter_genome",),
            )
            if claimed is None:
                break
            assert claimed["evolution_track"] == "parameter_genome"
            assert claimed["trigger_basis"] == {}
            if claimed["id"] == created["id"]:
                found = True
                break
        assert found is True
    finally:
        await evolution.release_worker_leases(worker_id=worker)


def test_success_becomes_exactly_one_canonical_challenger() -> None:
    asyncio.run(_success_becomes_one_challenger())


async def _success_becomes_one_challenger() -> None:
    candidates = PostgresStrategyCandidateRepository(
        database_url=DATABASE_URL
    )
    proposal = PostgresStrategyProposalService(database_url=DATABASE_URL)
    evolution = PostgresClosedLearningEvolutionRepository(
        database_url=DATABASE_URL
    )
    candidate = await _create_candidate()
    await candidates.update_candidate_status(
        candidate_id=candidate["id"],
        status="validated",
        validation_summary={"final_status": "validated"},
    )
    run = await _completed_success_run(candidate["id"])
    bridge_input = build_bridge_input(run)
    child_version = bridge_input["child"]["strategy_version"]

    # SUCCESS without Evidence Policy support waits; nothing is created.
    waiting = await proposal.create_from_autonomous_evolution(
        bridge_input=bridge_input
    )
    assert waiting["created"] is False
    assert waiting["status"] == "WAITING"

    await _support_evidence(
        version=child_version,
        status="EVIDENCE_SUPPORTED",
    )
    created_results = await asyncio.gather(
        *(
            proposal.create_from_autonomous_evolution(
                bridge_input=bridge_input
            )
            for _ in range(3)
        )
    )
    created = [item for item in created_results if item["created"]]
    assert len(created) == 1
    assert all(
        item["status"] in {"CREATED", "EXISTING"}
        for item in created_results
    )
    result = created[0]

    retry = await proposal.create_from_autonomous_evolution(
        bridge_input=bridge_input
    )
    assert retry["status"] == "EXISTING"
    assert retry["challenger_id"] == result["challenger_id"]

    registry = PostgresChallengerRepository(database_url=DATABASE_URL)
    challenger = await registry.get_challenger(
        challenger_id=result["challenger_id"]
    )
    assert challenger is not None
    assert challenger["source_kind"] == "autonomous_evolution"
    assert challenger["current_status"] == "eligible"

    conn = await _connect()
    try:
        async with conn.cursor() as cur:
            fingerprint = bridge_input["autonomous_evolution_fingerprint"]
            await cur.execute(
                """
                select count(*) as n
                  from public.strategy_versions
                 where provenance->>'autonomous_evolution_fingerprint' = %s
                """,
                (fingerprint,),
            )
            assert (await cur.fetchone())["n"] == 1
            await cur.execute(
                """
                select count(*) as n
                  from public.challengers
                 where provenance->>'autonomous_evolution_fingerprint' = %s
                """,
                (fingerprint,),
            )
            assert (await cur.fetchone())["n"] == 1
            await cur.execute(
                """
                select event_type, source
                  from public.challenger_events
                 where challenger_id = %s
                 order by id
                """,
                (result["challenger_id"],),
            )
            events = await cur.fetchall()
            assert [row["event_type"] for row in events] == [
                "created",
                "validation_passed",
                "marked_eligible",
            ]
            await cur.execute(
                "select * from public.strategy_versions where id = %s",
                (result["strategy_version_id"],),
            )
            version = await cur.fetchone()
            assert version["version"] == child_version
            assert version["lineage"] == "momentum-day"
            assert version["parent_version_id"] is not None
            assert version["config_snapshot"] == bridge_input["child"][
                "genome"
            ]
            provenance = version["provenance"]
            assert provenance["live_authority"] is False
            assert provenance["execution_authority"] is False
            assert provenance["paper_promotion_allowed"] is False
            assert provenance["mutation"]["changed_paths"] == [
                "entry_threshold"
            ]
            assert provenance["evidence_policy_identity"] == {
                "lineage": "momentum-day",
                "strategy_version": child_version,
                "exact_match_required": True,
            }
            await cur.execute(
                "select * from public.strategy_versions where id = %s",
                (version["parent_version_id"],),
            )
            parent = await cur.fetchone()
            assert parent["config_snapshot"] == bridge_input["parent"][
                "genome"
            ]
            await cur.execute(
                """
                select count(*) as n
                  from public.challenger_research_experiments
                 where challenger_id = %s
                """,
                (result["challenger_id"],),
            )
            assert (await cur.fetchone())["n"] == 8
            await cur.execute(
                "select status from public.strategy_candidates where id = %s",
                (candidate["id"],),
            )
            assert (await cur.fetchone())["status"] == "challenger"
            await cur.execute(
                """
                select count(*) as n
                  from public.paper_strategy_activations
                 where strategy_version_id = %s
                """,
                (result["strategy_version_id"],),
            )
            assert (await cur.fetchone())["n"] == 0
    finally:
        await conn.close()

    # The runner sweep records a terminal decision and never re-creates.
    class _Settings:
        research_auto_challenger_enabled = True
        database_url = DATABASE_URL

    counts = await process_autonomous_challenger_bridge_once(
        settings=_Settings(),
        evolution_repository=evolution,
        proposal_service=proposal,
        limit=500,
    )
    assert counts["created"] == 0
    remaining = await evolution.list_bridge_candidates(
        limit=500,
        bridge_version=BRIDGE_VERSION,
    )
    assert str(run["id"]) not in {str(item["id"]) for item in remaining}

    # Another evolution run that produced the identical child genome is a
    # duplicate, never a second Strategy Version.
    other_candidate = await _create_candidate()
    duplicate_run = dict(run)
    duplicate_run["id"] = uuid4()
    duplicate_run["source_candidate_id"] = other_candidate["id"]
    duplicate = await proposal.create_from_autonomous_evolution(
        bridge_input=build_bridge_input(duplicate_run)
    )
    assert duplicate["status"] == "DUPLICATE_CHILD_GENOME"


def test_autonomous_challenger_flows_through_shadow_promotion_and_pending() -> None:
    asyncio.run(_autonomous_challenger_downstream())


async def _autonomous_challenger_downstream() -> None:
    proposal = PostgresStrategyProposalService(database_url=DATABASE_URL)
    registry = PostgresChallengerRepository(database_url=DATABASE_URL)
    shadow = PostgresPaperShadowRepository(database_url=DATABASE_URL)
    gate = PostgresPromotionGateRepository(database_url=DATABASE_URL)
    activation = PostgresPaperActivationRepository(
        database_url=DATABASE_URL
    )
    candidates = PostgresStrategyCandidateRepository(
        database_url=DATABASE_URL
    )
    candidate = await _create_candidate()
    await candidates.update_candidate_status(
        candidate_id=candidate["id"],
        status="validated",
    )
    run = await _completed_success_run(candidate["id"])
    bridge_input = build_bridge_input(run)
    child_version = bridge_input["child"]["strategy_version"]
    await _support_evidence(
        version=child_version,
        status="EVIDENCE_SUPPORTED",
    )
    result = await proposal.create_from_autonomous_evolution(
        bridge_input=bridge_input
    )
    assert result["created"] is True
    challenger_id = result["challenger_id"]

    suffix = uuid4().hex[:10]
    champion = await registry.create_strategy_version(
        lineage=f"ci-autonomous-champion-{suffix}",
        version=f"v1-{suffix}",
        strategy_type="weighted_signal_v1",
        config_snapshot={
            "lineage": f"ci-autonomous-champion-{suffix}",
            "trading_style": "day",
            "entry_threshold": 0.5,
            "exit_threshold": 0.5,
        },
        provenance={"test": True},
    )
    await registry.record_champion_transition(
        strategy_version_id=champion["id"],
        action="seeded",
        reason_code="ci_seed",
        provenance={"test": True},
    )

    # Existing PAPER Shadow picks up the marked_eligible Challenger once.
    shadow_run = await shadow.start_next_shadow_run(
        champion_strategy_version_id=champion["id"],
        symbols=["BTC/USD"],
        forward_horizon_minutes=240,
        min_observations=192,
        challenger_id=challenger_id,
    )
    assert shadow_run is not None
    assert shadow_run["execution_authority"] is False
    assert shadow_run["challenger_strategy_version_id"] == result[
        "strategy_version_id"
    ]
    again = await shadow.start_next_shadow_run(
        champion_strategy_version_id=champion["id"],
        symbols=["BTC/USD"],
        forward_horizon_minutes=240,
        min_observations=192,
        challenger_id=challenger_id,
    )
    assert again is None

    await registry.save_paper_shadow_result(
        paper_shadow_run_id=shadow_run["id"],
        evaluator_version="ci-autonomous-shadow-v1",
        champion_metrics={
            "observation_count": 192,
            "actionable_signals": 40,
            "mean_action_quality_pct": "0.20",
            "positive_action_rate_pct": "52",
        },
        challenger_metrics={
            "observation_count": 192,
            "actionable_signals": 44,
            "mean_action_quality_pct": "0.35",
            "positive_action_rate_pct": "58",
        },
        comparison_metrics={
            "observation_count": 192,
            "mean_action_quality_delta_pct": "0.15",
            "positive_action_rate_delta_pct": "6",
        },
        provenance={"execution_authority": False},
    )
    await registry.append_paper_shadow_event(
        paper_shadow_run_id=shadow_run["id"],
        event_type="completed",
    )
    await registry.append_challenger_event(
        challenger_id=challenger_id,
        event_type="shadow_completed",
        source="paper_shadow",
    )

    # A newer, unsupported evaluation for the *parent* lineage/version must
    # not leak into the child's Promotion Gate evidence.
    await _support_evidence(
        version="momentum-day",
        status="NOT_ENOUGH_EVIDENCE",
    )

    decision = await gate.evaluate_next(challenger_id=challenger_id)
    assert decision is not None
    assert decision["decision"] == "PROMOTED", decision.get("reason_codes")

    conn = await _connect()
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                select count(*) as n
                  from public.paper_strategy_activations
                 where strategy_version_id = %s
                """,
                (result["strategy_version_id"],),
            )
            # Promotion never auto-creates PAPER activation.
            assert (await cur.fetchone())["n"] == 0
    finally:
        await conn.close()

    pending = await activation.ensure_pending_for_current_champion()
    assert pending is not None
    assert pending["execution_authority_status"] == PENDING
    assert pending["agent_id"] is None

    with pytest.raises(PaperActivationError, match="operator_approved"):
        await activation.transition(
            activation_id=int(pending["id"]),
            to_status=ACTIVE,
            reason_code="NO_LOOKAHEAD_AND_OPERATOR_APPROVED",
            actor="autonomous-evolution",
            evidence={
                "no_lookahead_approved": True,
                "operator_approved": False,
            },
            execution_enabled=True,
            birth_capital_usd=Decimal("1000"),
            day_max_hold_minutes=1080,
            swing_max_hold_minutes=4320,
        )
    current = await activation.get_current_activation(
        activation_id=int(pending["id"])
    )
    assert current["execution_authority_status"] == PENDING
    assert current["agent_id"] is None
