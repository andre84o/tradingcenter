"""Explicit single-job recovery for Research jobs that failed in vision.

Recovery is never automatic and always targets exactly one job id. It keeps
downloaded media, transcript segments, extracted frames and every terminal
vision result, and only makes the job claimable again at analyze_visuals.
It has no PAPER/LIVE, Risk Guard or Champion authority.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID

from app.services.research_vision import (
    VISION_STATUS_ANALYZED,
    VISION_STATUS_CONTENT_FILTERED,
    is_vision_selected,
    vision_frame_outcome,
)


RECOVERY_STAGE = "analyze_visuals"


class ResearchVisionRecoveryError(RuntimeError):
    pass


def plan_vision_job_recovery(
    *,
    job_id: UUID,
    state: dict[str, Any] | None,
    frame_file_exists: Callable[[str], bool],
) -> dict[str, Any]:
    """Validate that one FAILED analyze_visuals job can safely resume.

    Raises ResearchVisionRecoveryError with the refusal reason otherwise.
    """

    if state is None:
        raise ResearchVisionRecoveryError(
            f"Research job {job_id} does not exist"
        )
    job = state.get("job") or {}
    if str(job.get("id")) != str(job_id):
        raise ResearchVisionRecoveryError(
            "Research job id does not match the requested job"
        )
    if job.get("status") != "failed":
        raise ResearchVisionRecoveryError(
            "Refusing recovery: job status is "
            f"{job.get('status')!r}, expected 'failed'"
        )
    if job.get("stage") != RECOVERY_STAGE:
        raise ResearchVisionRecoveryError(
            "Refusing recovery: job stage is "
            f"{job.get('stage')!r}, expected {RECOVERY_STAGE!r}"
        )

    source = state.get("source")
    if not isinstance(source, dict):
        raise ResearchVisionRecoveryError(
            "Refusing recovery: research source is missing"
        )
    if source.get("source_deleted_at") is not None:
        raise ResearchVisionRecoveryError(
            "Refusing recovery: source media was already cleaned up"
        )
    if source.get("status") != "failed":
        raise ResearchVisionRecoveryError(
            "Refusing recovery: source status is "
            f"{source.get('status')!r}, expected 'failed'"
        )

    if int(state.get("segment_count") or 0) <= 0:
        raise ResearchVisionRecoveryError(
            "Refusing recovery: job has no transcript segments"
        )
    frames = list(state.get("frames") or [])
    if not frames:
        raise ResearchVisionRecoveryError(
            "Refusing recovery: job has no extracted frames"
        )

    has_selection = all(
        isinstance(frame.get("metadata"), dict)
        and isinstance(
            frame["metadata"].get("vision_selection"),
            dict,
        )
        for frame in frames
    )
    selected = [
        frame
        for frame in frames
        if is_vision_selected(frame)
    ]
    outcomes = [
        vision_frame_outcome(frame)
        for frame in selected
    ]
    # Before selection every frame may still be selected, so all of them must
    # be present; afterwards only frames still pending will be read again.
    frames_to_read = (
        [
            frame
            for frame in selected
            if vision_frame_outcome(frame) == "pending"
        ]
        if has_selection
        else frames
    )
    missing = sorted(
        int(frame["id"])
        for frame in frames_to_read
        if not frame_file_exists(str(frame["storage_key"]))
    )
    if missing:
        raise ResearchVisionRecoveryError(
            "Refusing recovery: frame files are missing for frame ids "
            + ",".join(str(value) for value in missing[:20])
        )

    return {
        "job_id": str(job_id),
        "source_id": str(source.get("id")),
        "stage": RECOVERY_STAGE,
        "previous_error": job.get("error"),
        "previous_attempt_count": int(job.get("attempt_count") or 0),
        "max_attempts": int(job.get("max_attempts") or 0),
        "segment_count": int(state.get("segment_count") or 0),
        "frame_count": len(frames),
        "selection_done": has_selection,
        "selected_frames": len(selected),
        "analyzed_frames": outcomes.count(VISION_STATUS_ANALYZED),
        "content_filtered_frames": outcomes.count(
            VISION_STATUS_CONTENT_FILTERED
        ),
        "pending_frames": (
            outcomes.count("pending")
            if has_selection
            else len(frames)
        ),
    }
