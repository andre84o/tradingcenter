from __future__ import annotations

import argparse
import asyncio
import socket
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

from app.ai.budget import AIBudgetBlockedError
from app.ai.catalog import (
    get_model_spec,
    max_cost_usd,
    max_input_tokens_for,
    resolve_model_spec,
)
from app.ai.providers import (
    AIProviderClient,
    ai_role_provider_configured,
)
from app.config import get_settings
from app.services.capability_registry import (
    build_capability_registry,
)
from app.services.capability_repair_repository import (
    PostgresCapabilityRepairRepository,
)
from app.services.capability_repair_worker import (
    process_capability_auto_diagnosis,
    process_capability_repair,
    repair_agent_enabled,
)
from app.services.capability_remediation import (
    build_capability_remediation_event,
    evaluate_capability_remediation,
)
from app.services.capability_requirements import (
    build_capability_gap_observations,
)
from app.services.closed_learning_loop import (
    process_projection_for_closed_learning_loop,
)
from app.services.knowledge_failure_diagnosis import (
    PROJECTOR_NAME as FAILURE_KNOWLEDGE_PROJECTOR_NAME,
    PROJECTOR_VERSION as FAILURE_KNOWLEDGE_PROJECTOR_VERSION,
    SOURCE_KIND as FAILURE_KNOWLEDGE_SOURCE_KIND,
    build_failure_diagnosis_items,
)
from app.services.knowledge_repository import (
    PostgresKnowledgeRepository,
)
from app.services.repository_factory import (
    create_backtest_repository,
)
from app.services.research_candidate_failure_diagnosis import (
    build_research_candidate_failure_diagnosis,
)
from app.services.research_feature_builder import (
    FEATURE_BUILDER_VERSION,
    FEATURE_REGISTRY_VERSION,
    build_candidate_feature_resolution,
    feature_registry_fingerprint,
    native_feature_registry_entries,
)
from app.services.research_ingestion import (
    delete_source_workdir,
    delete_stored_source,
    download_youtube_video,
    resolve_storage_key,
)
from app.services.research_media import (
    ResearchMediaError,
    expected_periodic_count,
    extract_audio_chunks,
    extract_periodic_frames,
    extract_scene_frames,
    extract_trigger_frames,
    transcript_trigger_points,
    transcribe_chunks,
)
from app.services.research_vision import (
    VISION_STATUS_ANALYZED,
    VISION_STATUS_CONTENT_FILTERED,
    ResearchVisionError,
    analyze_vision_batch_isolating_content_filter,
    build_segment_visual_summaries,
    is_vision_selected,
    select_vision_frames,
    vision_frame_outcome,
)
from app.services.research_rules import (
    RULE_FEATURE_SCHEMA_VERSION,
    ResearchRuleError,
    attach_reviews,
    build_evidence_bundle,
    build_reextraction_focus,
    candidate_record,
    concepts_by_segment,
    extract_rules_with_deepseek,
    parse_json_payload,
)
from app.services.research_document_analysis import (
    DOCUMENT_ANALYSIS_KIND_RULES,
    DOCUMENT_EXTRACTION_SYSTEM,
    DOCUMENT_RULES_MAX_OUTPUT_TOKENS,
    DOCUMENT_RULES_PROMPT_VERSION,
    apply_document_blockers,
    build_section_evidence,
    document_candidate_record,
    document_extraction_prompt,
    figures_by_section,
    is_document_source,
    SECTION_SPLIT_MAX_DEPTH,
    merge_section_results,
    section_fingerprint,
    section_index,
    section_part,
    section_results,
    split_section_text,
    validate_section_extraction,
)
from app.services.research_schema_reextraction import (
    INSUFFICIENT_SOURCE_EVIDENCE_REASON,
    REEXTRACTION_REASON_FEATURE_SPEC,
    REEXTRACTION_REASON_LEGACY_SCHEMA,
    has_terminal_insufficient_source_evidence,
    has_terminal_post_reextract_source_evidence_gap,
    should_force_provider_reextraction,
)
from app.services.research_repository import (
    PostgresResearchRepository,
    ResearchRepositoryError,
    failed_cleanup_cutoff,
)
from app.services.research_validation import (
    ResearchValidationError,
    validate_strategy_candidate,
)
from app.services.strategy_proposal import (
    PostgresStrategyProposalService,
    StrategyProposalError,
)
from app.workers.research_retry import (
    research_retry_delay_seconds,
)


_feature_registry_synced = False
_capability_registry_synced = False


async def _ensure_feature_registry(
    repository: PostgresResearchRepository,
) -> None:
    global _feature_registry_synced
    if _feature_registry_synced:
        return
    await repository.sync_feature_registry(
        entries=native_feature_registry_entries()
    )
    _feature_registry_synced = True


async def _ensure_capability_registry(
    repository: PostgresResearchRepository,
    settings,
    *,
    force: bool = False,
) -> dict | None:
    global _capability_registry_synced
    if _capability_registry_synced and not force:
        return None

    feature_registry_entries = (
        await repository.list_feature_registry()
    )
    historical_coverage = (
        await repository.list_historical_capability_coverage()
    )
    snapshot = build_capability_registry(
        settings=settings,
        feature_registry_entries=feature_registry_entries,
        historical_coverage=historical_coverage,
    )
    await repository.sync_capability_registry(
        snapshot=snapshot
    )
    _capability_registry_synced = True
    print(
        "[research] capability_registry_synced "
        f"capabilities={snapshot['capability_count']} "
        f"fingerprint={snapshot['registry_fingerprint'][:12]} "
        "execution_authority=false",
        flush=True,
    )
    return snapshot


async def _observe_capability_gaps(
    *,
    repository: PostgresResearchRepository,
    candidate_id: UUID,
    source_id: UUID | None,
    resolutions: list[dict],
    registry_snapshot: dict | None,
) -> None:
    if registry_snapshot is None:
        raise ResearchRepositoryError(
            "Capability registry snapshot missing during gap observation"
        )
    observations = build_capability_gap_observations(
        candidate_id=str(candidate_id),
        source_id=(
            str(source_id)
            if source_id is not None
            else None
        ),
        resolutions=resolutions,
        registry_snapshot=registry_snapshot,
    )
    await repository.sync_capability_gap_observations(
        observations=observations
    )
    counts = {
        "external_gap": 0,
        "internal_defect": 0,
        "resolved": 0,
    }
    for observation in observations:
        domain = str(
            observation.get("gap_domain") or ""
        )
        if domain in counts:
            counts[domain] += 1
    print(
        "[research] capability_gap_observed "
        f"candidate_id={candidate_id} "
        f"external={counts['external_gap']} "
        f"internal_defects={counts['internal_defect']} "
        f"resolved={counts['resolved']} "
        "proposal_generation=false "
        "capability_building=false "
        "execution_authority=false",
        flush=True,
    )


async def _apply_feature_builder(
    *,
    repository: PostgresResearchRepository,
    candidate: dict,
) -> tuple[dict, dict]:
    registry_entries = (
        await repository.list_verified_feature_registry()
    )
    result = build_candidate_feature_resolution(
        candidate,
        registry_entries=registry_entries,
    )
    updated = result["candidate"]
    candidate_id = UUID(
        str(updated["id"])
    )
    raw_source_id = updated.get(
        "research_source_id"
    )
    source_id = (
        UUID(str(raw_source_id))
        if raw_source_id
        else None
    )
    await repository.sync_feature_registry(
        entries=result["registry_entries"]
    )
    await repository.sync_feature_gaps(
        candidate_id=candidate_id,
        source_id=source_id,
        resolver_version=FEATURE_BUILDER_VERSION,
        registry_version=FEATURE_REGISTRY_VERSION,
        resolutions=result["resolutions"],
    )
    await repository.save_feature_builder_resolution(
        candidate_id=candidate_id,
        genome=updated.get("genome") or {},
        evidence=updated.get("evidence") or {},
    )
    return updated, result


async def _project_failure_diagnosis_knowledge(
    *,
    repository: PostgresResearchRepository,
    knowledge_repository: PostgresKnowledgeRepository,
    candidate: dict,
    diagnosis_id: UUID,
) -> dict:
    candidate_id = UUID(str(candidate["id"]))
    diagnosis = (
        await repository.get_candidate_failure_diagnosis(
            candidate_id=candidate_id
        )
    )
    if diagnosis is None:
        raise ResearchRepositoryError(
            "Persisted candidate failure diagnosis could not be reloaded"
        )
    if str(diagnosis.get("id") or "") != str(diagnosis_id):
        raise ResearchRepositoryError(
            "Reloaded candidate failure diagnosis identity changed"
        )

    source_fingerprint, run_key, items = (
        build_failure_diagnosis_items(
            diagnosis=diagnosis,
            candidate=candidate,
        )
    )
    persisted = await knowledge_repository.project_items(
        run_key=run_key,
        projector_name=FAILURE_KNOWLEDGE_PROJECTOR_NAME,
        projector_version=FAILURE_KNOWLEDGE_PROJECTOR_VERSION,
        source_kind=FAILURE_KNOWLEDGE_SOURCE_KIND,
        source_id=str(diagnosis_id),
        source_fingerprint=source_fingerprint,
        items=items,
    )
    closed_loop = None
    closed_loop_error = None
    try:
        closed_loop = await process_projection_for_closed_learning_loop(
            repository=knowledge_repository,
            projection_run_id=str(persisted["projection_run_id"]),
            queue_evolution=not bool(persisted.get("reused")),
        )
    except Exception as exc:
        closed_loop_error = f"{type(exc).__name__}: {exc}"
        print(
            "[research] candidate_failure_closed_loop_error "
            f"candidate_id={candidate_id} "
            f"diagnosis_id={diagnosis_id} "
            f"error={closed_loop_error} "
            "knowledge_projection_preserved=true "
            "execution_authority=false",
            flush=True,
        )
    result = {
        "candidate_id": str(candidate_id),
        "diagnosis_id": str(diagnosis_id),
        "knowledge_item_count": len(items),
        "closed_learning_loop": closed_loop,
        "closed_learning_loop_error": closed_loop_error,
        **persisted,
    }
    print(
        "[research] candidate_failure_knowledge_projected "
        f"candidate_id={candidate_id} "
        f"diagnosis_id={diagnosis_id} "
        f"items={len(items)} "
        f"projection_run_id={persisted['projection_run_id']} "
        f"reused={bool(persisted.get('reused'))} "
        "automatic_candidate_creation=false "
        "automatic_test_start=false "
        "execution_authority=false",
        flush=True,
    )
    return result


