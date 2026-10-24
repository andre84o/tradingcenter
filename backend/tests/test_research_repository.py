import asyncio
import os
from decimal import Decimal
from uuid import uuid4

import pytest

from app.services.research_repository import (
    PostgresResearchRepository,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")


pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def _candidate(candidate_id, title: str) -> dict:
    return {
        "id": candidate_id,
        "title": title,
        "strategy_type": "research_rule_spec_v1",
        "lineage": f"test-{title}",
        "hypothesis": {"statement": title},
        "genome": {
            "strategy_type": "research_rule_spec_v1",
            "research_only": True,
        },
        "evidence": {
            "deterministic_testability": {
                "compiler_state": "ready_for_rule_adapter"
            }
        },
        "status": "draft",
    }


def test_candidate_validation_claim_and_completion() -> None:
    asyncio.run(_exercise_candidate_validation_claim())


async def _exercise_candidate_validation_claim() -> None:
    assert DATABASE_URL is not None
    repository = PostgresResearchRepository(
        database_url=DATABASE_URL
    )
    source_id = uuid4()
    owner_id = uuid4()
    candidate_id = uuid4()

    await repository.create_upload_source(
        source_id=source_id,
        owner_user_id=owner_id,
        original_filename="validation.mp4",
        mime_type="video/mp4",
    )
    try:
        await repository.save_strategy_candidates(
            source_id=source_id,
            candidates=[
                _candidate(
                    candidate_id,
                    "Validation candidate",
                )
            ],
        )
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.research_jobs
                       set status = 'ready_for_analysis',
                           stage = 'backtest_candidates',
                           progress_pct = 80
                     where source_id = %s
                    """,
                    (source_id,),
                )

        claimed = await repository.claim_candidate_validation_job(
            worker_id="pytest-worker",
            lease_minutes=30,
        )
        assert claimed is not None
        assert claimed["job"]["status"] == "backtesting"

        candidates = await repository.get_strategy_candidates(
            source_id=source_id
        )
        assert len(candidates) == 1
        assert candidates[0]["status"] == "queued_backtest"

        await repository.update_strategy_candidate_validation(
            candidate_id=candidate_id,
            status="needs_feature",
            validation_summary={
                "final_status": "needs_feature",
                "feature_gap": {
                    "required_features": ["liquidity_sweep"],
                },
            },
        )
        candidates = await repository.get_strategy_candidates(
            source_id=source_id
        )
        assert candidates[0]["status"] == "needs_feature"

        await repository.update_strategy_candidate_validation(
            candidate_id=candidate_id,
            status="rejected",
            validation_summary={"reason": "test"},
        )
        await repository.complete_candidate_validation(
            job_id=claimed["job"]["id"],
            source_id=source_id,
            summary={
                "candidate_count": 1,
                "validated": 0,
                "rejected": 1,
            },
        )

        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select status, stage, progress_pct
                    from public.research_jobs
                    where source_id = %s
                    """,
                    (source_id,),
                )
                job = dict(await cur.fetchone())
                await cur.execute(
                    """
                    select status, validation_summary
                    from public.strategy_candidates
                    where id = %s
                    """,
                    (candidate_id,),
                )
                candidate = dict(await cur.fetchone())

        assert job["status"] == "completed"
        assert job["stage"] == "candidate_validation"
        assert job["progress_pct"] == 100
        assert candidate["status"] == "rejected"
        assert candidate["validation_summary"]["reason"] == "test"
    finally:
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    delete from public.research_sources
                    where id = %s
                    """,
                    (source_id,),
                )


def test_a_promoted_candidates_validation_is_frozen() -> None:
    asyncio.run(_exercise_frozen_candidate_validation())


async def _exercise_frozen_candidate_validation() -> None:
    # A Challenger keeps the validation it was promoted on: a later, shorter
    # or holdout run fails closed instead of rewriting it.
    from app.services.research_repository import CandidateValidationFrozen

    assert DATABASE_URL is not None
    repository = PostgresResearchRepository(database_url=DATABASE_URL)
    source_id = uuid4()
    candidate_id = uuid4()
    await repository.create_upload_source(
        source_id=source_id,
        owner_user_id=uuid4(),
        original_filename="frozen.mp4",
        mime_type="video/mp4",
    )
    try:
        await repository.save_strategy_candidates(
            source_id=source_id,
            candidates=[_candidate(candidate_id, "Frozen candidate")],
        )
        await repository.update_strategy_candidate_validation(
            candidate_id=candidate_id,
            status="validated",
            validation_summary={"final_status": "validated"},
        )
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "update public.strategy_candidates set status = 'challenger'"
                    " where id = %s",
                    (candidate_id,),
                )
        with pytest.raises(CandidateValidationFrozen):
            await repository.update_strategy_candidate_validation(
                candidate_id=candidate_id,
                status="rejected",
                validation_summary={"final_status": "rejected"},
            )
        candidates = await repository.get_strategy_candidates(source_id=source_id)
        assert candidates[0]["status"] == "challenger"
        assert candidates[0]["validation_summary"] == {"final_status": "validated"}
        # An unknown candidate is still a silent no-op, as before.
        await repository.update_strategy_candidate_validation(
            candidate_id=uuid4(),
            status="rejected",
            validation_summary={},
        )
    finally:
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "delete from public.research_sources where id = %s",
                    (source_id,),
                )


def test_new_extraction_replaces_only_old_draft_candidates() -> None:
    asyncio.run(_exercise_candidate_replacement())


async def _exercise_candidate_replacement() -> None:
    assert DATABASE_URL is not None
    repository = PostgresResearchRepository(
        database_url=DATABASE_URL
    )
    source_id = uuid4()
    owner_id = uuid4()

    await repository.create_upload_source(
        source_id=source_id,
        owner_user_id=owner_id,
        original_filename="candidate-replacement.mp4",
        mime_type="video/mp4",
    )

    preserved_id = uuid4()
    stale_draft_id = uuid4()
    current_id = uuid4()

    try:
        await repository.save_strategy_candidates(
            source_id=source_id,
            candidates=[
                _candidate(
                    preserved_id,
                    "Promoted candidate",
                ),
                _candidate(
                    stale_draft_id,
                    "Stale draft",
                ),
            ],
        )

        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.strategy_candidates
                       set status = 'challenger'
                     where id = %s
                    """,
                    (preserved_id,),
                )

        await repository.save_strategy_candidates(
            source_id=source_id,
            candidates=[
                _candidate(
                    current_id,
                    "Current extraction",
                )
            ],
        )

        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select id, title, status
                    from public.strategy_candidates
                    where research_source_id = %s
                    order by title
                    """,
                    (source_id,),
                )
                rows = [
                    dict(row)
                    for row in await cur.fetchall()
                ]

        assert {
            row["id"]
            for row in rows
        } == {
            preserved_id,
            current_id,
        }
        assert all(
            row["id"] != stale_draft_id
            for row in rows
        )
        preserved = next(
            row
            for row in rows
            if row["id"] == preserved_id
        )
        assert preserved["status"] == "challenger"
        current = next(
            row
            for row in rows
            if row["id"] == current_id
        )
        assert current["status"] == "draft"
    finally:
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    delete from public.research_sources
                    where id = %s
                    """,
                    (source_id,),
                )


