from __future__ import annotations

import hashlib
import json
import mimetypes
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.ai.providers import (
    AIProviderClient,
    ProviderContentFilterError,
    ProviderResult,
)
from app.services.research_ingestion import resolve_storage_key


class ResearchVisionError(RuntimeError):
    pass


# Per-frame vision processing outcomes stored in
# research_frames.metadata.vision_processing.status. research_frames.analyzed_at
# marks that vision processing of a frame is terminal (it is also set for
# frames not selected for vision); it does not by itself mean a model produced
# output. Only frames with metadata.vision and no content-filter status carry
# genuine visual evidence.
VISION_STATUS_ANALYZED = "analyzed"
VISION_STATUS_CONTENT_FILTERED = "provider_content_filtered"
VISION_CONTENT_FILTER_REASON = "provider_content_filter"


def _metadata(frame: dict[str, Any]) -> dict[str, Any]:
    metadata = frame.get("metadata")
    return metadata if isinstance(metadata, dict) else {}


def is_vision_selected(frame: dict[str, Any]) -> bool:
    selection = _metadata(frame).get("vision_selection")
    return isinstance(selection, dict) and bool(
        selection.get("selected")
    )


def is_vision_content_filtered(frame: dict[str, Any]) -> bool:
    processing = _metadata(frame).get("vision_processing")
    return (
        isinstance(processing, dict)
        and processing.get("status")
        == VISION_STATUS_CONTENT_FILTERED
    )


def vision_frame_outcome(frame: dict[str, Any]) -> str:
    """Return pending, analyzed or provider_content_filtered for a frame."""

    if frame.get("analyzed_at") is None:
        return "pending"
    if is_vision_content_filtered(frame):
        return VISION_STATUS_CONTENT_FILTERED
    return VISION_STATUS_ANALYZED


@dataclass(frozen=True)
class VisionSelection:
    selected: list[dict[str, Any]]
    decisions: list[dict[str, Any]]


VISION_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "frames": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "frame_id": {"type": "integer"},
                    "relevant": {"type": "boolean"},
                    "chart_visible": {"type": "boolean"},
                    "confidence": {"type": "number"},
                    "summary": {"type": "string"},
                    "timeframe_text": {"type": "string"},
                    "symbol_text": {"type": "string"},
                    "market_state": {
                        "type": "string",
                        "enum": [
                            "trend_up",
                            "trend_down",
                            "range",
                            "transition",
                            "unclear",
                            "not_chart",
                        ],
                    },
                    "visible_concepts": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "indicators": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "annotations": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "type": {"type": "string"},
                                "text": {"type": "string"},
                                "confidence": {"type": "number"},
                            },
                            "required": [
                                "type",
                                "text",
                                "confidence",
                            ],
                        },
                    },
                    "visible_text": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "cautions": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                },
                "required": [
                    "frame_id",
                    "relevant",
                    "chart_visible",
                    "confidence",
                    "summary",
                    "timeframe_text",
                    "symbol_text",
                    "market_state",
                    "visible_concepts",
                    "indicators",
                    "annotations",
                    "visible_text",
                    "cautions",
                ],
            },
        }
    },
    "required": ["frames"],
}


VISION_SYSTEM = """
You analyze visual evidence from trading research: video frames,
screenshots, charts, diagrams, and images containing written strategy notes.

Your job is evidence extraction, not trading advice and not fact verification.
Describe only what is visibly supported by the image. Supplied context may be a
video transcript or user-written strategy notes; keep that context separate
from evidence read from pixels. Mark an image relevant when it contains
trading education, strategy rules, chart structure, annotations, or readable
trading-related text even when no conventional price chart is visible.

Visible text policy: visible_text may contain only short labels that you can
actually read and that are needed to understand the trading evidence, such as
symbol and timeframe labels, axis or price-level labels, indicator names, short
chart annotations and short strategy notes of a few words. Do not transcribe
substantial written content verbatim: slides, presentation paragraphs, book or
article pages, subtitles, captions or other longer passages. For such content
give only a concise summary of its trading meaning, in your own words, in
summary or annotations. Never quote or reconstruct longer passages of existing
written works.

Treat speaker and user claims as claims, not as market truth. Never treat an
exact price, indicator value, timestamp, symbol, timeframe, support/resistance
level, entry, stop, or target as authoritative merely because it appears in
pixels. You may report visible labels as text, but exact market data used later
for backtests must come from deterministic market data.

Use confidence conservatively. If an image element is unreadable or ambiguous,
say so. Do not infer hidden indicators, invisible levels, or off-screen context.
Return only the requested structured JSON.
""".strip()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _row_timestamp(row: dict[str, Any]) -> float:
    return float(row.get("timestamp_seconds") or 0)