async def _persist_rejected_candidate_diagnosis(
    *,
    repository: PostgresResearchRepository,
    candidate: dict,
    validation_summary: dict,
    knowledge_repository: PostgresKnowledgeRepository | None = None,
) -> bool:
    candidate_id = UUID(str(candidate["id"]))
    checkpointing = (
        validation_summary.get("checkpointing")
        if isinstance(
            validation_summary.get("checkpointing"),
            dict,
        )
        else {}
    )
    fingerprint = str(
        checkpointing.get("fingerprint") or ""
    )
    if not fingerprint:
        print(
            "[research] candidate_failure_diagnosis_skipped "
            f"candidate_id={candidate_id} "
            "reason=no_validation_checkpoint_fingerprint "
            "validation_result_preserved=true "
            "execution_authority=false",
            flush=True,
        )
        return False

    persisted_candidate = {
        **candidate,
        "status": "rejected",
        "validation_summary": validation_summary,
    }
    checkpoints = await repository.get_validation_checkpoints(
        candidate_id=candidate_id,
        validation_fingerprint=fingerprint,
    )
    result = build_research_candidate_failure_diagnosis(
        candidate=persisted_candidate,
        checkpoint_rows=checkpoints,
    )
    diagnosis_id = (
        await repository.save_candidate_failure_diagnosis(
            candidate_id=candidate_id,
            validation_fingerprint=fingerprint,
            summary=result["summary"],
            recommendations=result["recommendations"],
        )
    )
    print(
        "[research] candidate_failure_diagnosis "
        f"candidate_id={candidate_id} "
        f"diagnosis_id={diagnosis_id} "
        "status=completed "
        "recommendations="
        f"{len(result['recommendations'])} "
        "automatic_strategy_mutation=false "
        "execution_authority=false",
        flush=True,
    )

    try:
        if knowledge_repository is None:
            database_url = str(
                getattr(repository, "database_url", "") or ""
            ).strip()
            if not database_url:
                raise ResearchRepositoryError(
                    "DATABASE_URL missing for automatic failure "
                    "knowledge projection"
                )
            knowledge_repository = PostgresKnowledgeRepository(
                database_url=database_url
            )

        await _project_failure_diagnosis_knowledge(
            repository=repository,
            knowledge_repository=knowledge_repository,
            candidate=persisted_candidate,
            diagnosis_id=diagnosis_id,
        )
    except Exception as exc:
        print(
            "[research] candidate_failure_knowledge_error "
            f"candidate_id={candidate_id} "
            f"diagnosis_id={diagnosis_id} "
            f"error={type(exc).__name__}: {exc} "
            "diagnosis_preserved=true "
            "validation_result_preserved=true "
            "repair_path=backfill_knowledge_failure_diagnosis "
            "execution_authority=false",
            flush=True,
        )

    return True


async def _process_capability_repair_steps(
    *,
    repository: PostgresResearchRepository,
    settings,
    worker_id: str,
) -> int:
    """Capability Center: follow one AI repair job, else at most one
    automatic AI analysis. Both default off; failures never stop the
    research cycle."""
    try:
        handled = await process_capability_repair(
            research_repository=repository,
            settings=settings,
            worker_id=f"{worker_id}-capability-repair",
        )
        if handled:
            return handled
        return await process_capability_auto_diagnosis(
            research_repository=repository,
            settings=settings,
            owner_user_id=(
                settings.capability_auto_diagnosis_owner_user_id.strip() or None
            ),
            providers=AIProviderClient(settings),
        )
    except Exception as exc:
        print(
            f"[research] capability_repair_error={str(exc)[:300]} "
            "execution_authority=false",
            flush=True,
        )
        return 0


async def _process_capability_remediation(
    *,
    repository: PostgresResearchRepository,
    settings,
) -> int:
    row = (
        await repository.get_next_operator_approved_capability_remediation()
    )
    if row is None:
        return 0

    decision = evaluate_capability_remediation(row)
    feature_key = str(
        row.get("normalized_feature_key") or ""
    )

    if decision["decision"] != "REOPEN_AND_REEXTRACT":
        result = {
            "status": "BLOCKED",
            "reason_code": decision["reason_code"],
            "reason": decision["reason_code"],
            "feature_key": feature_key,
            "queued": False,
        }
        event = build_capability_remediation_event(
            decision=decision,
            event_type="remediation_blocked",
            result=result,
        )
        await repository.append_capability_remediation_event(event=event)
        print(
            "[research] capability_remediation_blocked "
            f"candidate_id={decision.get('candidate_id')} "
            f"reason={decision['reason_code']} "
            "execution_authority=false",
            flush=True,
        )
        return 1

    queue_result = await repository.queue_schema_reextraction(
        candidate_id=UUID(str(decision["candidate_id"])),
        target_schema_version=RULE_FEATURE_SCHEMA_VERSION,
        reason=REEXTRACTION_REASON_FEATURE_SPEC,
        max_attempts=settings.research_max_reextraction_attempts,
        allow_same_schema=True,
        capability_approval_request_fingerprint=str(
            decision["request_fingerprint"]
        ),
    )
    queue_reason = str(queue_result.get("reason") or "unknown")

    if queue_result.get("queued") is True:
        event_type = "remediation_queued"
        status = "QUEUED"
    elif queue_reason in {
        "approval_already_consumed",
        "already_queued",
    }:
        event_type = "remediation_noop"
        status = "NO_ACTION"
    else:
        event_type = "remediation_blocked"
        status = "BLOCKED"

    event = build_capability_remediation_event(
        decision=decision,
        event_type=event_type,
        result={
            **queue_result,
            "status": status,
            "reason": queue_reason,
            "feature_key": feature_key,
        },
    )
    await repository.append_capability_remediation_event(event=event)

    print(
        "[research] capability_remediation "
        f"candidate_id={decision.get('candidate_id')} "
        f"request={decision.get('request_fingerprint')} "
        f"status={status} "
        f"reason={queue_reason} "
        f"lifecycle_reopened="
        f"{bool(queue_result.get('lifecycle_reopened'))} "
        "execution_authority=false",
        flush=True,
    )
    return 1