def test_worker_restart_recovers_unexpired_backtest_lease() -> None:
    asyncio.run(_exercise_worker_restart_recovery())


async def _exercise_worker_restart_recovery() -> None:
    assert DATABASE_URL is not None
    repository = PostgresResearchRepository(
        database_url=DATABASE_URL
    )
    source_id = uuid4()
    owner_id = uuid4()
    candidate_id = uuid4()
    worker_id = "pytest-host-research"

    await repository.create_upload_source(
        source_id=source_id,
        owner_user_id=owner_id,
        original_filename="restart-recovery.txt",
        mime_type="text/plain",
        source_type="text",
        job_type="multimodal_learning",
        manual_text="test",
    )
    try:
        await repository.save_strategy_candidates(
            source_id=source_id,
            candidates=[
                _candidate(
                    candidate_id,
                    "Restart recovery candidate",
                )
            ],
        )

        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.research_jobs
                       set status = 'backtesting',
                           stage = 'backtest_candidates',
                           progress_pct = 82,
                           attempt_count = 1,
                           claimed_at = now(),
                           lease_until = now() + interval '6 hours',
                           worker_id = %s
                     where source_id = %s
                    """,
                    (worker_id, source_id),
                )
                await cur.execute(
                    """
                    update public.research_sources
                       set status = 'ready_for_analysis'
                     where id = %s
                    """,
                    (source_id,),
                )
                await cur.execute(
                    """
                    update public.strategy_candidates
                       set status = 'backtesting'
                     where id = %s
                    """,
                    (candidate_id,),
                )

        recovered = await repository.release_worker_leases(
            worker_id=worker_id
        )
        assert recovered == 1

        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select
                      status,
                      stage,
                      attempt_count,
                      lease_until,
                      worker_id,
                      error
                    from public.research_jobs
                    where source_id = %s
                    """,
                    (source_id,),
                )
                job = dict(await cur.fetchone())
                await cur.execute(
                    """
                    select status
                    from public.research_sources
                    where id = %s
                    """,
                    (source_id,),
                )
                source = dict(await cur.fetchone())
                await cur.execute(
                    """
                    select status
                    from public.strategy_candidates
                    where id = %s
                    """,
                    (candidate_id,),
                )
                candidate = dict(await cur.fetchone())

        assert job["status"] == "ready_for_analysis"
        assert job["stage"] == "backtest_candidates"
        assert job["attempt_count"] == 0
        assert job["lease_until"] is None
        assert job["worker_id"] is None
        assert job["error"] == "worker restarted during active job"
        assert source["status"] == "ready_for_analysis"
        assert candidate["status"] == "queued_backtest"
    finally:
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    delete from public.research_sources
                    where id = %s
                    """,
                    (source_id,),
                )


def test_validation_progress_detail_is_persisted() -> None:
    asyncio.run(_exercise_validation_progress_detail())


async def _exercise_validation_progress_detail() -> None:
    assert DATABASE_URL is not None
    repository = PostgresResearchRepository(
        database_url=DATABASE_URL
    )
    source_id = uuid4()
    owner_id = uuid4()

    created = await repository.create_upload_source(
        source_id=source_id,
        owner_user_id=owner_id,
        original_filename="progress.txt",
        mime_type="text/plain",
        source_type="text",
        job_type="multimodal_learning",
        manual_text="progress",
    )
    try:
        await repository.update_validation_job_progress(
            job_id=created["job"]["id"],
            status="backtesting",
            progress_pct=87,
            progress_detail={
                "phase": "walk_forward",
                "symbol": "BTC/USD",
                "window_index": 7,
                "window_total": 24,
            },
        )

        job = await repository.get_job(
            owner_user_id=owner_id,
            job_id=created["job"]["id"],
        )
        assert job is not None
        assert job["progress_pct"] == 87
        assert job["progress_detail"] == {
            "phase": "walk_forward",
            "symbol": "BTC/USD",
            "window_index": 7,
            "window_total": 24,
        }
    finally:
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    delete from public.research_sources
                    where id = %s
                    """,
                    (source_id,),
                )



def test_validation_checkpoint_round_trip_and_prune() -> None:
    asyncio.run(_exercise_validation_checkpoint_round_trip())