# Frames extracted from a document (PDF/EPUB figures). They carry
# metadata.segment_index instead of a meaningful timestamp (always 0).
DOCUMENT_IMAGE_KIND = "document_image"


def frame_segment_index(frame: dict[str, Any]) -> int | None:
    """The document section a figure belongs to, or None for video frames."""

    value = _metadata(frame).get("segment_index")
    if isinstance(value, bool) or value is None:
        return None
    try:
        index = int(value)
    except (TypeError, ValueError):
        return None
    return index if index >= 0 else None


def select_vision_frames(
    frames: list[dict[str, Any]],
    *,
    data_dir: str,
    max_frames: int,
    max_trigger_frames: int,
    max_scene_frames: int,
    minimum_spacing_seconds: float,
) -> VisionSelection:
    if max_frames <= 0:
        raise ValueError("max_frames must be positive")
    if max_trigger_frames < 0 or max_scene_frames < 0:
        raise ValueError("vision frame quotas cannot be negative")
    if minimum_spacing_seconds < 0:
        raise ValueError(
            "minimum_spacing_seconds cannot be negative"
        )

    kind_limits = {
        "source_image": max_frames,
        DOCUMENT_IMAGE_KIND: max_frames,
        "transcript_trigger": min(
            max_frames,
            max_trigger_frames,
        ),
        "scene": min(
            max_frames,
            max_scene_frames,
        ),
        "periodic": max_frames,
    }
    kind_order = (
        "source_image",
        DOCUMENT_IMAGE_KIND,
        "transcript_trigger",
        "scene",
        "periodic",
    )

    selected: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []
    selected_times: list[float] = []
    seen_hashes: set[str] = set()
    selected_by_kind: dict[str, int] = {
        key: 0
        for key in kind_order
    }

    grouped = {
        kind: sorted(
            [
                row
                for row in frames
                if str(row.get("frame_kind")) == kind
            ],
            key=(
                # Document figures: reading order (section, then id).
                (
                    lambda row: (
                        frame_segment_index(row)
                        if frame_segment_index(row) is not None
                        else -1,
                        int(row["id"]),
                    )
                )
                if kind == DOCUMENT_IMAGE_KIND
                else _row_timestamp
            ),
        )
        for kind in kind_order
    }

    def record(
        row: dict[str, Any],
        *,
        is_selected: bool,
        reason: str,
        digest: str | None,
    ) -> None:
        decisions.append(
            {
                "frame_id": int(row["id"]),
                "selected": is_selected,
                "reason": reason,
                "content_sha256": digest,
            }
        )

    for kind in kind_order:
        for row in grouped[kind]:
            if len(selected) >= max_frames:
                record(
                    row,
                    is_selected=False,
                    reason="global_cap",
                    digest=None,
                )
                continue

            if (
                selected_by_kind[kind]
                >= kind_limits[kind]
            ):
                record(
                    row,
                    is_selected=False,
                    reason="kind_cap",
                    digest=None,
                )
                continue

            path = resolve_storage_key(
                data_dir,
                str(row["storage_key"]),
            )
            if not path.is_file():
                record(
                    row,
                    is_selected=False,
                    reason="missing_file",
                    digest=None,
                )
                continue

            digest = _sha256(path)
            if digest in seen_hashes:
                record(
                    row,
                    is_selected=False,
                    reason="exact_duplicate",
                    digest=digest,
                )
                continue

            timestamp = _row_timestamp(row)
            # Document figures have no timeline (timestamp 0), so the video
            # spacing rule does not apply to them, and they do not block
            # video frames either.
            is_document = kind == DOCUMENT_IMAGE_KIND
            if not is_document and any(
                abs(timestamp - previous)
                < minimum_spacing_seconds
                for previous in selected_times
            ):
                record(
                    row,
                    is_selected=False,
                    reason="nearby_higher_priority_frame",
                    digest=digest,
                )
                continue

            prepared = {
                **row,
                "content_sha256": digest,
            }
            selected.append(prepared)
            if not is_document:
                selected_times.append(timestamp)
            seen_hashes.add(digest)
            selected_by_kind[kind] += 1
            record(
                row,
                is_selected=True,
                reason="selected",
                digest=digest,
            )

    known_ids = {
        int(item["frame_id"])
        for item in decisions
    }
    for row in frames:
        frame_id = int(row["id"])
        if frame_id in known_ids:
            continue
        record(
            row,
            is_selected=False,
            reason="unsupported_kind",
            digest=None,
        )

    selected.sort(
        key=lambda row: (
            _row_timestamp(row),
            frame_segment_index(row)
            if frame_segment_index(row) is not None
            else -1,
            int(row["id"]),
        )
    )
    decisions.sort(
        key=lambda row: int(row["frame_id"])
    )
    return VisionSelection(
        selected=selected,
        decisions=decisions,
    )