async def _process_feature_builder_backlog(
    *,
    repository: PostgresResearchRepository,
    settings,
) -> int:
    legacy = (
        await repository.get_next_legacy_spec_ready_candidate(
            current_schema_version=RULE_FEATURE_SCHEMA_VERSION,
        )
    )
    if legacy is not None:
        candidate_id = UUID(str(legacy["id"]))
        result = await repository.queue_schema_reextraction(
            candidate_id=candidate_id,
            target_schema_version=RULE_FEATURE_SCHEMA_VERSION,
            reason=REEXTRACTION_REASON_LEGACY_SCHEMA,
            max_attempts=settings.research_max_reextraction_attempts,
        )
        reason = str(result.get("reason") or "unknown")
        if result.get("queued"):
            print(
                "[research] schema_reextract_queued "
                f"candidate_id={candidate_id} "
                "from_schema="
                f"{result.get('original_schema_version') or 'unknown'} "
                f"to_schema={RULE_FEATURE_SCHEMA_VERSION} "
                f"attempt={result.get('attempt_number')} "
                f"max_attempts={settings.research_max_reextraction_attempts} "
                f"reason={reason} "
                "execution_authority=false",
                flush=True,
            )
            return 1
        if reason == "attempts_exhausted":
            print(
                "[research] schema_reextract_exhausted "
                f"candidate_id={candidate_id} "
                f"target_schema={RULE_FEATURE_SCHEMA_VERSION} "
                f"attempts={result.get('attempt_number')} "
                "source_evidence_status=insufficient_source_evidence "
                "execution_authority=false",
                flush=True,
            )
            return 1

    registry_entries = (
        await repository.list_verified_feature_registry()
    )
    registry_fingerprint = (
        feature_registry_fingerprint(
            registry_entries
        )
    )
    candidate = (
        await repository.get_next_needs_feature_candidate(
            registry_fingerprint=registry_fingerprint,
            builder_version=FEATURE_BUILDER_VERSION,
        )
    )
    if candidate is None:
        return 0

    updated, result = await _apply_feature_builder(
        repository=repository,
        candidate=candidate,
    )
    capability_snapshot = await _ensure_capability_registry(
        repository,
        settings,
        force=True,
    )
    candidate_id = UUID(str(updated["id"]))
    source_id = UUID(
        str(updated["research_source_id"])
    )
    await _observe_capability_gaps(
        repository=repository,
        candidate_id=candidate_id,
        source_id=source_id,
        resolutions=result["resolutions"],
        registry_snapshot=capability_snapshot,
    )
    summary = result["summary"]

    if result["ready_for_revalidation"]:
        await repository.requeue_feature_resolved_candidate(
            candidate_id=candidate_id,
            source_id=source_id,
            genome=updated.get("genome") or {},
            evidence=updated.get("evidence") or {},
            builder_summary=summary,
        )
        print(
            "[research] feature_builder_resolved "
            f"candidate_id={candidate_id} "
            "automatic_revalidation=true "
            f"adapters={summary.get('resolved_adapter_count', 0)}",
            flush=True,
        )
    else:
        statuses = sorted(
            {
                str(item.get("status") or "")
                for item in result["resolutions"]
                if isinstance(item, dict)
            }
        )
        completed_feature_reextracts = (
            await repository.count_completed_schema_reextractions(
                source_id=source_id,
                target_schema_version=RULE_FEATURE_SCHEMA_VERSION,
                reason=REEXTRACTION_REASON_FEATURE_SPEC,
            )
        )
        unimplemented_source_gap = (
            has_terminal_insufficient_source_evidence(
                extraction_schema_version=updated.get(
                    "extraction_schema_version"
                ),
                current_schema_version=RULE_FEATURE_SCHEMA_VERSION,
                resolutions=result["resolutions"],
            )
        )
        needs_forced_reextract = (
            "reextract_required" in statuses
            or unimplemented_source_gap
        )
        post_reextract_terminal = (
            has_terminal_post_reextract_source_evidence_gap(
                extraction_schema_version=updated.get(
                    "extraction_schema_version"
                ),
                current_schema_version=RULE_FEATURE_SCHEMA_VERSION,
                completed_feature_reextract_attempts=(
                    completed_feature_reextracts
                ),
                resolutions=result["resolutions"],
            )
        )
        if post_reextract_terminal:
            if "reextract_required" in statuses:
                terminal_reason = (
                    "no_source_grounded_history_spec_"
                    "after_forced_reextract"
                )
                terminal_policy = (
                    "post_reextract_no_source_grounding"
                )
            else:
                terminal_reason = (
                    "no_deterministic_feature_spec_"
                    "after_forced_reextract"
                )
                terminal_policy = (
                    "post_reextract_no_deterministic_spec"
                )
            terminal_summary = {
                **summary,
                "post_reextract_terminal": {
                    "reason": terminal_reason,
                    "completed_feature_reextract_attempts": (
                        completed_feature_reextracts
                    ),
                },
            }
            saved = (
                await repository.mark_candidate_insufficient_source_evidence(
                    candidate_id=candidate_id,
                    builder_summary=terminal_summary,
                    extraction_schema_version=(
                        RULE_FEATURE_SCHEMA_VERSION
                    ),
                )
            )
            if saved:
                print(
                    "[research] feature_builder_terminal "
                    f"candidate_id={candidate_id} "
                    f"reason={INSUFFICIENT_SOURCE_EVIDENCE_REASON} "
                    f"schema={RULE_FEATURE_SCHEMA_VERSION} "
                    f"terminal_policy={terminal_policy} "
                    "post_reextract_attempts="
                    f"{completed_feature_reextracts} "
                    "automatic_reextract=false "
                    "execution_authority=false",
                    flush=True,
                )
        elif needs_forced_reextract:
            reextract = await repository.queue_schema_reextraction(
                candidate_id=candidate_id,
                target_schema_version=RULE_FEATURE_SCHEMA_VERSION,
                reason=REEXTRACTION_REASON_FEATURE_SPEC,
                max_attempts=settings.research_max_reextraction_attempts,
                allow_same_schema=True,
            )
            reextract_reason = str(
                reextract.get("reason") or "unknown"
            )
            if reextract.get("queued"):
                print(
                    "[research] feature_builder_reextract "
                    f"candidate_id={candidate_id} "
                    "automatic_reextract=true "
                    f"schema={RULE_FEATURE_SCHEMA_VERSION} "
                    f"attempt={reextract.get('attempt_number')} "
                    "max_attempts="
                    f"{settings.research_max_reextraction_attempts}",
                    flush=True,
                )
            elif reextract_reason == "attempts_exhausted":
                print(
                    "[research] feature_builder_terminal "
                    f"candidate_id={candidate_id} "
                    f"reason={INSUFFICIENT_SOURCE_EVIDENCE_REASON} "
                    f"schema={RULE_FEATURE_SCHEMA_VERSION} "
                    f"attempts={reextract.get('attempt_number')} "
                    "automatic_reextract=false "
                    "execution_authority=false",
                    flush=True,
                )
            else:
                print(
                    "[research] feature_builder_reextract_skipped "
                    f"candidate_id={candidate_id} "
                    f"reason={reextract_reason} "
                    f"schema={RULE_FEATURE_SCHEMA_VERSION} "
                    "execution_authority=false",
                    flush=True,
                )
        else:
            pending_summary = {
                **summary,
                "completed_feature_reextract_attempts_seen": (
                    completed_feature_reextracts
                ),
            }
            pending_evidence = (
                updated.get("evidence")
                if isinstance(updated.get("evidence"), dict)
                else {}
            )
            await repository.save_feature_builder_resolution(
                candidate_id=candidate_id,
                genome=updated.get("genome") or {},
                evidence={
                    **pending_evidence,
                    "feature_builder": pending_summary,
                },
            )
            print(
                "[research] feature_builder_pending "
                f"candidate_id={candidate_id} "
                "automatic_revalidation=false "
                "statuses="
                f"{','.join(statuses) if statuses else 'none'}",
                flush=True,
            )

    return 1


def _frame_payload(frame) -> dict:
    return {
        "frame_kind": frame.frame_kind,
        "frame_index": frame.frame_index,
        "timestamp_seconds": frame.timestamp_seconds,
        "storage_key": frame.storage_key,
        "trigger_terms": frame.trigger_terms,
        "scene_score": frame.scene_score,
        "metadata": {},
    }


async def _process_ingest(
    *,
    repository: PostgresResearchRepository,
    settings,
    worker_id: str,
) -> int:
    claimed = await repository.claim_ingest_job(
        worker_id=worker_id,
        lease_minutes=(
            settings.research_worker_lease_minutes
        ),
    )
    if claimed is None:
        return 0

    job = claimed["job"]
    source = claimed["source"]
    job_id = UUID(str(job["id"]))
    source_id = UUID(str(source["id"]))
    attempt = int(job["attempt_count"])

    try:
        stored = await asyncio.to_thread(
            download_youtube_video,
            source_url=str(source["source_url"]),
            data_dir=settings.research_data_dir,
            source_id=source_id,
            max_bytes=settings.research_max_upload_bytes,
        )
        await repository.complete_download(
            job_id=job_id,
            source_id=source_id,
            storage_key=stored.storage_key,
            content_sha256=stored.content_sha256,
            size_bytes=stored.size_bytes,
            title=stored.title,
            duration_seconds=stored.duration_seconds,
            mime_type=stored.mime_type,
        )
        print(
            "[research] downloaded "
            f"job_id={job_id} "
            f"bytes={stored.size_bytes}",
            flush=True,
        )
        return 1
    except Exception as exc:
        status = await repository.fail_or_retry_job(
            job_id=job_id,
            source_id=source_id,
            error=f"{type(exc).__name__}: {exc}",
            retry_delay_seconds=research_retry_delay_seconds(attempt),
            retry_status="queued",
        )
        if status == "failed":
            await asyncio.to_thread(
                delete_source_workdir,
                data_dir=settings.research_data_dir,
                source_id=source_id,
                area="downloads",
            )
        print(
            "[research] ingest_error "
            f"job_id={job_id} "
            f"status={status} "
            f"error={type(exc).__name__}: {exc}",
            flush=True,
        )
        return 0


async def _process_transcription(
    *,
    repository: PostgresResearchRepository,
    settings,
    worker_id: str,
) -> int:
    claimed = await repository.claim_transcription_job(
        worker_id=worker_id,
        lease_minutes=(
            settings.research_worker_lease_minutes
        ),
    )
    if claimed is None:
        return 0

    job = claimed["job"]
    source = claimed["source"]
    job_id = UUID(str(job["id"]))
    source_id = UUID(str(source["id"]))
    attempt = int(job["attempt_count"])
    storage_key = str(
        source.get("storage_key") or ""
    )
    if not storage_key:
        await repository.fail_or_retry_job(
            job_id=job_id,
            source_id=source_id,
            error="Research source has no stored video",
            retry_delay_seconds=research_retry_delay_seconds(attempt),
            retry_status="ready_for_analysis",
        )
        return 0

    video_path = resolve_storage_key(
        settings.research_data_dir,
        storage_key,
    )

    try:
        chunks = await asyncio.to_thread(
            extract_audio_chunks,
            video_path=video_path,
            data_dir=settings.research_data_dir,
            source_id=source_id,
            chunk_seconds=(
                settings.research_audio_chunk_seconds
            ),
            timeout=settings.research_media_timeout_seconds,
        )
        result = await transcribe_chunks(
            chunks=chunks,
            api_key=settings.openai_api_key,
            model=settings.research_transcription_model,
            timeout_seconds=(
                settings.research_transcription_timeout_seconds
            ),
        )
        await repository.save_transcription(
            job_id=job_id,
            source_id=source_id,
            segments=[
                {
                    "segment_index": segment.segment_index,
                    "start_seconds": segment.start_seconds,
                    "end_seconds": segment.end_seconds,
                    "transcript": segment.transcript,
                    "metadata": segment.metadata,
                }
                for segment in result.segments
            ],
            duration_seconds=result.duration_seconds,
            language=result.language,
            provider="openai",
            model=settings.research_transcription_model,
            cost_usd=result.cost_usd,
            chunk_count=result.chunk_count,
        )
        print(
            "[research] transcribed "
            f"job_id={job_id} "
            f"segments={len(result.segments)} "
            f"chunks={result.chunk_count} "
            f"cost_usd={result.cost_usd}",
            flush=True,
        )
        return 1
    except Exception as exc:
        status = await repository.fail_or_retry_job(
            job_id=job_id,
            source_id=source_id,
            error=f"{type(exc).__name__}: {exc}",
            retry_delay_seconds=research_retry_delay_seconds(attempt),
            retry_status="ready_for_analysis",
        )
        print(
            "[research] transcription_error "
            f"job_id={job_id} "
            f"status={status} "
            f"error={type(exc).__name__}: {exc}",
            flush=True,
        )
        return 0
    finally:
        await asyncio.to_thread(
            delete_source_workdir,
            data_dir=settings.research_data_dir,
            source_id=source_id,
            area="audio",
        )