async def _exercise_validation_checkpoint_round_trip() -> None:
    assert DATABASE_URL is not None
    repository = PostgresResearchRepository(
        database_url=DATABASE_URL
    )
    source_id = uuid4()
    owner_id = uuid4()
    candidate_id = uuid4()

    await repository.create_upload_source(
        source_id=source_id,
        owner_user_id=owner_id,
        original_filename="checkpoint.txt",
        mime_type="text/plain",
        source_type="text",
        job_type="multimodal_learning",
        manual_text="checkpoint",
    )
    try:
        await repository.save_strategy_candidates(
            source_id=source_id,
            candidates=[
                _candidate(
                    candidate_id,
                    "Checkpoint candidate",
                )
            ],
        )

        await repository.save_validation_checkpoint(
            candidate_id=candidate_id,
            validation_fingerprint="fingerprint-a",
            symbol="BTC/USD",
            checkpoint_kind="walk_forward",
            window_index=3,
            payload={
                "checkpoint_version": (
                    "research-validation-checkpoint-v2"
                ),
                "window": {"index": 3},
                "result": {"return_pct": "1.0"},
            },
        )
        await repository.save_validation_checkpoint(
            candidate_id=candidate_id,
            validation_fingerprint="fingerprint-a",
            symbol="BTC/USD",
            checkpoint_kind="walk_forward",
            window_index=3,
            payload={
                "checkpoint_version": (
                    "research-validation-checkpoint-v2"
                ),
                "window": {"index": 3},
                "result": {
                    "return_pct": Decimal("2.0"),
                    "diagnostics": {
                        "benchmark_delta": Decimal(
                            "-19.84296429"
                        ),
                    },
                },
            },
        )

        rows = await repository.get_validation_checkpoints(
            candidate_id=candidate_id,
            validation_fingerprint="fingerprint-a",
        )
        assert len(rows) == 1
        assert rows[0]["window_index"] == 3
        assert rows[0]["payload"]["result"]["return_pct"] == "2.0"
        assert rows[0]["payload"]["result"]["diagnostics"][
            "benchmark_delta"
        ] == "-19.84296429"

        await repository.save_validation_checkpoint(
            candidate_id=candidate_id,
            validation_fingerprint="fingerprint-b",
            symbol="ETH/USD",
            checkpoint_kind="preflight",
            window_index=0,
            payload={
                "checkpoint_version": (
                    "research-validation-checkpoint-v2"
                ),
                "result": {},
                "backtest_id": "test",
            },
        )
        # Scoped to ETH/USD: the BTC/USD row under fingerprint-a stays.
        removed = await repository.prune_validation_checkpoints(
            candidate_id=candidate_id,
            validation_fingerprint="fingerprint-b",
            symbols=["ETH/USD"],
        )
        assert removed == 0
        kept = await repository.get_validation_checkpoints(
            candidate_id=candidate_id,
            validation_fingerprint="fingerprint-a",
        )
        assert len(kept) == 1

        removed = await repository.prune_validation_checkpoints(
            candidate_id=candidate_id,
            validation_fingerprint="fingerprint-b",
        )
        assert removed == 1

        old_rows = await repository.get_validation_checkpoints(
            candidate_id=candidate_id,
            validation_fingerprint="fingerprint-a",
        )
        assert old_rows == []
        new_rows = await repository.get_validation_checkpoints(
            candidate_id=candidate_id,
            validation_fingerprint="fingerprint-b",
        )
        assert len(new_rows) == 1
    finally:
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    delete from public.strategy_candidates
                    where id = %s
                    """,
                    (candidate_id,),
                )
                await cur.execute(
                    """
                    delete from public.research_sources
                    where id = %s
                    """,
                    (source_id,),
                )



def test_feature_builder_persistence_and_requeue() -> None:
    asyncio.run(_exercise_feature_builder_persistence_and_requeue())


async def _exercise_feature_builder_persistence_and_requeue() -> None:
    assert DATABASE_URL is not None
    repository = PostgresResearchRepository(
        database_url=DATABASE_URL
    )
    source_id = uuid4()
    owner_id = uuid4()
    candidate_id = uuid4()
    registry_version = "research-feature-registry-v1"
    registry_fingerprint = "registry-fingerprint-a"
    resolver_version = "research-feature-builder-v1"

    await repository.create_upload_source(
        source_id=source_id,
        owner_user_id=owner_id,
        original_filename="feature-builder.txt",
        mime_type="text/plain",
        source_type="text",
        job_type="multimodal_learning",
        manual_text="feature builder",
    )
    candidate = _candidate(
        candidate_id,
        "Feature builder candidate",
    )
    candidate["genome"]["rule_spec"] = {
        "version": "research_rule_spec_v1",
        "direction": "long",
        "entry_rules": [],
        "exit_rules": [],
        "required_features": ["liquidity_sweep"],
        "unresolved_rules": {
            "entry_rules": [
                {
                    "timeframe_minutes": 15,
                    "feature": "liquidity_sweep",
                    "operator": "eq",
                    "value": True,
                }
            ],
            "exit_rules": [],
        },
        "feature_adapters": {},
    }
    try:
        await repository.save_strategy_candidates(
            source_id=source_id,
            candidates=[candidate],
        )
        await repository.update_strategy_candidate_validation(
            candidate_id=candidate_id,
            status="needs_feature",
            validation_summary={
                "final_status": "needs_feature",
            },
        )

        queued = (
            await repository.get_next_needs_feature_candidate(
                registry_fingerprint=registry_fingerprint,
                builder_version=resolver_version,
            )
        )
        assert queued is not None
        assert queued["id"] == candidate_id

        registry_entry = {
            "feature_key": "liquidity_sweep",
            "feature_version": registry_version,
            "feature_kind": "derived",
            "status": "verified",
            "spec": {
                "feature_key": "liquidity_sweep",
                "mode": "derived_expression",
            },
            "verification": {
                "structural_valid": True,
                "auto_implementable": True,
            },
            "fingerprint": "feature-builder-test",
        }
        await repository.sync_feature_registry(
            entries=[registry_entry],
        )
        await repository.sync_feature_gaps(
            candidate_id=candidate_id,
            source_id=source_id,
            resolver_version=resolver_version,
            registry_version=registry_version,
            resolutions=[
                {
                    "feature_key": "liquidity_sweep",
                    "original_feature": "liquidity_sweep",
                    "status": "resolved_derived",
                    "kind": "derived",
                    "reason": "test",
                    "source_evidence": [],
                }
            ],
        )

        built_genome = {
            **candidate["genome"],
            "rule_spec": {
                **candidate["genome"]["rule_spec"],
                "entry_rules": [
                    {
                        "timeframe_minutes": 15,
                        "feature": "liquidity_sweep",
                        "operator": "eq",
                        "value": True,
                    }
                ],
                "required_features": [],
                "unresolved_rules": {
                    "entry_rules": [],
                    "exit_rules": [],
                },
                "feature_adapters": {
                    "liquidity_sweep": {
                        "feature_key": "liquidity_sweep",
                        "mode": "derived_expression",
                    }
                },
            },
        }
        built_evidence = {
            **candidate["evidence"],
            "feature_builder": {
                "builder_version": resolver_version,
                "registry_version": registry_version,
                "registry_fingerprint": registry_fingerprint,
                "status": "ready_for_revalidation",
            },
        }
        await repository.save_feature_builder_resolution(
            candidate_id=candidate_id,
            genome=built_genome,
            evidence=built_evidence,
        )

        no_longer_pending = (
            await repository.get_next_needs_feature_candidate(
                registry_fingerprint=registry_fingerprint,
                builder_version=resolver_version,
            )
        )
        assert no_longer_pending is None

        await repository.requeue_feature_resolved_candidate(
            candidate_id=candidate_id,
            source_id=source_id,
            genome=built_genome,
            evidence=built_evidence,
            builder_summary=built_evidence[
                "feature_builder"
            ],
        )

        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select status, validation_summary
                    from public.strategy_candidates
                    where id = %s
                    """,
                    (candidate_id,),
                )
                saved_candidate = dict(
                    await cur.fetchone()
                )
                await cur.execute(
                    """
                    select
                      status,
                      stage,
                      progress_pct,
                      progress_detail
                    from public.research_jobs
                    where source_id = %s
                    """,
                    (source_id,),
                )
                saved_job = dict(
                    await cur.fetchone()
                )
                await cur.execute(
                    """
                    select status, resolution
                    from public.research_feature_gaps
                    where candidate_id = %s
                      and normalized_feature_key = 'liquidity_sweep'
                    """,
                    (candidate_id,),
                )
                gap = dict(await cur.fetchone())

        assert saved_candidate["status"] == "queued_backtest"
        assert saved_candidate["validation_summary"]["stage"] == (
            "feature_builder_resolved"
        )
        assert saved_job["status"] == "ready_for_analysis"
        assert saved_job["stage"] == "backtest_candidates"
        assert saved_job["progress_pct"] == 80
        assert saved_job["progress_detail"][
            "automatic_revalidation"
        ] is True
        assert gap["status"] == "resolved_derived"
        assert gap["resolution"]["reason"] == "test"
    finally:
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    delete from public.research_sources
                    where id = %s
                    """,
                    (source_id,),
                )


def test_entry_context_backfill_persistence_is_idempotent() -> None:
    asyncio.run(_exercise_entry_context_backfill_persistence())


async def _exercise_entry_context_backfill_persistence() -> None:
    assert DATABASE_URL is not None
    repository = PostgresResearchRepository(
        database_url=DATABASE_URL
    )
    source_id = uuid4()
    owner_id = uuid4()
    candidate_id = uuid4()

    await repository.create_upload_source(
        source_id=source_id,
        owner_user_id=owner_id,
        original_filename="entry-backfill.txt",
        mime_type="text/plain",
        source_type="text",
        job_type="multimodal_learning",
        manual_text="entry backfill persistence test",
    )
    try:
        await repository.save_strategy_candidates(
            source_id=source_id,
            candidates=[
                _candidate(
                    candidate_id,
                    "Entry backfill candidate",
                )
            ],
        )
        await repository.update_strategy_candidate_validation(
            candidate_id=candidate_id,
            status="rejected",
            validation_summary={
                "checkpointing": {
                    "fingerprint": "vf-entry-backfill"
                }
            },
        )

        result = {
            "run": {
                "candidate_id": str(candidate_id),
                "validation_fingerprint": "vf-entry-backfill",
                "backfill_version": "research-entry-context-backfill-v1",
                "analyzer_version": "entry-failure-analyzer-v1.1",
                "feature_engine_version": "research-feature-engine-v2",
                "market_structure_version": "pivot-cluster-v1",
                "source": "historical_candles",
                "request_fingerprint": "request-fingerprint",
                "input_fingerprint": "input-fingerprint",
                "minimum_family_coverage": "0.80000000",
                "coverage_policy_version": "research-entry-family-coverage-v1",
            },
            "summary": {
                "eligible_no_opportunity_losses": 1,
            },
            "trade_contexts": [
                {
                    "trade_key": "trade-1",
                    "symbol": "BTC/USD",
                    "window_index": 1,
                    "entry_at": "2026-01-01T00:00:00+00:00",
                    "source_start_at": "2025-12-01T00:00:00+00:00",
                    "source_cutoff_at": "2026-01-01T00:00:00+00:00",
                    "context_fingerprint": "context-fingerprint",
                    "point_in_time_verified": True,
                    "lookahead_check_passed": True,
                    "reconstruction_status": "reconstructed",
                    "context": {
                        "family_flags": {
                            "ADVERSE_REGIME": False,
                        }
                    },
                    "features": [
                        {
                            "feature_name": "primary_regime",
                            "value": "trend_up",
                            "source": "historical_candles",
                            "algorithm_version": "research-entry-context-backfill-v1",
                            "point_in_time_verified": True,
                            "lookahead_check_passed": True,
                            "reconstruction_status": "reconstructed",
                            "unavailable_reason": None,
                        }
                    ],
                }
            ],
            "failure_family_coverage": [
                {
                    "failure_family": "ADVERSE_REGIME",
                    "eligible_trades": 1,
                    "covered_trades": 1,
                    "tagged_trades": 0,
                    "coverage_rate": "1.00000000",
                    "coverage_gate_passed": True,
                    "hypothesis_eligible": False,
                    "policy_version": "research-entry-family-coverage-v1",
                }
            ],
        }

        first = await repository.save_entry_context_backfill(
            result=result
        )
        second = await repository.save_entry_context_backfill(
            result=result
        )
        assert first == second

        stored = await repository.get_entry_context_backfill(
            candidate_id=candidate_id
        )
        assert stored is not None
        assert stored["id"] == first
        assert stored["input_fingerprint"] == "input-fingerprint"
        assert stored["failure_family_coverage"][0][
            "covered_trades"
        ] == 1
    finally:
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    delete from public.research_sources
                    where id = %s
                    """,
                    (source_id,),
                )