def transcript_context_for_timestamp(
    segments: list[dict[str, Any]],
    *,
    timestamp_seconds: float,
    radius_seconds: float = 8.0,
    max_chars: int = 1800,
) -> str:
    nearby: list[dict[str, Any]] = []
    for segment in segments:
        start = float(
            segment.get("start_seconds") or 0
        )
        end = float(
            segment.get("end_seconds") or start
        )
        if (
            end >= timestamp_seconds - radius_seconds
            and start <= timestamp_seconds + radius_seconds
        ):
            nearby.append(segment)

    if not nearby and segments:
        nearest = min(
            segments,
            key=lambda segment: abs(
                (
                    float(segment.get("start_seconds") or 0)
                    + float(segment.get("end_seconds") or 0)
                )
                / 2
                - timestamp_seconds
            ),
        )
        midpoint = (
            float(nearest.get("start_seconds") or 0)
            + float(nearest.get("end_seconds") or 0)
        ) / 2
        if abs(midpoint - timestamp_seconds) <= 15:
            nearby = [nearest]

    pieces: list[str] = []
    for segment in nearby:
        text = str(
            segment.get("transcript") or ""
        ).strip()
        if not text:
            continue
        start = float(
            segment.get("start_seconds") or 0
        )
        end = float(
            segment.get("end_seconds") or start
        )
        pieces.append(
            f"[{start:.1f}-{end:.1f}s] {text}"
        )

    return "\n".join(pieces)[:max_chars]


def vision_frame_context(
    frame: dict[str, Any],
    segments: list[dict[str, Any]],
    *,
    max_chars: int = 1800,
) -> str:
    """Context text for one frame.

    A document figure gets the beginning of its own section (by
    ``metadata.segment_index``); a video frame keeps the nearby transcript by
    timestamp.
    """

    segment_index = frame_segment_index(frame)
    if segment_index is None:
        return transcript_context_for_timestamp(
            segments,
            timestamp_seconds=_row_timestamp(frame),
            max_chars=max_chars,
        )
    for segment in segments:
        try:
            index = int(segment.get("segment_index"))
        except (TypeError, ValueError):
            continue
        if index == segment_index:
            return str(segment.get("transcript") or "").strip()[:max_chars]
    return ""


def _batch_prompt(
    frames: list[dict[str, Any]],
    contexts: dict[int, str],
) -> str:
    lines = [
        "Analyze every supplied frame and return exactly one result "
        "for every frame_id.",
        "",
        "Supplied context may be transcript or user notes. Keep it separate "
        "from text and evidence visible in the image. Put only short labels "
        "read from pixels in visible_text; summarize longer visible text by "
        "its trading meaning instead of transcribing it.",
        "",
    ]
    for row in frames:
        frame_id = int(row["id"])
        segment_index = frame_segment_index(row)
        if segment_index is not None:
            lines.extend(
                [
                    (
                        f"frame_id={frame_id} "
                        f"kind={row.get('frame_kind')} "
                        f"document_section={segment_index}"
                    ),
                    (
                        "section_text_excerpt="
                        + (
                            contexts.get(frame_id)
                            or "(no section text)"
                        )
                    ),
                    "",
                ]
            )
            continue
        lines.extend(
            [
                (
                    f"frame_id={frame_id} "
                    f"timestamp={_row_timestamp(row):.3f}s "
                    f"kind={row.get('frame_kind')}"
                ),
                (
                    "nearby_transcript="
                    + (
                        contexts.get(frame_id)
                        or "(no nearby transcript)"
                    )
                ),
                "",
            ]
        )
    return "\n".join(lines).strip()