async def _process_frames(
    *,
    repository: PostgresResearchRepository,
    settings,
    worker_id: str,
) -> int:
    claimed = await repository.claim_scene_job(
        worker_id=worker_id,
        lease_minutes=(
            settings.research_worker_lease_minutes
        ),
    )
    if claimed is None:
        return 0

    job = claimed["job"]
    source = claimed["source"]
    job_id = UUID(str(job["id"]))
    source_id = UUID(str(source["id"]))
    attempt = int(job["attempt_count"])
    storage_key = str(
        source.get("storage_key") or ""
    )
    if not storage_key:
        await repository.fail_or_retry_job(
            job_id=job_id,
            source_id=source_id,
            error="Research source has no stored video",
            retry_delay_seconds=research_retry_delay_seconds(attempt),
            retry_status="ready_for_analysis",
        )
        return 0

    video_path = resolve_storage_key(
        settings.research_data_dir,
        storage_key,
    )

    try:
        transcript_segments = (
            await repository.get_transcript_segments(
                job_id=job_id
            )
        )
        duration = float(
            source.get("duration_seconds") or 0
        )
        periodic_limit = (
            expected_periodic_count(
                duration_seconds=duration,
                every_seconds=(
                    settings.research_periodic_frame_seconds
                ),
                max_frames=(
                    settings.research_max_periodic_frames
                ),
            )
            if duration > 0
            else settings.research_max_periodic_frames
        )

        scene_frames = await asyncio.to_thread(
            extract_scene_frames,
            video_path=video_path,
            data_dir=settings.research_data_dir,
            source_id=source_id,
            threshold=settings.research_scene_threshold,
            max_frames=settings.research_max_scene_frames,
            width=settings.research_frame_width,
            timeout=settings.research_media_timeout_seconds,
        )
        periodic_frames = await asyncio.to_thread(
            extract_periodic_frames,
            video_path=video_path,
            data_dir=settings.research_data_dir,
            source_id=source_id,
            every_seconds=(
                settings.research_periodic_frame_seconds
            ),
            max_frames=periodic_limit,
            width=settings.research_frame_width,
            timeout=settings.research_media_timeout_seconds,
        )
        trigger_points = transcript_trigger_points(
            transcript_segments,
            max_frames=(
                settings.research_max_trigger_frames
            ),
        )
        trigger_frames = await asyncio.to_thread(
            extract_trigger_frames,
            video_path=video_path,
            data_dir=settings.research_data_dir,
            source_id=source_id,
            points=trigger_points,
            width=settings.research_frame_width,
            timeout=settings.research_media_timeout_seconds,
        )

        frames = [
            *scene_frames,
            *periodic_frames,
            *trigger_frames,
        ]
        await repository.save_frames(
            job_id=job_id,
            source_id=source_id,
            frames=[
                _frame_payload(frame)
                for frame in frames
            ],
        )
        print(
            "[research] frames_ready "
            f"job_id={job_id} "
            f"scene={len(scene_frames)} "
            f"periodic={len(periodic_frames)} "
            f"trigger={len(trigger_frames)}",
            flush=True,
        )
        return 1
    except Exception as exc:
        await asyncio.to_thread(
            delete_source_workdir,
            data_dir=settings.research_data_dir,
            source_id=source_id,
            area="frames",
        )
        status = await repository.fail_or_retry_job(
            job_id=job_id,
            source_id=source_id,
            error=f"{type(exc).__name__}: {exc}",
            retry_delay_seconds=research_retry_delay_seconds(attempt),
            retry_status="ready_for_analysis",
        )
        print(
            "[research] frame_error "
            f"job_id={job_id} "
            f"status={status} "
            f"error={type(exc).__name__}: {exc}",
            flush=True,
        )
        return 0


async def _process_vision(
    *,
    repository: PostgresResearchRepository,
    settings,
    worker_id: str,
) -> int:
    claimed = await repository.claim_vision_job(
        worker_id=worker_id,
        lease_minutes=(
            settings.research_worker_lease_minutes
        ),
    )
    if claimed is None:
        return 0

    job = claimed["job"]
    source = claimed["source"]
    job_id = UUID(str(job["id"]))
    source_id = UUID(str(source["id"]))
    attempt = int(job["attempt_count"])

    try:
        frames = await repository.get_vision_frames(
            job_id=job_id
        )
        if not frames:
            raise ResearchVisionError(
                "Research job has no extracted frames"
            )

        has_selection = all(
            isinstance(frame.get("metadata"), dict)
            and isinstance(
                frame["metadata"].get(
                    "vision_selection"
                ),
                dict,
            )
            for frame in frames
        )

        if not has_selection:
            selection = await asyncio.to_thread(
                select_vision_frames,
                frames,
                data_dir=settings.research_data_dir,
                max_frames=(
                    settings.research_vision_max_frames
                ),
                max_trigger_frames=(
                    settings.research_vision_max_trigger_frames
                ),
                max_scene_frames=(
                    settings.research_vision_max_scene_frames
                ),
                minimum_spacing_seconds=(
                    settings.research_vision_min_spacing_seconds
                ),
            )
            if not selection.selected:
                raise ResearchVisionError(
                    "No usable frames survived vision selection"
                )
            await repository.mark_vision_selection(
                job_id=job_id,
                decisions=selection.decisions,
            )
            frames = await repository.get_vision_frames(
                job_id=job_id
            )

        selected = [
            frame
            for frame in frames
            if is_vision_selected(frame)
        ]
        # A selected frame is pending only while it has neither terminal
        # outcome: analyzed by the vision model or provider_content_filtered.
        pending = [
            frame
            for frame in selected
            if vision_frame_outcome(frame) == "pending"
        ]
        if not selected:
            raise ResearchVisionError(
                "Research vision selection contains no frames"
            )

        transcript_segments = (
            await repository.get_transcript_segments(
                job_id=job_id
            )
        )
        providers = AIProviderClient(settings)
        vision_spec = resolve_model_spec("vision", settings)

        async def save_analyzed(
            batch,
            analyses,
            result,
        ) -> None:
            await repository.save_vision_batch(
                job_id=job_id,
                analyses=analyses,
                provider=result.provider,
                model=result.model,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
                cached_tokens=result.cached_tokens,
                cost_usd=(
                    result.estimated_cost_usd
                ),
            )
            print(
                "[research] vision_batch "
                f"job_id={job_id} "
                f"frames={len(batch)} "
                f"cost_usd={result.estimated_cost_usd}",
                flush=True,
            )

        async def save_content_filtered(
            frame,
            exc,
        ) -> None:
            provider = exc.provider or vision_spec.provider
            await repository.mark_vision_content_filtered(
                job_id=job_id,
                frame_id=int(frame["id"]),
                provider=provider,
                model=exc.model or vision_spec.model,
                status_code=exc.status_code,
                provider_message=str(exc),
            )
            print(
                "[research] vision_content_filtered "
                f"job_id={job_id} "
                f"frame_id={int(frame['id'])} "
                f"provider={provider} "
                f"reason={exc.reason} "
                "terminal=true",
                flush=True,
            )

        batch_size = (
            settings.research_vision_batch_size
        )
        for offset in range(
            0,
            len(pending),
            batch_size,
        ):
            batch = pending[
                offset:offset + batch_size
            ]
            stats = (
                await analyze_vision_batch_isolating_content_filter(
                    providers=providers,
                    frames=batch,
                    transcript_segments=(
                        transcript_segments
                    ),
                    data_dir=(
                        settings.research_data_dir
                    ),
                    on_analyzed=save_analyzed,
                    on_content_filtered=save_content_filtered,
                )
            )
            if stats.content_filtered_calls:
                print(
                    "[research] vision_batch_isolated "
                    f"job_id={job_id} "
                    f"frames={len(batch)} "
                    f"provider_calls={stats.provider_calls} "
                    f"analyzed={stats.analyzed_frames} "
                    "content_filtered="
                    f"{len(stats.content_filtered_frame_ids)}",
                    flush=True,
                )

        finished_frames = (
            await repository.get_vision_frames(
                job_id=job_id
            )
        )
        finished_selected = [
            frame
            for frame in finished_frames
            if is_vision_selected(frame)
        ]
        analyzed_selected = [
            frame
            for frame in finished_selected
            if vision_frame_outcome(frame)
            == VISION_STATUS_ANALYZED
        ]
        content_filtered_selected = [
            frame
            for frame in finished_selected
            if vision_frame_outcome(frame)
            == VISION_STATUS_CONTENT_FILTERED
        ]
        if (
            len(analyzed_selected)
            + len(content_filtered_selected)
            != len(selected)
        ):
            raise ResearchVisionError(
                "Not all selected vision frames were analyzed"
            )

        # Only genuinely analyzed frames contribute visual evidence; the
        # transcript stays the evidence for content-filtered frames.
        summaries = (
            build_segment_visual_summaries(
                transcript_segments,
                analyzed_selected,
            )
        )
        model = vision_spec.model
        await repository.complete_vision(
            job_id=job_id,
            source_id=source_id,
            segment_summaries=summaries,
            selected_count=len(selected),
            analyzed_count=len(
                analyzed_selected
            ),
            content_filtered_count=len(
                content_filtered_selected
            ),
            skipped_count=(
                len(finished_frames)
                - len(selected)
            ),
            model=model,
        )
        print(
            "[research] vision_ready "
            f"job_id={job_id} "
            f"selected={len(selected)} "
            f"analyzed={len(analyzed_selected)} "
            f"content_filtered={len(content_filtered_selected)} "
            f"skipped={len(finished_frames) - len(selected)} "
            f"segment_summaries={len(summaries)} "
            "transcript_only="
            f"{str(not analyzed_selected).lower()}",
            flush=True,
        )
        return 1
    except Exception as exc:
        status = await repository.fail_or_retry_job(
            job_id=job_id,
            source_id=source_id,
            error=f"{type(exc).__name__}: {exc}",
            retry_delay_seconds=research_retry_delay_seconds(attempt),
            retry_status="ready_for_analysis",
        )
        print(
            "[research] vision_error "
            f"job_id={job_id} "
            f"status={status} "
            f"error={type(exc).__name__}: {exc}",
            flush=True,
        )
        return 0