def test_entry_hypothesis_ranking_persistence_is_idempotent() -> None:
    asyncio.run(_exercise_entry_hypothesis_ranking_persistence())


async def _exercise_entry_hypothesis_ranking_persistence() -> None:
    assert DATABASE_URL is not None
    repository = PostgresResearchRepository(
        database_url=DATABASE_URL
    )
    source_id = uuid4()
    owner_id = uuid4()
    candidate_id = uuid4()

    await repository.create_upload_source(
        source_id=source_id,
        owner_user_id=owner_id,
        original_filename="entry-ranking.txt",
        mime_type="text/plain",
        source_type="text",
        job_type="multimodal_learning",
        manual_text="entry hypothesis ranking persistence test",
    )
    try:
        await repository.save_strategy_candidates(
            source_id=source_id,
            candidates=[
                _candidate(
                    candidate_id,
                    "Entry ranking candidate",
                )
            ],
        )
        await repository.update_strategy_candidate_validation(
            candidate_id=candidate_id,
            status="rejected",
            validation_summary={
                "checkpointing": {
                    "fingerprint": "vf-entry-ranking"
                }
            },
        )
        backfill_result = {
            "run": {
                "candidate_id": str(candidate_id),
                "validation_fingerprint": "vf-entry-ranking",
                "backfill_version": "research-entry-context-backfill-v1",
                "analyzer_version": "entry-failure-analyzer-v1.1",
                "feature_engine_version": "research-feature-engine-v2",
                "market_structure_version": "pivot-cluster-v1",
                "source": "historical_candles",
                "request_fingerprint": "ranking-request-fingerprint",
                "input_fingerprint": "ranking-input-fingerprint",
                "minimum_family_coverage": "0.80000000",
                "coverage_policy_version": "research-entry-family-coverage-v1",
            },
            "summary": {
                "eligible_no_opportunity_losses": 1,
            },
            "trade_contexts": [
                {
                    "trade_key": "ranking-trade-1",
                    "symbol": "BTC/USD",
                    "window_index": 1,
                    "entry_at": "2026-01-01T00:00:00+00:00",
                    "source_start_at": "2025-12-01T00:00:00+00:00",
                    "source_cutoff_at": "2026-01-01T00:00:00+00:00",
                    "context_fingerprint": "ranking-context-fingerprint",
                    "point_in_time_verified": True,
                    "lookahead_check_passed": True,
                    "reconstruction_status": "reconstructed",
                    "context": {
                        "family_flags": {
                            "POOR_RESISTANCE_ROOM": True,
                        },
                        "classification": {
                            "primary_entry_failure": "POOR_RESISTANCE_ROOM",
                        },
                    },
                    "features": [],
                }
            ],
            "failure_family_coverage": [
                {
                    "failure_family": "POOR_RESISTANCE_ROOM",
                    "eligible_trades": 1,
                    "covered_trades": 1,
                    "tagged_trades": 1,
                    "coverage_rate": "1.00000000",
                    "coverage_gate_passed": True,
                    "hypothesis_eligible": True,
                    "policy_version": "research-entry-family-coverage-v1",
                }
            ],
        }
        backfill_run_id = (
            await repository.save_entry_context_backfill(
                result=backfill_result
            )
        )

        ranking_result = {
            "run": {
                "candidate_id": str(candidate_id),
                "backfill_run_id": str(backfill_run_id),
                "source_input_fingerprint": "ranking-input-fingerprint",
                "ranking_version": "entry-failure-hypothesis-ranking-v1",
                "policy_version": "coverage-gated-replication-ranking-v1",
                "result_fingerprint": "ranking-result-fingerprint",
                "selected_failure_family": "POOR_RESISTANCE_ROOM",
            },
            "summary": {
                "selected_failure_family": "POOR_RESISTANCE_ROOM",
            },
            "rankings": [
                {
                    "failure_family": "POOR_RESISTANCE_ROOM",
                    "rank": 1,
                    "hypothesis_eligible": True,
                    "coverage_gate_passed": True,
                    "eligible_trades": 1,
                    "covered_trades": 1,
                    "tagged_trades": 1,
                    "primary_trades": 1,
                    "coverage_rate": "1.00000000",
                    "tag_rate": "1.00000000",
                    "primary_rate": "1.00000000",
                    "symbol_replication_rate": "1.00000000",
                    "window_replication_rate": "1.00000000",
                    "cross_symbol_replicated": False,
                    "hypothesis": "test hypothesis",
                    "proposed_test": {
                        "test_design": "single_rule_counterfactual",
                    },
                    "replication": {
                        "covered_symbols": 1,
                    },
                }
            ],
        }

        first = (
            await repository.save_entry_failure_hypothesis_ranking(
                result=ranking_result
            )
        )
        second = (
            await repository.save_entry_failure_hypothesis_ranking(
                result=ranking_result
            )
        )
        assert first == second

        stored = (
            await repository.get_entry_failure_hypothesis_ranking(
                candidate_id=candidate_id
            )
        )
        assert stored is not None
        assert stored["id"] == first
        assert stored["selected_failure_family"] == (
            "POOR_RESISTANCE_ROOM"
        )
        assert stored["rankings"][0]["rank"] == 1
    finally:
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    delete from public.research_sources
                    where id = %s
                    """,
                    (source_id,),
                )


def test_legacy_schema_reextraction_is_idempotent_and_provenanced() -> None:
    asyncio.run(_exercise_legacy_schema_reextraction())


async def _exercise_legacy_schema_reextraction() -> None:
    assert DATABASE_URL is not None
    repository = PostgresResearchRepository(
        database_url=DATABASE_URL
    )
    source_id = uuid4()
    owner_id = uuid4()
    candidate_id = uuid4()

    await repository.create_upload_source(
        source_id=source_id,
        owner_user_id=owner_id,
        original_filename="legacy-schema.txt",
        mime_type="text/plain",
        source_type="text",
        job_type="multimodal_learning",
        manual_text="legacy schema re-extraction test",
    )
    try:
        candidate = _candidate(
            candidate_id,
            "Legacy schema candidate",
        )
        candidate["extraction_schema_version"] = "price-action-v1"
        await repository.save_strategy_candidates(
            source_id=source_id,
            candidates=[candidate],
        )
        await repository.update_strategy_candidate_validation(
            candidate_id=candidate_id,
            status="needs_feature",
            validation_summary={
                "final_status": "needs_feature",
                "challenger_eligibility": {
                    "eligible": False,
                    "paper_promotion_allowed": False,
                },
            },
        )
        await repository.sync_feature_gaps(
            candidate_id=candidate_id,
            source_id=source_id,
            resolver_version="pytest-builder",
            registry_version="pytest-registry",
            resolutions=[
                {
                    "feature_key": "bull_flag_breakout",
                    "original_feature": "bull_flag_breakout",
                    "status": "spec_ready",
                    "reason": (
                        "deterministic_semantics_not_yet_verified"
                    ),
                    "spec": {
                        "mode": "unimplemented_concept",
                    },
                    "source_evidence": [],
                }
            ],
        )

        legacy = (
            await repository.get_next_legacy_spec_ready_candidate(
                current_schema_version="price-action-v2",
            )
        )
        assert legacy is not None
        assert legacy["id"] == candidate_id
        assert legacy["schema_reextraction_attempts"] == 0

        first = await repository.queue_schema_reextraction(
            candidate_id=candidate_id,
            target_schema_version="price-action-v2",
            reason="legacy_schema_detected",
            max_attempts=3,
        )
        assert first["queued"] is True
        assert first["attempt_number"] == 1
        assert first["original_schema_version"] == "price-action-v1"

        second = await repository.queue_schema_reextraction(
            candidate_id=candidate_id,
            target_schema_version="price-action-v2",
            reason="legacy_schema_detected",
            max_attempts=3,
        )
        assert second["queued"] is False
        assert second["reason"] == "candidate_not_needs_feature"

        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select
                      original_extraction_schema_version,
                      target_extraction_schema_version,
                      reason,
                      attempt_number,
                      status
                    from public.research_source_reextractions
                    where research_source_id = %s
                    """,
                    (source_id,),
                )
                rows = [
                    dict(row)
                    for row in await cur.fetchall()
                ]
                await cur.execute(
                    """
                    select status, stage, progress_detail
                    from public.research_jobs
                    where source_id = %s
                    """,
                    (source_id,),
                )
                job = dict(await cur.fetchone())

        assert len(rows) == 1
        assert rows[0]["original_extraction_schema_version"] == (
            "price-action-v1"
        )
        assert rows[0]["target_extraction_schema_version"] == (
            "price-action-v2"
        )
        assert rows[0]["reason"] == "legacy_schema_detected"
        assert rows[0]["attempt_number"] == 1
        assert rows[0]["status"] == "queued"
        assert job["status"] == "ready_for_analysis"
        assert job["stage"] == "extract_rules"
        assert job["progress_detail"]["automatic_reextract"] is True

        completed = await repository.complete_schema_reextraction(
            source_id=source_id,
            target_schema_version="price-action-v2",
        )
        assert completed == 1
    finally:
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    delete from public.research_sources
                    where id = %s
                    """,
                    (source_id,),
                )


def test_insufficient_source_evidence_is_fail_closed() -> None:
    asyncio.run(_exercise_insufficient_source_evidence())


async def _exercise_insufficient_source_evidence() -> None:
    assert DATABASE_URL is not None
    repository = PostgresResearchRepository(
        database_url=DATABASE_URL
    )
    source_id = uuid4()
    owner_id = uuid4()
    candidate_id = uuid4()

    await repository.create_upload_source(
        source_id=source_id,
        owner_user_id=owner_id,
        original_filename="insufficient-source.txt",
        mime_type="text/plain",
        source_type="text",
        job_type="multimodal_learning",
        manual_text="insufficient source evidence test",
    )
    try:
        candidate = _candidate(
            candidate_id,
            "Insufficient source candidate",
        )
        candidate["extraction_schema_version"] = "price-action-v2"
        await repository.save_strategy_candidates(
            source_id=source_id,
            candidates=[candidate],
        )
        await repository.update_strategy_candidate_validation(
            candidate_id=candidate_id,
            status="needs_feature",
            validation_summary={"final_status": "needs_feature"},
        )

        saved = (
            await repository.mark_candidate_insufficient_source_evidence(
                candidate_id=candidate_id,
                builder_summary={
                    "status": "needs_feature_support",
                },
                extraction_schema_version="price-action-v2",
            )
        )
        assert saved is True

        persisted = await repository.get_strategy_candidate(
            candidate_id=candidate_id
        )
        assert persisted is not None
        assert persisted["status"] == "rejected"
        assert persisted["validation_summary"]["rejection_reason"] == (
            "insufficient_source_evidence"
        )
        assert persisted["validation_summary"][
            "source_evidence_status"
        ] == "insufficient_source_evidence"
        assert persisted["validation_summary"][
            "challenger_eligibility"
        ]["eligible"] is False
    finally:
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    delete from public.research_sources
                    where id = %s
                    """,
                    (source_id,),
                )