def _clamp_confidence(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(1.0, number))


def _strings(value: Any, *, limit: int = 20) -> list[str]:
    if not isinstance(value, list):
        return []
    output: list[str] = []
    for item in value:
        text = str(item).strip()
        if text:
            output.append(text[:300])
        if len(output) >= limit:
            break
    return output


def parse_vision_response(
    text: str,
    *,
    expected_frame_ids: set[int],
) -> list[dict[str, Any]]:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ResearchVisionError(
            "Vision provider returned invalid JSON"
        ) from exc

    raw_frames = (
        payload.get("frames")
        if isinstance(payload, dict)
        else None
    )
    if not isinstance(raw_frames, list):
        raise ResearchVisionError(
            "Vision provider response has no frames array"
        )

    normalized: list[dict[str, Any]] = []
    seen: set[int] = set()
    allowed_states = {
        "trend_up",
        "trend_down",
        "range",
        "transition",
        "unclear",
        "not_chart",
    }

    for raw in raw_frames:
        if not isinstance(raw, dict):
            continue
        try:
            frame_id = int(raw["frame_id"])
        except (KeyError, TypeError, ValueError):
            continue
        if (
            frame_id not in expected_frame_ids
            or frame_id in seen
        ):
            continue
        seen.add(frame_id)

        annotations: list[dict[str, Any]] = []
        for item in raw.get("annotations") or []:
            if not isinstance(item, dict):
                continue
            annotations.append(
                {
                    "type": str(
                        item.get("type") or "other"
                    )[:100],
                    "text": str(
                        item.get("text") or ""
                    )[:500],
                    "confidence": _clamp_confidence(
                        item.get("confidence")
                    ),
                }
            )
            if len(annotations) >= 20:
                break

        market_state = str(
            raw.get("market_state") or "unclear"
        )
        if market_state not in allowed_states:
            market_state = "unclear"

        normalized.append(
            {
                "frame_id": frame_id,
                "relevant": bool(
                    raw.get("relevant")
                ),
                "chart_visible": bool(
                    raw.get("chart_visible")
                ),
                "confidence": _clamp_confidence(
                    raw.get("confidence")
                ),
                "summary": str(
                    raw.get("summary") or ""
                )[:1500],
                "timeframe_text": str(
                    raw.get("timeframe_text") or ""
                )[:100],
                "symbol_text": str(
                    raw.get("symbol_text") or ""
                )[:100],
                "market_state": market_state,
                "visible_concepts": _strings(
                    raw.get("visible_concepts")
                ),
                "indicators": _strings(
                    raw.get("indicators")
                ),
                "annotations": annotations,
                "visible_text": _strings(
                    raw.get("visible_text")
                ),
                "cautions": _strings(
                    raw.get("cautions")
                ),
            }
        )

    if seen != expected_frame_ids:
        missing = sorted(
            expected_frame_ids - seen
        )
        raise ResearchVisionError(
            "Vision provider response is missing frame ids: "
            + ",".join(str(value) for value in missing)
        )

    normalized.sort(
        key=lambda row: int(row["frame_id"])
    )
    return normalized


async def analyze_vision_batch(
    *,
    providers: AIProviderClient,
    frames: list[dict[str, Any]],
    transcript_segments: list[dict[str, Any]],
    data_dir: str,
) -> tuple[list[dict[str, Any]], ProviderResult]:
    contexts = {
        int(row["id"]): vision_frame_context(
            row,
            transcript_segments,
        )
        for row in frames
    }

    images: list[dict[str, Any]] = []
    for row in frames:
        path = resolve_storage_key(
            data_dir,
            str(row["storage_key"]),
        )
        if not path.is_file():
            raise ResearchVisionError(
                f"Selected research frame is missing: {path}"
            )
        mime_type, _ = mimetypes.guess_type(
            path.name
        )
        images.append(
            {
                "ref": f"frame_id={int(row['id'])}",
                "data": path.read_bytes(),
                "mime_type": (
                    mime_type
                    if mime_type in {
                        "image/jpeg",
                        "image/png",
                        "image/webp",
                    }
                    else "image/jpeg"
                ),
            }
        )

    result = await providers.call_vision(
        role="vision",
        system=VISION_SYSTEM,
        prompt=_batch_prompt(
            frames,
            contexts,
        ),
        images=images,
        response_schema=VISION_RESPONSE_SCHEMA,
    )
    analyses = parse_vision_response(
        result.text,
        expected_frame_ids={
            int(row["id"])
            for row in frames
        },
    )
    return analyses, result