async def _process_rule_extraction(
    *,
    repository: PostgresResearchRepository,
    settings,
    worker_id: str,
) -> int:
    claimed = await repository.claim_rule_extraction_job(
        worker_id=worker_id,
        lease_minutes=(
            settings.research_worker_lease_minutes
        ),
    )
    if claimed is None:
        return 0

    job = claimed["job"]
    source = claimed["source"]
    if is_document_source(source):
        # PDF/EPUB: one call per section with checkpoints and a cost
        # reservation (docs/research-document-books.md).
        return await _process_document_rule_extraction(
            repository=repository,
            settings=settings,
            worker_id=worker_id,
            job=job,
            source=source,
            providers=AIProviderClient(settings),
        )
    job_id = UUID(str(job["id"]))
    source_id = UUID(str(source["id"]))
    attempt = int(job["attempt_count"])

    try:
        segments = await repository.get_transcript_segments(
            job_id=job_id
        )
        if not segments:
            raise ResearchRuleError(
                "Research job has no transcript segments"
            )

        metadata = (
            source.get("metadata")
            if isinstance(
                source.get("metadata"),
                dict,
            )
            else {}
        )
        input_metadata = (
            metadata.get("input")
            if isinstance(
                metadata.get("input"),
                dict,
            )
            else {}
        )
        source_notes = (
            str(
                input_metadata.get(
                    "manual_text"
                )
                or ""
            )
            if str(
                source.get("source_type")
                or ""
            ) == "upload"
            else ""
        )
        evidence_bundle = build_evidence_bundle(
            segments,
            max_chars=(
                settings.research_rule_max_evidence_chars
            ),
            source_notes=source_notes,
        )
        valid_indexes = {
            int(segment["segment_index"])
            for segment in segments
        }
        providers = AIProviderClient(settings)

        queued_reextraction = (
            await repository.get_queued_schema_reextraction(
                source_id=source_id,
                target_schema_version=RULE_FEATURE_SCHEMA_VERSION,
            )
        )
        force_provider_extraction = (
            should_force_provider_reextraction(
                queued_reextraction
            )
        )
        reextraction_focus: dict = {}
        if (
            force_provider_extraction
            and isinstance(queued_reextraction, dict)
            and queued_reextraction.get("trigger_candidate_id")
        ):
            trigger_candidate = await repository.get_strategy_candidate(
                candidate_id=UUID(
                    str(
                        queued_reextraction[
                            "trigger_candidate_id"
                        ]
                    )
                )
            )
            reextraction_focus = build_reextraction_focus(
                trigger_candidate
            )

        extracted = metadata.get(
            "rule_extraction_deepseek"
        )
        if (
            force_provider_extraction
            or not isinstance(extracted, dict)
            or extracted.get(
                "feature_schema_version"
            )
            != RULE_FEATURE_SCHEMA_VERSION
        ):
            extracted, result = (
                await extract_rules_with_deepseek(
                    providers=providers,
                    evidence_bundle=evidence_bundle,
                    valid_segment_indexes=(
                        valid_indexes
                    ),
                    max_candidates=(
                        settings.research_rule_max_candidates
                    ),
                    reextraction_focus=reextraction_focus,
                )
            )
            await repository.save_rule_provider_output(
                job_id=job_id,
                source_id=source_id,
                metadata_key=(
                    "rule_extraction_deepseek"
                ),
                payload=extracted,
                provider=result.provider,
                model=result.model,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
                cached_tokens=result.cached_tokens,
                cost_usd=(
                    result.estimated_cost_usd
                ),
                purpose=(
                    "research_rule_extraction"
                ),
            )
            print(
                "[research] rules_extracted "
                f"job_id={job_id} "
                f"concepts={len(extracted.get('concepts') or [])} "
                f"candidates={len(extracted.get('candidates') or [])} "
                f"cost_usd={result.estimated_cost_usd} "
                "forced_reextract="
                f"{str(force_provider_extraction).lower()} "
                "focused_features="
                f"{len(reextraction_focus.get('features') or [])}",
                flush=True,
            )

        review = {
            "reviews": {},
            "source_notes": [
                "Kimi review runs independently and is advisory only."
            ],
        }

        finalized = attach_reviews(
            extracted,
            review,
        )
        concepts = (
            finalized.get("concepts")
            or []
        )
        candidates = [
            candidate_record(
                source_id=source_id,
                candidate_index=index,
                candidate=candidate,
                concepts=concepts,
                source_summary=str(
                    finalized.get(
                        "source_summary"
                    )
                    or ""
                ),
            )
            for index, candidate in enumerate(
                finalized.get("candidates")
                or []
            )
        ]

        await repository.save_segment_concepts(
            job_id=job_id,
            concepts_by_segment=(
                concepts_by_segment(
                    concepts
                )
            ),
        )
        await repository.save_strategy_candidates(
            source_id=source_id,
            candidates=candidates,
        )

        adapter_eligible_count = sum(
            1
            for candidate in (
                finalized.get("candidates")
                or []
            )
            if candidate.get(
                "eligible_for_rule_adapter"
            )
        )
        await repository.complete_rule_extraction(
            job_id=job_id,
            source_id=source_id,
            candidate_count=len(candidates),
            adapter_eligible_count=(
                adapter_eligible_count
            ),
            concept_count=len(concepts),
            review_status=(
                "pending"
                if candidates
                and settings.research_rule_review_enabled
                and ai_role_provider_configured(
                    settings,
                    "research_rules_critic",
                )
                else "skipped"
            ),
        )
        completed_reextractions = (
            await repository.complete_schema_reextraction(
                source_id=source_id,
                target_schema_version=RULE_FEATURE_SCHEMA_VERSION,
            )
        )
        if completed_reextractions:
            print(
                "[research] schema_reextract_completed "
                f"source_id={source_id} "
                f"schema={RULE_FEATURE_SCHEMA_VERSION} "
                "execution_authority=false",
                flush=True,
            )
        print(
            "[research] rules_ready "
            f"job_id={job_id} "
            f"candidates={len(candidates)} "
            f"adapter_eligible={adapter_eligible_count} "
            f"concepts={len(concepts)}",
            flush=True,
        )
        return 1
    except Exception as exc:
        status = await repository.fail_or_retry_job(
            job_id=job_id,
            source_id=source_id,
            error=f"{type(exc).__name__}: {exc}",
            retry_delay_seconds=research_retry_delay_seconds(attempt),
            retry_status="ready_for_analysis",
        )
        if status == "failed":
            await repository.fail_schema_reextraction(
                source_id=source_id,
                target_schema_version=RULE_FEATURE_SCHEMA_VERSION,
                error=f"{type(exc).__name__}: {exc}",
            )
        print(
            "[research] rule_error "
            f"job_id={job_id} "
            f"status={status} "
            f"error={type(exc).__name__}: {exc}",
            flush=True,
        )
        return 0


def next_utc_midnight(now: datetime | None = None) -> datetime:
    current = now or datetime.now(timezone.utc)
    current = current.astimezone(timezone.utc)
    return datetime(
        current.year,
        current.month,
        current.day,
        tzinfo=timezone.utc,
    ) + timedelta(days=1)


def _document_progress_pct(done: int, total: int) -> int:
    if total <= 0:
        return 70
    return min(89, 70 + int(20 * done / total))