def test_operator_approved_capability_remediation_reopens_rejected_candidate() -> None:
    asyncio.run(
        _exercise_operator_approved_capability_remediation_reopens_rejected_candidate()
    )


async def _exercise_operator_approved_capability_remediation_reopens_rejected_candidate() -> None:
    assert DATABASE_URL is not None
    repository = PostgresResearchRepository(
        database_url=DATABASE_URL
    )
    source_id = uuid4()
    owner_id = uuid4()
    candidate_id = uuid4()
    request_fingerprint = f"remediation-{uuid4().hex}"
    decision_fingerprint = f"decision-{uuid4().hex}"

    await repository.create_upload_source(
        source_id=source_id,
        owner_user_id=owner_id,
        original_filename="operator-remediation.txt",
        mime_type="text/plain",
        source_type="text",
        job_type="multimodal_learning",
        manual_text="operator approved capability remediation test",
    )
    try:
        candidate = _candidate(
            candidate_id,
            "Operator remediation candidate",
        )
        candidate["extraction_schema_version"] = "price-action-v2"
        await repository.save_strategy_candidates(
            source_id=source_id,
            candidates=[candidate],
        )
        await repository.update_strategy_candidate_validation(
            candidate_id=candidate_id,
            status="needs_feature",
            validation_summary={"final_status": "needs_feature"},
        )
        saved = (
            await repository.mark_candidate_insufficient_source_evidence(
                candidate_id=candidate_id,
                builder_summary={
                    "status": "needs_feature_support",
                },
                extraction_schema_version="price-action-v2",
            )
        )
        assert saved is True

        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    insert into public.research_capability_approval_requests (
                      request_fingerprint,
                      request_version,
                      gate_version,
                      decision_fingerprint,
                      candidate_id,
                      research_source_id,
                      normalized_feature_key,
                      build_disposition,
                      requested_action,
                      approval_class,
                      approval_mode,
                      status,
                      operator_required,
                      next_stage_authorized,
                      generator_eligible,
                      gate_reason,
                      decision_snapshot,
                      authority,
                      reviewed_by,
                      reviewed_at
                    )
                    values (
                      %s,
                      'capability-approval-request-v1',
                      'capability-approval-gate-v1',
                      %s,
                      %s,
                      %s,
                      'higher_low',
                      'NEEDS_APPROVAL',
                      'REVIEW_FEATURE_SPEC',
                      'OPERATOR_REQUIRED',
                      'OPERATOR',
                      'OPERATOR_APPROVED',
                      true,
                      true,
                      false,
                      'explicit_operator_approval_required',
                      '{}'::jsonb,
                      '{
                        "capability_building": false,
                        "strategy_mutation": false,
                        "risk_guard_mutation": false,
                        "paper": false,
                        "live": false
                      }'::jsonb,
                      'andre',
                      now()
                    )
                    """,
                    (
                        request_fingerprint,
                        decision_fingerprint,
                        candidate_id,
                        source_id,
                    ),
                )

        pending = (
            await repository.get_next_operator_approved_capability_remediation()
        )
        assert pending is not None
        assert pending["request_fingerprint"] == request_fingerprint
        assert pending["candidate_status"] == "rejected"
        assert pending["candidate_validation_summary"][
            "rejection_reason"
        ] == "insufficient_source_evidence"

        queued = await repository.queue_schema_reextraction(
            candidate_id=candidate_id,
            target_schema_version="price-action-v2",
            reason="feature_spec_reextract",
            max_attempts=3,
            allow_same_schema=True,
            capability_approval_request_fingerprint=request_fingerprint,
        )
        assert queued["queued"] is True
        assert queued["lifecycle_reopened"] is True
        assert queued[
            "capability_approval_request_fingerprint"
        ] == request_fingerprint

        persisted = await repository.get_strategy_candidate(
            candidate_id=candidate_id
        )
        assert persisted is not None
        assert persisted["status"] == "draft"
        assert persisted["validation_summary"][
            "capability_remediation"
        ]["request_fingerprint"] == request_fingerprint
        assert persisted["validation_summary"][
            "capability_remediation"
        ]["previous_status"] == "rejected"
        assert persisted["validation_summary"][
            "paper_promotion_allowed"
        ] is False

        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select provenance
                    from public.research_source_reextractions
                    where research_source_id = %s
                      and reason = 'feature_spec_reextract'
                    order by id desc
                    limit 1
                    """,
                    (source_id,),
                )
                reextraction = dict(await cur.fetchone())

        assert reextraction["provenance"][
            "capability_approval_request_fingerprint"
        ] == request_fingerprint
        assert reextraction["provenance"][
            "operator_approved_remediation"
        ] is True
        assert reextraction["provenance"][
            "execution_authority"
        ] is False

        duplicate = await repository.queue_schema_reextraction(
            candidate_id=candidate_id,
            target_schema_version="price-action-v2",
            reason="feature_spec_reextract",
            max_attempts=3,
            allow_same_schema=True,
            capability_approval_request_fingerprint=request_fingerprint,
        )
        assert duplicate["queued"] is False
        assert duplicate["reason"] == "approval_already_consumed"
    finally:
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    delete from public.research_capability_approval_events
                    where request_fingerprint = %s
                    """,
                    (request_fingerprint,),
                )
                await cur.execute(
                    """
                    delete from public.research_capability_approval_requests
                    where request_fingerprint = %s
                    """,
                    (request_fingerprint,),
                )
                await cur.execute(
                    """
                    delete from public.research_sources
                    where id = %s
                    """,
                    (source_id,),
                )


def test_current_schema_feature_reextraction_is_bounded() -> None:
    asyncio.run(_exercise_current_schema_feature_reextraction_is_bounded())


async def _exercise_current_schema_feature_reextraction_is_bounded() -> None:
    assert DATABASE_URL is not None
    repository = PostgresResearchRepository(
        database_url=DATABASE_URL
    )
    source_id = uuid4()
    owner_id = uuid4()
    candidate_id = uuid4()
    sibling_id = uuid4()

    await repository.create_upload_source(
        source_id=source_id,
        owner_user_id=owner_id,
        original_filename="bounded-feature-reextract.txt",
        mime_type="text/plain",
        source_type="text",
        job_type="multimodal_learning",
        manual_text="bounded same-schema feature re-extraction test",
    )
    try:
        candidate = _candidate(
            candidate_id,
            "Bounded feature re-extraction candidate",
        )
        candidate["extraction_schema_version"] = "price-action-v2"
        sibling = _candidate(
            sibling_id,
            "Sibling feature re-extraction candidate",
        )
        sibling["extraction_schema_version"] = "price-action-v2"
        await repository.save_strategy_candidates(
            source_id=source_id,
            candidates=[candidate, sibling],
        )

        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    insert into public.research_source_reextractions (
                      research_source_id,
                      trigger_candidate_id,
                      original_extraction_schema_version,
                      target_extraction_schema_version,
                      reason,
                      attempt_number,
                      status,
                      provenance,
                      completed_at
                    )
                    values (
                      %s,
                      %s,
                      'price-action-v1',
                      'price-action-v2',
                      'legacy_schema_detected',
                      1,
                      'completed',
                      '{}'::jsonb,
                      now()
                    )
                    """,
                    (source_id, candidate_id),
                )

        for expected_attempt in (1, 2):
            await repository.update_strategy_candidate_validation(
                candidate_id=candidate_id,
                status="needs_feature",
                validation_summary={"final_status": "needs_feature"},
            )
            queued = await repository.queue_schema_reextraction(
                candidate_id=candidate_id,
                target_schema_version="price-action-v2",
                reason="feature_spec_reextract",
                max_attempts=2,
                allow_same_schema=True,
            )
            assert queued["queued"] is True
            assert queued["attempt_number"] == expected_attempt
            assert queued["original_schema_version"] == "price-action-v2"
            completed = await repository.complete_schema_reextraction(
                source_id=source_id,
                target_schema_version="price-action-v2",
            )
            assert completed == 1

        feature_attempts = (
            await repository.count_completed_schema_reextractions(
                source_id=source_id,
                target_schema_version="price-action-v2",
                reason="feature_spec_reextract",
            )
        )
        legacy_attempts = (
            await repository.count_completed_schema_reextractions(
                source_id=source_id,
                target_schema_version="price-action-v2",
                reason="legacy_schema_detected",
            )
        )
        assert feature_attempts == 2
        assert legacy_attempts == 1

        await repository.update_strategy_candidate_validation(
            candidate_id=candidate_id,
            status="needs_feature",
            validation_summary={"final_status": "needs_feature"},
        )
        await repository.update_strategy_candidate_validation(
            candidate_id=sibling_id,
            status="needs_feature",
            validation_summary={"final_status": "needs_feature"},
        )
        exhausted = await repository.queue_schema_reextraction(
            candidate_id=candidate_id,
            target_schema_version="price-action-v2",
            reason="feature_spec_reextract",
            max_attempts=2,
            allow_same_schema=True,
        )
        assert exhausted["queued"] is False
        assert exhausted["reason"] == "attempts_exhausted"
        assert exhausted["attempt_number"] == 2
        assert exhausted["terminalized_candidate_count"] == 2

        persisted = await repository.get_strategy_candidate(
            candidate_id=candidate_id
        )
        assert persisted is not None
        assert persisted["status"] == "rejected"
        assert persisted["validation_summary"]["rejection_reason"] == (
            "insufficient_source_evidence"
        )
        assert persisted["validation_summary"][
            "challenger_eligibility"
        ]["eligible"] is False

        sibling_persisted = await repository.get_strategy_candidate(
            candidate_id=sibling_id
        )
        assert sibling_persisted is not None
        assert sibling_persisted["status"] == "rejected"
        assert sibling_persisted["validation_summary"][
            "source_evidence_status"
        ] == "insufficient_source_evidence"
    finally:
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    delete from public.research_sources
                    where id = %s
                    """,
                    (source_id,),
                )



def test_completed_feature_reextract_requeues_same_builder_candidate() -> None:
    asyncio.run(
        _exercise_completed_feature_reextract_requeues_same_builder_candidate()
    )


async def _exercise_completed_feature_reextract_requeues_same_builder_candidate() -> None:
    assert DATABASE_URL is not None
    repository = PostgresResearchRepository(database_url=DATABASE_URL)
    source_id = uuid4()
    owner_id = uuid4()
    candidate_id = uuid4()

    await repository.create_upload_source(
        source_id=source_id,
        owner_user_id=owner_id,
        original_filename="b7-post-reextract-requeue.txt",
        mime_type="text/plain",
        source_type="text",
        job_type="multimodal_learning",
        manual_text="B7 post-reextract queue regression",
    )
    try:
        candidate = _candidate(candidate_id, "B7 post-reextract requeue")
        candidate["extraction_schema_version"] = "price-action-v2"
        candidate["evidence"]["feature_builder"] = {
            "builder_version": "research-feature-builder-v1.4",
            "registry_fingerprint": "same-registry",
            "completed_feature_reextract_attempts_seen": 0,
        }
        await repository.save_strategy_candidates(
            source_id=source_id,
            candidates=[candidate],
        )
        await repository.update_strategy_candidate_validation(
            candidate_id=candidate_id,
            status="needs_feature",
            validation_summary={"final_status": "needs_feature"},
        )

        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    insert into public.research_source_reextractions (
                      research_source_id,
                      trigger_candidate_id,
                      original_extraction_schema_version,
                      target_extraction_schema_version,
                      reason,
                      attempt_number,
                      status,
                      provenance,
                      completed_at
                    )
                    values (
                      %s,
                      %s,
                      'price-action-v2',
                      'price-action-v2',
                      'feature_spec_reextract',
                      1,
                      'completed',
                      '{}'::jsonb,
                      now()
                    )
                    """,
                    (source_id, candidate_id),
                )

        queued = await repository.get_next_needs_feature_candidate(
            registry_fingerprint="same-registry",
            builder_version="research-feature-builder-v1.4",
        )
        assert queued is not None
        assert queued["id"] == candidate_id

        await repository.save_feature_builder_resolution(
            candidate_id=candidate_id,
            genome=candidate["genome"],
            evidence={
                **candidate["evidence"],
                "feature_builder": {
                    "builder_version": "research-feature-builder-v1.4",
                    "registry_fingerprint": "same-registry",
                    "completed_feature_reextract_attempts_seen": 1,
                },
            },
        )

        no_longer_queued = await repository.get_next_needs_feature_candidate(
            registry_fingerprint="same-registry",
            builder_version="research-feature-builder-v1.4",
        )
        assert no_longer_queued is None
    finally:
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "delete from public.research_sources where id = %s",
                    (source_id,),
                )