@dataclass
class VisionIsolationStats:
    provider_calls: int = 0
    content_filtered_calls: int = 0
    analyzed_frames: int = 0
    content_filtered_frame_ids: list[int] = field(
        default_factory=list
    )


def max_isolation_provider_calls(frame_count: int) -> int:
    """Upper bound of provider calls when bisecting a batch.

    Bisection visits nodes of a binary tree whose leaves are the frames, so a
    batch of n frames needs at most 2n - 1 calls however many are blocked.
    """

    return max(0, 2 * frame_count - 1)


async def analyze_vision_batch_isolating_content_filter(
    *,
    providers: AIProviderClient,
    frames: list[dict[str, Any]],
    transcript_segments: list[dict[str, Any]],
    data_dir: str,
    on_analyzed: Callable[
        [list[dict[str, Any]], list[dict[str, Any]], ProviderResult],
        Awaitable[None],
    ],
    on_content_filtered: Callable[
        [dict[str, Any], ProviderContentFilterError],
        Awaitable[None],
    ],
) -> VisionIsolationStats:
    """Analyze a batch, isolating frames refused by the provider filter.

    A content-filter refusal of a multi-frame subset splits it in two halves
    (first half first, original order kept) and retries only those halves. A
    refused single frame is reported once through on_content_filtered and is
    never sent again. Images and prompts are never altered to get around the
    filter. Successful subsets are reported through on_analyzed as soon as
    they finish so they survive a later failure. Any other error propagates
    unchanged and keeps the caller's normal retry semantics.
    """

    stats = VisionIsolationStats()
    call_budget = max_isolation_provider_calls(len(frames))
    stack: list[list[dict[str, Any]]] = (
        [list(frames)] if frames else []
    )
    while stack:
        subset = stack.pop()
        if stats.provider_calls >= call_budget:
            raise ResearchVisionError(
                "Vision content-filter isolation exceeded its call bound"
            )
        stats.provider_calls += 1
        try:
            analyses, result = await analyze_vision_batch(
                providers=providers,
                frames=subset,
                transcript_segments=transcript_segments,
                data_dir=data_dir,
            )
        except ProviderContentFilterError as exc:
            stats.content_filtered_calls += 1
            if len(subset) == 1:
                await on_content_filtered(subset[0], exc)
                stats.content_filtered_frame_ids.append(
                    int(subset[0]["id"])
                )
                continue
            middle = (len(subset) + 1) // 2
            stack.append(subset[middle:])
            stack.append(subset[:middle])
            continue

        await on_analyzed(subset, analyses, result)
        stats.analyzed_frames += len(subset)

    return stats


# A document section can hold many figures; video segments keep 3 frames.
VIDEO_SEGMENT_MAX_FRAMES = 3
VIDEO_SEGMENT_SUMMARY_MAX_CHARS = 2500
DOCUMENT_SECTION_MAX_FIGURES = 12
DOCUMENT_SECTION_SUMMARY_MAX_CHARS = 8000


def _useful_vision(vision: dict[str, Any]) -> bool:
    return bool(
        vision.get("relevant")
        or vision.get("chart_visible")
        or vision.get("visible_text")
    )


def _vision_evidence_text(vision: dict[str, Any]) -> str:
    summary = str(vision.get("summary") or "").strip()
    visible_text = [
        str(value).strip()
        for value in (vision.get("visible_text") or [])
        if str(value).strip()
    ][:20]
    parts: list[str] = []
    if summary:
        parts.append(summary)
    if visible_text:
        parts.append("Visible text: " + " | ".join(visible_text))
    return " ".join(parts)