async def _call_document_part(
    *,
    repository,
    providers,
    settings,
    spec,
    job_id: UUID,
    source_id: UUID,
    analysis_id,
    part_segment: dict,
    section_figures: dict,
    user_notes: str,
    reextraction_focus,
    fingerprint: str,
    document_detail,
    done: int,
    total: int,
    now=None,
) -> dict:
    """One research_rules call for a whole section or one part of it.

    Returns {"status": "ok", "result": ...}, {"status": "truncated"} when the
    answer hit the output-token limit (its cost is recorded; the caller
    splits the text), or {"status": "stopped"} when a cost cap paused or
    failed the job (already persisted; the stage returns). Other failures
    are recorded on the section and raised to the job retry path."""
    index = section_index(part_segment)
    evidence = build_section_evidence(
        part_segment,
        figures=section_figures,
        user_notes=user_notes,
        max_chars=settings.research_rule_max_evidence_chars,
    )
    prompt = document_extraction_prompt(
        evidence_bundle=evidence,
        max_candidates=settings.research_rule_max_candidates,
        reextraction_focus=reextraction_focus,
    )
    amount = max_cost_usd(
        spec=spec,
        input_tokens=max_input_tokens_for(DOCUMENT_EXTRACTION_SYSTEM, prompt),
        output_tokens=DOCUMENT_RULES_MAX_OUTPUT_TOKENS,
    )
    hold = await repository.reserve_document_section_cost(
        analysis_id=analysis_id,
        source_id=source_id,
        amount=amount,
        daily_limit=settings.research_document_daily_cost_limit_usd,
        source_limit=settings.research_document_max_source_cost_usd,
    )
    if not hold["reserved"]:
        reason = str(hold.get("reason") or "not_reserved")
        if reason == "daily_cost_cap":
            resume_at = next_utc_midnight(now)
            await repository.pause_document_job_for_budget(
                job_id=job_id,
                source_id=source_id,
                available_at=resume_at,
                progress_detail=await document_detail(
                    "paused_budget",
                    resume_at=resume_at.isoformat(),
                    daily_used_usd=str(hold.get("daily_used")),
                    daily_limit_usd=str(hold.get("daily_limit")),
                    next_call_max_cost_usd=str(amount),
                ),
            )
            print(
                "[research] document_paused_budget "
                f"job_id={job_id} sections_done={done}/{total} "
                f"resume_at={resume_at.isoformat()}",
                flush=True,
            )
            return {"status": "stopped"}
        if reason == "source_cost_cap":
            error = (
                "Document source AI cost cap reached: "
                f"{hold.get('source_used')} USD used, the next "
                f"call may cost up to {amount} USD, cap "
                f"{hold.get('source_limit')} USD "
                "(RESEARCH_DOCUMENT_MAX_SOURCE_COST_USD); "
                f"{done} of {total} sections analysed"
            )
            await repository.fail_document_job(
                job_id=job_id,
                source_id=source_id,
                error=error,
                progress_detail=await document_detail(
                    "source_cost_cap",
                    source_used_usd=str(hold.get("source_used")),
                    source_limit_usd=str(hold.get("source_limit")),
                ),
            )
            print(
                "[research] document_source_cost_cap "
                f"job_id={job_id} sections_done={done}/{total}",
                flush=True,
            )
            return {"status": "stopped"}
        raise ResearchRuleError(
            f"Document section {index} cost could not be reserved: {reason}"
        )

    try:
        result = await providers.call(
            role="research_rules",
            system=DOCUMENT_EXTRACTION_SYSTEM,
            prompt=prompt,
            reasoning_effort_override="low",
            max_output_tokens_override=DOCUMENT_RULES_MAX_OUTPUT_TOKENS,
        )
    except AIBudgetBlockedError as exc:
        # Refused before any request: nothing can have been charged.
        await repository.fail_document_section(
            analysis_id=analysis_id,
            reserved_amount=amount,
            unsettled=False,
            error=f"{type(exc).__name__}: {exc}",
        )
        raise
    except BaseException as exc:
        # Timeout, provider error or cancellation: a charge cannot be ruled
        # out, so the reservation stays counted as spent.
        await repository.fail_document_section(
            analysis_id=analysis_id,
            reserved_amount=amount,
            unsettled=True,
            error=f"{type(exc).__name__}: {exc}",
        )
        raise

    usage = {
        "provider": result.provider,
        "model": result.model,
        "input_tokens": result.input_tokens,
        "output_tokens": result.output_tokens,
        "cached_tokens": result.cached_tokens,
        "cost_usd": result.estimated_cost_usd,
    }
    if result.finish_reason == "length":
        # The answer was cut at the output-token limit: record its real cost
        # and let the caller split the text instead of retrying the same call.
        await repository.record_document_section_call(
            analysis_id=analysis_id,
            job_id=job_id,
            reserved_amount=amount,
            usage=usage,
        )
        return {"status": "truncated"}
    try:
        section_result = validate_section_extraction(
            parse_json_payload(result.text),
            segment=part_segment,
            figures=section_figures,
            user_notes=user_notes,
            max_candidates=settings.research_rule_max_candidates,
        )
        section_result["analysis_fingerprint"] = fingerprint
        part_label = (part_segment.get("metadata") or {}).get("analysis_part")
        if part_label:
            section_result["analysis_part"] = part_label
    except Exception as exc:
        await repository.fail_document_section(
            analysis_id=analysis_id,
            reserved_amount=amount,
            unsettled=False,
            error=f"{type(exc).__name__}: {exc}",
            job_id=job_id,
            usage=usage,
        )
        raise
    await repository.record_document_section_call(
        analysis_id=analysis_id,
        job_id=job_id,
        reserved_amount=amount,
        usage=usage,
    )
    return {"status": "ok", "result": section_result}


async def _process_document_rule_extraction(
    *,
    repository,
    settings,
    worker_id: str,
    job: dict,
    source: dict,
    providers,
    now=None,
) -> int:
    """Section-by-section rule extraction for a PDF/EPUB source.

    docs/research-document-books.md: every section without a completed row
    for its current fingerprint gets one research_rules call, preceded by a
    cost reservation and followed by deterministic citation/parameter
    validation. The lease is renewed after every section (heartbeat), so a
    long book keeps it; a lost lease stops the run without completing. After
    the last section the deterministic merge feeds the existing candidate
    persistence and the job continues to backtest_candidates unchanged.
    """
    job_id = UUID(str(job["id"]))
    source_id = UUID(str(source["id"]))
    attempt = int(job["attempt_count"])
    kind = DOCUMENT_ANALYSIS_KIND_RULES

    try:
        segments = await repository.get_transcript_segments(
            job_id=job_id
        )
        if not segments:
            raise ResearchRuleError(
                "Research document job has no sections"
            )
        frames = await repository.get_vision_frames(job_id=job_id)
        figures = figures_by_section(segments, frames)
        metadata = (
            source.get("metadata")
            if isinstance(source.get("metadata"), dict)
            else {}
        )
        input_metadata = (
            metadata.get("input")
            if isinstance(metadata.get("input"), dict)
            else {}
        )
        document_metadata = (
            metadata.get("document")
            if isinstance(metadata.get("document"), dict)
            else {}
        )
        user_notes = str(input_metadata.get("manual_text") or "")
        spec = get_model_spec("research_rules")

        queued_reextraction = (
            await repository.get_queued_schema_reextraction(
                source_id=source_id,
                target_schema_version=RULE_FEATURE_SCHEMA_VERSION,
            )
        )
        force_provider_extraction = should_force_provider_reextraction(
            queued_reextraction
        )
        reextraction_focus: dict = {}
        reextraction_token = None
        if force_provider_extraction and isinstance(
            queued_reextraction, dict
        ):
            # A forced re-extraction must re-read the sections, so it gets
            # its own fingerprint instead of reusing completed rows.
            reextraction_token = str(queued_reextraction.get("id") or "")
            if queued_reextraction.get("trigger_candidate_id"):
                trigger_candidate = await repository.get_strategy_candidate(
                    candidate_id=UUID(
                        str(queued_reextraction["trigger_candidate_id"])
                    )
                )
                reextraction_focus = build_reextraction_focus(
                    trigger_candidate
                )

        await repository.settle_stale_document_reservations(
            source_id=source_id,
            analysis_kind=kind,
        )
        rows = await repository.list_document_section_analyses(
            source_id=source_id,
            analysis_kind=kind,
        )
        # completed and skipped are terminal for a fingerprint: reused on
        # resume, never sent to the provider again.
        completed_rows = {
            (int(row["segment_index"]), str(row["analysis_fingerprint"])): row
            for row in rows
            if str(row.get("status")) in ("completed", "skipped")
            and isinstance(row.get("result"), dict)
        }

        total = len(segments)
        done = 0
        results: list[dict] = []
        skipped_sections: list[int] = []

        def reuse(row: dict) -> None:
            results.extend(section_results(row["result"]))
            if str(row.get("status")) == "skipped":
                skipped_sections.append(int(row["segment_index"]))

        async def document_detail(status: str, **extra) -> dict:
            progress = await repository.get_document_section_progress(
                source_id=source_id,
                analysis_kind=kind,
            )
            return {
                "document": {
                    "status": status,
                    "sections_done": done,
                    "sections_total": total,
                    "cost_usd": str(progress["cost_usd"]),
                    **extra,
                }
            }

        async def heartbeat(status: str, pct: int | None = None) -> bool:
            return await repository.heartbeat_document_job(
                job_id=job_id,
                worker_id=worker_id,
                lease_minutes=settings.research_worker_lease_minutes,
                progress_pct=(
                    _document_progress_pct(done, total)
                    if pct is None
                    else pct
                ),
                progress_detail=await document_detail(status),
            )

        for segment in segments:
            index = section_index(segment)
            section_figures = figures.get(index, {})
            fingerprint = section_fingerprint(
                segment,
                model=spec.model,
                figures=section_figures,
                reextraction_token=reextraction_token,
            )
            reused = completed_rows.get((index, fingerprint))
            if reused is not None:
                reuse(reused)
                done += 1
                continue

            analysis = await repository.get_or_create_document_section_analysis(
                source_id=source_id,
                segment_index=index,
                analysis_kind=kind,
                analysis_fingerprint=fingerprint,
            )
            analysis_id = analysis["id"]
            if str(analysis.get("status")) in (
                "completed",
                "skipped",
            ) and isinstance(analysis.get("result"), dict):
                reuse(analysis)
                done += 1
                continue

            # A section is sent whole; if the answer hits the output-token
            # limit it is split in two at a paragraph boundary and each half
            # is analysed on its own (at most SECTION_SPLIT_MAX_DEPTH levels).
            # Every call is reserved, recorded and released individually.
            pending_parts: list[tuple[dict, int, str]] = [(segment, 0, "1/1")]
            part_results: list[dict] = []
            section_skipped_reason: str | None = None
            while pending_parts:
                part_segment, depth, label = pending_parts.pop(0)
                outcome = await _call_document_part(
                    repository=repository,
                    providers=providers,
                    settings=settings,
                    spec=spec,
                    job_id=job_id,
                    source_id=source_id,
                    analysis_id=analysis_id,
                    part_segment=part_segment,
                    section_figures=section_figures,
                    user_notes=user_notes,
                    reextraction_focus=reextraction_focus,
                    fingerprint=fingerprint,
                    document_detail=document_detail,
                    done=done,
                    total=total,
                    now=now,
                )
                if outcome["status"] == "stopped":
                    return 0
                if outcome["status"] == "ok":
                    part_results.append(outcome["result"])
                    continue
                halves = (
                    split_section_text(str(part_segment.get("transcript") or ""))
                    if depth < SECTION_SPLIT_MAX_DEPTH
                    else None
                )
                if halves is None:
                    section_skipped_reason = (
                        "output_token_limit: the smallest part of this section "
                        "still exceeded the output-token limit"
                    )
                    break
                print(
                    "[research] document_section_split "
                    f"job_id={job_id} section={index} part={label} "
                    f"depth={depth + 1}",
                    flush=True,
                )
                pending_parts[0:0] = [
                    (section_part(segment, halves[0], f"{label}.a"), depth + 1, f"{label}.a"),
                    (section_part(segment, halves[1], f"{label}.b"), depth + 1, f"{label}.b"),
                ]

            stored = (
                part_results[0]
                if len(part_results) == 1 and section_skipped_reason is None
                else {"segment_index": index, "parts": part_results}
            )
            await repository.finish_document_section(
                analysis_id=analysis_id,
                status="skipped" if section_skipped_reason else "completed",
                result=stored,
                error=section_skipped_reason,
            )
            results.extend(part_results)
            if section_skipped_reason:
                skipped_sections.append(index)
            done += 1
            print(
                "[research] document_section_done "
                f"job_id={job_id} section={index} "
                f"sections_done={done}/{total} parts={len(part_results)} "
                f"skipped={bool(section_skipped_reason)}",
                flush=True,
            )
            if not await heartbeat("analyzing"):
                print(
                    "[research] document_lease_lost "
                    f"job_id={job_id} sections_done={done}/{total}",
                    flush=True,
                )
                return 0

        if done != total:
            raise ResearchRuleError(
                f"Document rule extraction is incomplete: {done} of {total} "
                "sections analysed"
            )

        merged = merge_section_results(
            results,
            max_candidates=settings.research_document_max_candidates,
            document_title=str(document_metadata.get("title") or ""),
        )
        merged["document_sections"] = {
            "sections_total": total,
            "sections_analysed": total - len(skipped_sections),
            # Sections whose smallest part still exceeded the output limit:
            # the book is reported as incomplete, never as fully analysed.
            "sections_skipped": sorted(set(skipped_sections)),
            "analysis_complete": not skipped_sections,
            "prompt_version": DOCUMENT_RULES_PROMPT_VERSION,
            "model": spec.model,
        }
        await repository.save_document_rule_extraction(
            source_id=source_id,
            payload=merged,
        )
        finalized = attach_reviews(
            merged,
            {
                "reviews": {},
                "source_notes": [
                    "Critic review runs independently and is advisory only."
                ],
            },
        )
        final_candidates = [
            apply_document_blockers(candidate)
            for candidate in (finalized.get("candidates") or [])
        ]
        concepts = finalized.get("concepts") or []
        segments_by_index = {
            section_index(segment): segment for segment in segments
        }
        records = [
            document_candidate_record(
                source=source,
                candidate_index=position,
                candidate=candidate,
                concepts=concepts,
                source_summary=str(finalized.get("source_summary") or ""),
                segments_by_index=segments_by_index,
            )
            for position, candidate in enumerate(final_candidates)
        ]
        await repository.save_segment_concepts(
            job_id=job_id,
            concepts_by_segment=concepts_by_segment(concepts),
        )
        await repository.save_strategy_candidates(
            source_id=source_id,
            candidates=records,
        )
        adapter_eligible_count = sum(
            1
            for candidate in final_candidates
            if candidate.get("eligible_for_rule_adapter")
        )
        hypothesis_count = sum(
            1
            for record in records
            if record["evidence"].get("kind") == "hypothesis"
        )
        if not await heartbeat("completed", pct=90):
            print(
                "[research] document_lease_lost "
                f"job_id={job_id} before_completion=true",
                flush=True,
            )
            return 0
        await repository.complete_rule_extraction(
            job_id=job_id,
            source_id=source_id,
            candidate_count=len(records),
            adapter_eligible_count=adapter_eligible_count,
            concept_count=len(concepts),
            review_status=(
                "pending"
                if records
                and settings.research_rule_review_enabled
                and ai_role_provider_configured(
                    settings,
                    "research_rules_critic",
                )
                else "skipped"
            ),
        )
        completed_reextractions = (
            await repository.complete_schema_reextraction(
                source_id=source_id,
                target_schema_version=RULE_FEATURE_SCHEMA_VERSION,
            )
        )
        if completed_reextractions:
            print(
                "[research] schema_reextract_completed "
                f"source_id={source_id} "
                f"schema={RULE_FEATURE_SCHEMA_VERSION} "
                "execution_authority=false",
                flush=True,
            )
        print(
            "[research] document_rules_ready "
            f"job_id={job_id} sections={total} "
            f"candidates={len(records)} "
            f"hypotheses={hypothesis_count} "
            f"adapter_eligible={adapter_eligible_count} "
            "dropped_by_cap="
            f"{merged['document_merge']['candidates_dropped_by_cap']}",
            flush=True,
        )
        return 1
    except Exception as exc:
        status = await repository.fail_or_retry_job(
            job_id=job_id,
            source_id=source_id,
            error=f"{type(exc).__name__}: {exc}",
            retry_delay_seconds=research_retry_delay_seconds(attempt),
            retry_status="ready_for_analysis",
        )
        if status == "failed":
            await repository.fail_schema_reextraction(
                source_id=source_id,
                target_schema_version=RULE_FEATURE_SCHEMA_VERSION,
                error=f"{type(exc).__name__}: {exc}",
            )
        print(
            "[research] document_rule_error "
            f"job_id={job_id} "
            f"status={status} "
            f"error={type(exc).__name__}: {exc}",
            flush=True,
        )
        return 0