def test_feature_builder_version_change_requeues_stale_candidate() -> None:
    asyncio.run(_exercise_feature_builder_version_change_requeues_stale_candidate())


async def _exercise_feature_builder_version_change_requeues_stale_candidate() -> None:
    assert DATABASE_URL is not None
    repository = PostgresResearchRepository(database_url=DATABASE_URL)
    source_id = uuid4()
    owner_id = uuid4()
    candidate_id = uuid4()

    await repository.create_upload_source(
        source_id=source_id,
        owner_user_id=owner_id,
        original_filename="builder-version-requeue.txt",
        mime_type="text/plain",
        source_type="text",
        job_type="multimodal_learning",
        manual_text="builder version requeue test",
    )
    try:
        candidate = _candidate(candidate_id, "Builder version requeue")
        candidate["evidence"]["feature_builder"] = {
            "builder_version": "research-feature-builder-v1.2",
            "registry_fingerprint": "same-registry",
        }
        await repository.save_strategy_candidates(
            source_id=source_id,
            candidates=[candidate],
        )
        await repository.update_strategy_candidate_validation(
            candidate_id=candidate_id,
            status="needs_feature",
            validation_summary={"final_status": "needs_feature"},
        )

        queued = await repository.get_next_needs_feature_candidate(
            registry_fingerprint="same-registry",
            builder_version="research-feature-builder-v1.4",
        )
        assert queued is not None
        assert queued["id"] == candidate_id

        await repository.save_feature_builder_resolution(
            candidate_id=candidate_id,
            genome=candidate["genome"],
            evidence={
                **candidate["evidence"],
                "feature_builder": {
                    "builder_version": "research-feature-builder-v1.4",
                    "registry_fingerprint": "same-registry",
                },
            },
        )

        no_longer_queued = await repository.get_next_needs_feature_candidate(
            registry_fingerprint="same-registry",
            builder_version="research-feature-builder-v1.4",
        )
        assert no_longer_queued is None
    finally:
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "delete from public.research_sources where id = %s",
                    (source_id,),
                )