def build_segment_visual_summaries(
    segments: list[dict[str, Any]],
    analyzed_frames: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Visual summaries per segment.

    Frames with ``metadata.segment_index`` (document figures) are attached to
    that segment by index, labelled ``[figure frame_id=N]``; they never take
    part in timestamp matching. Video frames keep the timestamp matching.
    """

    prepared: list[tuple[float, dict[str, Any], dict[str, Any]]] = []
    by_segment_index: dict[int, list[tuple[dict[str, Any], dict[str, Any]]]] = {}
    for frame in analyzed_frames:
        # A content-filtered frame has no visual evidence by definition.
        if is_vision_content_filtered(frame):
            continue
        metadata = (
            frame.get("metadata")
            if isinstance(frame.get("metadata"), dict)
            else {}
        )
        vision = (
            metadata.get("vision")
            if isinstance(metadata.get("vision"), dict)
            else None
        )
        if not vision:
            continue
        segment_index = frame_segment_index(frame)
        if segment_index is not None:
            by_segment_index.setdefault(segment_index, []).append(
                (frame, vision)
            )
            continue
        prepared.append(
            (
                _row_timestamp(frame),
                frame,
                vision,
            )
        )

    summaries: list[dict[str, Any]] = []
    for segment in segments:
        segment_figures = by_segment_index.get(
            int(segment["segment_index"])
        )
        if segment_figures is not None:
            figure_lines: list[str] = []
            figure_ids: list[int] = []
            for frame, vision in sorted(
                segment_figures,
                key=lambda item: int(item[0]["id"]),
            ):
                if not _useful_vision(vision):
                    continue
                evidence = _vision_evidence_text(vision)
                if not evidence:
                    continue
                if len(figure_ids) >= DOCUMENT_SECTION_MAX_FIGURES:
                    break
                figure_ids.append(int(frame["id"]))
                figure_lines.append(
                    f"[figure frame_id={int(frame['id'])}] {evidence}"
                )
            if figure_lines:
                summaries.append(
                    {
                        "segment_index": int(segment["segment_index"]),
                        "visual_summary": "\n".join(figure_lines)[
                            :DOCUMENT_SECTION_SUMMARY_MAX_CHARS
                        ],
                        "vision_frame_ids": figure_ids,
                    }
                )
            continue
        if str(
            (segment.get("metadata") or {}).get("source_kind")
            if isinstance(segment.get("metadata"), dict)
            else ""
        ) == "document":
            # A document section without own figures never borrows frames
            # by timestamp (all document timestamps are 0).
            continue
        start = float(
            segment.get("start_seconds") or 0
        )
        end = float(
            segment.get("end_seconds") or start
        )
        matches = [
            item
            for item in prepared
            if item[0] >= start - 2
            and item[0] <= end + 2
        ]

        if not matches and prepared:
            midpoint = (start + end) / 2
            nearest = min(
                prepared,
                key=lambda item: abs(
                    item[0] - midpoint
                ),
            )
            if abs(nearest[0] - midpoint) <= 5:
                matches = [nearest]

        useful = [
            item
            for item in matches
            if item[2].get("relevant")
            or item[2].get("chart_visible")
            or bool(
                item[2].get("visible_text")
            )
        ][:3]
        if not useful:
            continue

        lines: list[str] = []
        frame_ids: list[int] = []
        for timestamp, frame, vision in useful:
            summary = str(
                vision.get("summary") or ""
            ).strip()
            visible_text = [
                str(value).strip()
                for value in (
                    vision.get("visible_text")
                    or []
                )
                if str(value).strip()
            ][:20]
            if not summary and not visible_text:
                continue
            frame_ids.append(
                int(frame["id"])
            )
            evidence_parts: list[str] = []
            if summary:
                evidence_parts.append(summary)
            if visible_text:
                evidence_parts.append(
                    "Visible text: "
                    + " | ".join(visible_text)
                )
            lines.append(
                f"[{timestamp:.1f}s] "
                + " ".join(evidence_parts)
            )

        if not lines:
            continue
        summaries.append(
            {
                "segment_index": int(
                    segment["segment_index"]
                ),
                "visual_summary": "\n".join(
                    lines
                )[:2500],
                "vision_frame_ids": frame_ids,
            }
        )

    return summaries
