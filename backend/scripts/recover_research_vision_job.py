"""Explicitly requeue ONE Research job that FAILED at analyze_visuals.

Dry-run by default; pass --apply to write. There is deliberately no option to
select several jobs or all failed jobs. Media, transcript segments, extracted
frames and terminal vision results (analyzed or provider_content_filtered) are
kept; only the job status/lease/attempts and the source status are reset so
the research worker resumes at analyze_visuals with the pending frames.
No PAPER/LIVE, Risk Guard or Champion state is touched.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any
from uuid import UUID

from app.config import get_settings
from app.services.research_ingestion import resolve_storage_key
from app.services.research_repository import (
    PostgresResearchRepository,
    ResearchRepositoryError,
)
from app.services.research_vision_recovery import (
    ResearchVisionRecoveryError,
    plan_vision_job_recovery,
)


def _frame_file_exists(data_dir: str):
    def exists(storage_key: str) -> bool:
        try:
            return resolve_storage_key(data_dir, storage_key).is_file()
        except Exception:
            return False

    return exists


async def run(
    *,
    job_id: UUID,
    apply: bool,
    data_dir: str | None = None,
    repository: PostgresResearchRepository | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    repository = repository or PostgresResearchRepository(
        database_url=settings.database_url
    )
    state = await repository.get_vision_recovery_state(job_id=job_id)
    plan = plan_vision_job_recovery(
        job_id=job_id,
        state=state,
        frame_file_exists=_frame_file_exists(
            data_dir or settings.research_data_dir
        ),
    )
    if not apply:
        return {
            "applied": False,
            "plan": plan,
            "next_step": "rerun with --apply to requeue this job",
        }

    job = await repository.requeue_failed_vision_job(
        job_id=job_id,
        recovery={
            "reason": "operator_recovery",
            "selected_frames": plan["selected_frames"],
            "analyzed_frames": plan["analyzed_frames"],
            "content_filtered_frames": plan[
                "content_filtered_frames"
            ],
            "pending_frames": plan["pending_frames"],
        },
    )
    return {
        "applied": True,
        "plan": plan,
        "job": {
            "id": str(job["id"]),
            "status": job["status"],
            "stage": job["stage"],
            "attempt_count": int(job["attempt_count"]),
            "worker_id": job["worker_id"],
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Requeue exactly one Research job that FAILED at "
            "analyze_visuals (dry-run unless --apply)."
        )
    )
    parser.add_argument(
        "--job-id",
        required=True,
        type=UUID,
        help="The single research_jobs.id to recover.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write the recovery. Without it only the plan is printed.",
    )
    args = parser.parse_args()
    try:
        payload = asyncio.run(
            run(job_id=args.job_id, apply=args.apply)
        )
    except (
        ResearchVisionRecoveryError,
        ResearchRepositoryError,
    ) as exc:
        print(
            json.dumps(
                {
                    "applied": False,
                    "job_id": str(args.job_id),
                    "refused": str(exc),
                },
                indent=2,
            )
        )
        sys.exit(2)
    print(json.dumps(payload, indent=2, default=str))


if __name__ == "__main__":
    main()