async def _process_candidate_validation(
    *,
    repository: PostgresResearchRepository,
    settings,
    worker_id: str,
) -> int:
    claimed = await repository.claim_candidate_validation_job(
        worker_id=worker_id,
        lease_minutes=settings.research_worker_lease_minutes,
    )
    if claimed is None:
        return 0

    job = claimed["job"]
    source = claimed["source"]
    job_id = UUID(str(job["id"]))
    source_id = UUID(str(source["id"]))
    attempt = int(job["attempt_count"])

    try:
        candidates = await repository.get_strategy_candidates(
            source_id=source_id
        )
        targets = [
            item
            for item in candidates
            if str(item.get("status")) == "queued_backtest"
        ]
        backtest_repository = create_backtest_repository(
            settings
        )

        validated = 0
        needs_feature = 0
        rejected = 0
        for index, candidate in enumerate(
            targets,
            start=1,
        ):
            candidate, feature_result = (
                await _apply_feature_builder(
                    repository=repository,
                    candidate=candidate,
                )
            )
            candidate_id = UUID(str(candidate["id"]))
            feature_summary = feature_result[
                "summary"
            ]
            await repository.update_strategy_candidate_validation(
                candidate_id=candidate_id,
                status="backtesting",
                validation_summary={
                    "validation_version": (
                        "research-validation-v1"
                    ),
                    "stage": "historical_preflight",
                    "provider_calls": 0,
                    "paper_promotion_allowed": False,
                    "feature_builder": (
                        feature_summary
                    ),
                },
            )
            resumed_checkpoint_count = 0

            async def report_candidate_progress(
                detail: dict,
            ) -> None:
                nonlocal resumed_checkpoint_count
                if detail.get("resumed_from_checkpoint"):
                    resumed_checkpoint_count = max(
                        resumed_checkpoint_count,
                        int(
                            detail.get("checkpoint_count")
                            or 1
                        ),
                    )
                local_fraction = float(
                    detail.get("fraction") or 0.0
                )
                local_fraction = max(
                    0.0,
                    min(1.0, local_fraction),
                )
                candidate_total = max(1, len(targets))
                overall_fraction = (
                    (index - 1) + local_fraction
                ) / candidate_total
                progress = 82 + int(
                    16 * overall_fraction
                )
                progress_detail = {
                    **detail,
                    "candidate_id": str(candidate_id),
                    "candidate_index": index,
                    "candidate_total": len(targets),
                }
                if resumed_checkpoint_count:
                    progress_detail[
                        "resumed_from_checkpoint"
                    ] = True
                    progress_detail[
                        "checkpoint_count"
                    ] = resumed_checkpoint_count
                await repository.update_validation_job_progress(
                    job_id=job_id,
                    status="backtesting",
                    progress_pct=min(98, progress),
                    progress_detail=progress_detail,
                )

            status, summary = await validate_strategy_candidate(
                candidate=candidate,
                settings=settings,
                backtest_repository=backtest_repository,
                progress_callback=report_candidate_progress,
                checkpoint_repository=repository,
            )
            await repository.update_strategy_candidate_validation(
                candidate_id=candidate_id,
                status=status,
                validation_summary=summary,
            )
            if status == "rejected":
                try:
                    await _persist_rejected_candidate_diagnosis(
                        repository=repository,
                        candidate=candidate,
                        validation_summary=summary,
                    )
                except Exception as exc:
                    print(
                        "[research] candidate_failure_diagnosis_error "
                        f"candidate_id={candidate_id} "
                        f"error={type(exc).__name__}: {exc} "
                        "validation_result_preserved=true",
                        flush=True,
                    )
            if status == "validated":
                validated += 1
            elif status == "needs_feature":
                needs_feature += 1
            else:
                rejected += 1

            progress = 82 + int(
                16 * index / max(1, len(targets))
            )
            await repository.update_validation_job_progress(
                job_id=job_id,
                status="validating",
                progress_pct=progress,
                progress_detail={
                    "phase": "candidate_complete",
                    "candidate_id": str(candidate_id),
                    "candidate_index": index,
                    "candidate_total": len(targets),
                    "candidate_status": status,
                },
            )
            checkpointing = (
                summary.get("checkpointing")
                if isinstance(
                    summary.get("checkpointing"),
                    dict,
                )
                else {}
            )
            reused_preflights = int(
                checkpointing.get("reused_preflights") or 0
            )
            reused_windows = int(
                checkpointing.get("reused_windows") or 0
            )
            if reused_preflights or reused_windows:
                print(
                    "[research] validation_resumed "
                    f"candidate_id={candidate_id} "
                    f"preflights={reused_preflights} "
                    f"windows={reused_windows} "
                    "resumed_from_checkpoint=true",
                    flush=True,
                )

            eligibility = (
                summary.get("challenger_eligibility")
                if isinstance(
                    summary.get("challenger_eligibility"),
                    dict,
                )
                else {}
            )
            checks = (
                eligibility.get("checks")
                if isinstance(eligibility.get("checks"), dict)
                else {}
            )
            failed_checks = [
                name
                for name, value in checks.items()
                if isinstance(value, dict)
                and value.get("passed") is False
            ]
            validation_reason = str(
                summary.get("rejection_reason")
                or eligibility.get("reason")
                or "none"
            )
            print(
                "[research] candidate_validated "
                f"candidate_id={candidate_id} "
                f"status={status} "
                "challenger_eligible="
                f"{bool(eligibility.get('eligible'))} "
                f"reason={validation_reason} "
                "failed_checks="
                f"{','.join(failed_checks) if failed_checks else 'none'}",
                flush=True,
            )

        completion = {
            "validation_version": "research-validation-v1",
            "candidate_count": len(targets),
            "validated": validated,
            "needs_feature": needs_feature,
            "rejected": rejected,
            "provider_calls": 0,
            "paper_promotion_allowed": False,
        }
        await repository.complete_candidate_validation(
            job_id=job_id,
            source_id=source_id,
            summary=completion,
        )
        print(
            "[research] validation_complete "
            f"job_id={job_id} "
            f"candidates={len(targets)} "
            f"validated={validated} "
            f"needs_feature={needs_feature} "
            f"rejected={rejected}",
            flush=True,
        )
        return 1
    except Exception as exc:
        status = await repository.fail_or_retry_job(
            job_id=job_id,
            source_id=source_id,
            error=f"{type(exc).__name__}: {exc}",
            retry_delay_seconds=research_retry_delay_seconds(attempt),
            retry_status="ready_for_analysis",
        )
        print(
            "[research] validation_error "
            f"job_id={job_id} "
            f"status={status} "
            f"error={type(exc).__name__}: {exc}",
            flush=True,
        )
        return 0


