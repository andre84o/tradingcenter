from __future__ import annotations

import argparse
import asyncio
import socket
from uuid import UUID

from app.ai.catalog import get_model_spec
from app.ai.providers import (
    AIProviderClient,
    ai_role_provider_configured,
)
from app.config import get_settings
from app.services.research_repository import (
    PostgresResearchRepository,
    ResearchRepositoryError,
)
from app.services.research_rules import (
    RULE_FEATURE_SCHEMA_VERSION,
    ResearchRuleError,
    attach_reviews,
    build_evidence_bundle,
    candidate_record,
    review_is_complete,
    review_rules_with_critic,
)
from app.services.research_document_analysis import (
    build_document_review_evidence,
    figures_by_section,
    is_document_source,
)
from app.workers.research_retry import (
    research_retry_delay_seconds,
)


async def run_review_cycle() -> int:
    settings = get_settings()
    if (
        not settings.research_learning_enabled
        or not settings.research_rule_review_enabled
        or not ai_role_provider_configured(
            settings,
            "research_rules_critic",
        )
    ):
        return 0

    repository = PostgresResearchRepository(
        database_url=settings.database_url
    )
    worker_id = (
        f"{socket.gethostname()}-research-review"
    )
    claimed = await repository.claim_rule_review_job(
        worker_id=worker_id,
        lease_minutes=(
            settings.research_worker_lease_minutes
        ),
    )
    if claimed is None:
        return 0

    source = claimed["source"]
    source_id = UUID(str(source["id"]))
    job_id = UUID(str(claimed["job_id"]))
    attempt = int(
        claimed["attempt_count"]
    )

    try:
        metadata = (
            source.get("metadata")
            if isinstance(
                source.get("metadata"),
                dict,
            )
            else {}
        )
        extracted = metadata.get(
            "rule_extraction_deepseek"
        )
        if not isinstance(extracted, dict):
            raise ResearchRuleError(
                "DeepSeek extraction is missing for research critic review"
            )

        candidate_count = len(
            extracted.get("candidates") or []
        )
        if candidate_count == 0:
            await repository.complete_rule_review(
                source_id=source_id
            )
            print(
                "[research-review] skipped "
                f"job_id={job_id} candidates=0",
                flush=True,
            )
            return 1

        review = metadata.get(
            "rule_extraction_critic"
        )
        if not isinstance(review, dict):
            review = metadata.get(
                "rule_extraction_kimi"
            )
        if not (
            isinstance(review, dict)
            and review.get(
                "feature_schema_version"
            )
            == RULE_FEATURE_SCHEMA_VERSION
            and review_is_complete(
                review,
                candidate_count=candidate_count,
            )
        ):
            segments = (
                await repository.get_transcript_segments(
                    job_id=job_id
                )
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
            if is_document_source(source):
                # Books: only the sections the candidates cite, never a
                # silently truncated book (docs/research-document-books.md).
                frames = await repository.get_vision_frames(
                    job_id=job_id
                )
                evidence_bundle = build_document_review_evidence(
                    extracted,
                    segments=segments,
                    figures=figures_by_section(segments, frames),
                    user_notes=str(
                        input_metadata.get("manual_text") or ""
                    ),
                    max_chars=(
                        settings.research_rule_max_evidence_chars
                    ),
                )
            else:
                evidence_bundle = build_evidence_bundle(
                    segments,
                    max_chars=(
                        settings.research_rule_max_evidence_chars
                    ),
                    source_notes=source_notes,
                )
            providers = AIProviderClient(settings)
            review, result = (
                await review_rules_with_critic(
                    providers=providers,
                    extracted=extracted,
                    evidence_bundle=evidence_bundle,
                )
            )
            await repository.save_rule_provider_output(
                job_id=job_id,
                source_id=source_id,
                metadata_key=(
                    "rule_extraction_critic"
                ),
                payload=review,
                provider=result.provider,
                model=result.model,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
                cached_tokens=result.cached_tokens,
                cost_usd=(
                    result.estimated_cost_usd
                ),
                purpose=(
                    "research_rule_review"
                ),
            )
            print(
                "[research-review] provider_done "
                f"job_id={job_id} "
                f"reviews={len(review.get('reviews') or {})} "
                f"cost_usd={result.estimated_cost_usd}",
                flush=True,
            )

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
        await repository.save_candidate_reviews(
            candidates=candidates
        )
        await repository.complete_rule_review(
            source_id=source_id
        )
        print(
            "[research-review] completed "
            f"job_id={job_id} "
            f"reviews={candidate_count}",
            flush=True,
        )
        return 1
    except Exception as exc:
        status = await repository.fail_rule_review(
            source_id=source_id,
            error=f"{type(exc).__name__}: {exc}",
            retry_delay_seconds=research_retry_delay_seconds(
                attempt
            ),
        )
        print(
            "[research-review] error "
            f"job_id={job_id} "
            f"status={status} "
            f"error={type(exc).__name__}: {exc}",
            flush=True,
        )
        return 0


async def run_forever() -> None:
    settings = get_settings()
    critic_spec = get_model_spec("research_rules_critic")
    critic_configured = ai_role_provider_configured(
        settings,
        "research_rules_critic",
    )
    print(
        "[research-review] started "
        f"enabled={settings.research_learning_enabled} "
        f"critic_provider={critic_spec.provider} "
        f"critic_model={critic_spec.model} "
        f"critic_configured={critic_configured} "
        f"poll_seconds={settings.research_worker_poll_seconds}",
        flush=True,
    )
    while True:
        try:
            reviewed = await run_review_cycle()
            if settings.research_learning_enabled:
                print(
                    "[research-review] cycle "
                    f"reviewed={reviewed}",
                    flush=True,
                )
        except (
            ResearchRepositoryError,
            ResearchRuleError,
        ) as exc:
            print(
                f"[research-review] processing_error={exc}",
                flush=True,
            )
        except Exception as exc:
            print(
                f"[research-review] unexpected_error={exc}",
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
        help="Run one research rule critic review cycle and exit",
    )
    args = parser.parse_args()

    if args.once:
        reviewed = asyncio.run(
            run_review_cycle()
        )
        print(
            "[research-review] once "
            f"reviewed={reviewed}",
            flush=True,
        )
        return

    asyncio.run(run_forever())


if __name__ == "__main__":
    main()