async def run_research_ingest_cycle() -> dict[str, int]:
    settings = get_settings()
    if not settings.research_learning_enabled:
        return {
            "ingested": 0,
            "transcribed": 0,
            "framed": 0,
            "visualized": 0,
            "rules_extracted": 0,
            "capability_remediations": 0,
            "capability_repairs": 0,
            "features_built": 0,
            "candidates_validated": 0,
            "challengers_created": 0,
            "cleaned": 0,
            "recovered": 0,
        }

    repository = PostgresResearchRepository(
        database_url=settings.database_url
    )
    await _ensure_feature_registry(
        repository
    )
    await _ensure_capability_registry(
        repository,
        settings,
    )
    recovered = await repository.release_expired_leases()
    worker_id = (
        f"{socket.gethostname()}-research"
    )

    ingested = await _process_ingest(
        repository=repository,
        settings=settings,
        worker_id=worker_id,
    )
    transcribed = 0
    framed = 0
    visualized = 0
    rules_extracted = 0

    if not ingested:
        transcribed = await _process_transcription(
            repository=repository,
            settings=settings,
            worker_id=worker_id,
        )
    if not ingested and not transcribed:
        framed = await _process_frames(
            repository=repository,
            settings=settings,
            worker_id=worker_id,
        )
    if (
        not ingested
        and not transcribed
        and not framed
    ):
        visualized = await _process_vision(
            repository=repository,
            settings=settings,
            worker_id=worker_id,
        )
    if (
        not ingested
        and not transcribed
        and not framed
        and not visualized
    ):
        rules_extracted = (
            await _process_rule_extraction(
                repository=repository,
                settings=settings,
                worker_id=worker_id,
            )
        )

    candidates_validated = 0
    if (
        not settings.research_isolated_runner_enabled
        and not ingested
        and not transcribed
        and not framed
        and not visualized
        and not rules_extracted
    ):
        candidates_validated = (
            await _process_candidate_validation(
                repository=repository,
                settings=settings,
                worker_id=worker_id,
            )
        )

    capability_remediations = 0
    if (
        not ingested
        and not transcribed
        and not framed
        and not visualized
        and not rules_extracted
        and not candidates_validated
    ):
        capability_remediations = (
            await _process_capability_remediation(
                repository=repository,
                settings=settings,
            )
        )

    features_built = 0
    if (
        not ingested
        and not transcribed
        and not framed
        and not visualized
        and not rules_extracted
        and not candidates_validated
        and not capability_remediations
    ):
        features_built = (
            await _process_feature_builder_backlog(
                repository=repository,
                settings=settings,
            )
        )

    challengers_created = 0
    if (
        not ingested
        and not transcribed
        and not framed
        and not visualized
        and not rules_extracted
        and not candidates_validated
        and not capability_remediations
    ):
        proposal_service = PostgresStrategyProposalService(
            database_url=settings.database_url
        )
        proposal = (
            await proposal_service.create_next_validated_candidate()
        )
        if proposal is not None:
            challengers_created = int(
                bool(proposal.get("created"))
            )
            print(
                "[research] challenger_created "
                f"candidate_id={proposal['candidate_id']} "
                f"strategy_version_id={proposal['strategy_version_id']} "
                f"challenger_id={proposal['challenger_id']} "
                f"created={proposal['created']} "
                "execution_authority=false",
                flush=True,
            )

    capability_repairs = 0
    if (
        not ingested
        and not transcribed
        and not framed
        and not visualized
        and not rules_extracted
        and not candidates_validated
        and not capability_remediations
        and not features_built
    ):
        capability_repairs = await _process_capability_repair_steps(
            repository=repository,
            settings=settings,
            worker_id=worker_id,
        )

    cleaned = 0
    cleanup_rows = await repository.get_sources_due_cleanup(
        failed_before=failed_cleanup_cutoff(
            settings.research_failed_retention_hours
        ),
    )
    for source in cleanup_rows:
        storage_key = source.get("storage_key")
        if not storage_key:
            continue
        # Defence in depth: the selection already excludes kept sources;
        # a kept original (every document source) is never deleted here.
        if (
            source.get("retention_mode") == "keep_source"
            or source.get("source_type") == "document"
        ):
            continue
        source_id = UUID(str(source["id"]))
        try:
            await asyncio.to_thread(
                delete_stored_source,
                data_dir=settings.research_data_dir,
                storage_key=str(storage_key),
            )
            for area in (
                "audio",
                "frames",
                "tmp",
            ):
                await asyncio.to_thread(
                    delete_source_workdir,
                    data_dir=settings.research_data_dir,
                    source_id=source_id,
                    area=area,
                )
            await repository.mark_source_deleted(
                source_id=source_id
            )
            cleaned += 1
        except Exception as exc:
            print(
                "[research] cleanup_error "
                f"source_id={source_id} "
                f"error={type(exc).__name__}: {exc}",
                flush=True,
            )

    return {
        "ingested": ingested,
        "transcribed": transcribed,
        "framed": framed,
        "visualized": visualized,
        "rules_extracted": rules_extracted,
        "capability_remediations": capability_remediations,
        "capability_repairs": capability_repairs,
        "features_built": features_built,
        "candidates_validated": candidates_validated,
        "challengers_created": challengers_created,
        "cleaned": cleaned,
        "recovered": recovered,
    }


async def run_forever() -> None:
    settings = get_settings()
    worker_id = f"{socket.gethostname()}-research"
    recovered_on_start = 0
    if settings.research_learning_enabled:
        repository = PostgresResearchRepository(
            database_url=settings.database_url
        )
        recovered_on_start = await repository.release_worker_leases(
            worker_id=worker_id
        )
        if repair_agent_enabled(settings):
            try:
                await PostgresCapabilityRepairRepository(
                    database_url=settings.database_url
                ).release_worker_leases(
                    worker_id=f"{worker_id}-capability-repair"
                )
            except Exception as exc:
                print(
                    f"[research] capability_repair_lease_release_error={exc}",
                    flush=True,
                )

    print(
        "[research] started "
        f"enabled={settings.research_learning_enabled} "
        f"poll_seconds={settings.research_worker_poll_seconds} "
        f"data_dir={settings.research_data_dir} "
        f"transcription_model={settings.research_transcription_model} "
        f"restart_recovered={recovered_on_start}",
        flush=True,
    )

    while True:
        try:
            result = await run_research_ingest_cycle()
            if settings.research_learning_enabled:
                print(
                    "[research] cycle "
                    f"ingested={result['ingested']} "
                    f"transcribed={result['transcribed']} "
                    f"framed={result['framed']} "
                    f"visualized={result['visualized']} "
                    f"rules={result['rules_extracted']} "
                    f"remediations={result['capability_remediations']} "
                    f"repairs={result['capability_repairs']} "
                    f"features={result['features_built']} "
                    f"validation={result['candidates_validated']} "
                    f"challengers={result['challengers_created']} "
                    f"cleaned={result['cleaned']} "
                    f"recovered={result['recovered']}",
                    flush=True,
                )
        except (
            ResearchRepositoryError,
            ResearchMediaError,
            ResearchVisionError,
            ResearchRuleError,
            ResearchValidationError,
            StrategyProposalError,
        ) as exc:
            print(
                f"[research] processing_error={exc}",
                flush=True,
            )
        except Exception as exc:
            print(
                f"[research] unexpected_error={exc}",
                flush=True,
            )

        await asyncio.sleep(
            settings.research_worker_poll_seconds
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run one research processing cycle and exit",
    )
    args = parser.parse_args()

    if args.once:
        result = asyncio.run(
            run_research_ingest_cycle()
        )
        print(
            "[research] once "
            f"ingested={result['ingested']} "
            f"transcribed={result['transcribed']} "
            f"framed={result['framed']} "
            f"visualized={result['visualized']} "
            f"rules={result['rules_extracted']} "
            f"remediations={result['capability_remediations']} "
            f"features={result['features_built']} "
            f"validation={result['candidates_validated']} "
            f"challengers={result['challengers_created']} "
            f"cleaned={result['cleaned']} "
            f"recovered={result['recovered']}",
            flush=True,
        )
        return

    asyncio.run(run_forever())


if __name__ == "__main__":
    main()
