from __future__ import annotations

import asyncio
import math
import re
import shutil
import subprocess
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx

from app.services.research_ingestion import (
    research_root,
    resolve_storage_key,
)


WHISPER_COST_PER_MINUTE_USD = Decimal("0.006")
SCENE_TIME_RE = re.compile(
    r"pts_time:([0-9]+(?:\.[0-9]+)?)"
)
TRADING_TRIGGER_TERMS = (
    "entry",
    "enter",
    "buy",
    "sell",
    "stop loss",
    "stop-loss",
    "take profit",
    "target",
    "support",
    "resistance",
    "liquidity",
    "sweep",
    "imbalance",
    "breakout",
    "retest",
    "divergence",
    "rsi",
    "macd",
    "moving average",
    "vwap",
    "volume",
    "trend",
    "range",
    "risk reward",
    "risk/reward",
)


class ResearchMediaError(RuntimeError):
    pass


@dataclass(frozen=True)
class AudioChunk:
    index: int
    path: Path
    start_seconds: float
    duration_seconds: float


@dataclass(frozen=True)
class TranscriptSegment:
    segment_index: int
    start_seconds: float
    end_seconds: float
    transcript: str
    metadata: dict[str, Any]


@dataclass(frozen=True)
class Keyframe:
    frame_kind: str
    frame_index: int
    timestamp_seconds: float
    storage_key: str
    trigger_terms: list[str]
    scene_score: float | None = None


@dataclass(frozen=True)
class TranscriptionResult:
    segments: list[TranscriptSegment]
    duration_seconds: float
    language: str | None
    cost_usd: Decimal
    chunk_count: int


def _run(
    args: list[str],
    *,
    timeout: int,
) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(
            args,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise ResearchMediaError(
            f"Required media binary is missing: {args[0]}"
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise ResearchMediaError(
            f"Media command timed out: {args[0]}"
        ) from exc

    if result.returncode != 0:
        tail = (result.stderr or result.stdout)[-2000:]
        raise ResearchMediaError(
            f"{args[0]} failed with code "
            f"{result.returncode}: {tail}"
        )
    return result


def probe_duration(
    path: Path,
    *,
    timeout: int = 60,
) -> float:
    result = _run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        timeout=timeout,
    )
    try:
        duration = float(result.stdout.strip())
    except ValueError as exc:
        raise ResearchMediaError(
            "ffprobe returned an invalid duration"
        ) from exc
    if duration <= 0:
        raise ResearchMediaError(
            "Video duration must be positive"
        )
    return duration


def extract_audio_chunks(
    *,
    video_path: Path,
    data_dir: str,
    source_id: UUID,
    chunk_seconds: int,
    timeout: int,
) -> list[AudioChunk]:
    if chunk_seconds <= 0:
        raise ValueError(
            "chunk_seconds must be positive"
        )

    audio_dir = resolve_storage_key(
        data_dir,
        f"audio/{source_id}",
    )
    shutil.rmtree(
        audio_dir,
        ignore_errors=True,
    )
    audio_dir.mkdir(
        parents=True,
        exist_ok=True,
    )
    pattern = audio_dir / "chunk-%04d.mp3"

    _run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(video_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-b:a",
            "64k",
            "-f",
            "segment",
            "-segment_time",
            str(chunk_seconds),
            "-reset_timestamps",
            "1",
            str(pattern),
        ],
        timeout=timeout,
    )

    files = sorted(
        audio_dir.glob("chunk-*.mp3")
    )
    if not files:
        raise ResearchMediaError(
            "No audio stream was extracted from the video"
        )

    chunks: list[AudioChunk] = []
    start = 0.0
    for index, path in enumerate(files):
        duration = probe_duration(path)
        chunks.append(
            AudioChunk(
                index=index,
                path=path,
                start_seconds=start,
                duration_seconds=duration,
            )
        )
        start += duration
    return chunks


def _post_transcription_sync(
    *,
    chunk: AudioChunk,
    api_key: str,
    model: str,
    timeout_seconds: int,
) -> dict[str, Any]:
    timeout = httpx.Timeout(
        float(timeout_seconds),
        connect=30.0,
    )
    data = {
        "model": model,
        "response_format": "verbose_json",
        "timestamp_granularities[]": "segment",
    }

    with chunk.path.open("rb") as handle:
        files = {
            "file": (
                chunk.path.name,
                handle,
                "audio/mpeg",
            )
        }
        with httpx.Client(
            timeout=timeout
        ) as client:
            response = client.post(
                "https://api.openai.com/v1/audio/transcriptions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                },
                data=data,
                files=files,
            )

    if (
        response.status_code == 429
        or response.status_code >= 500
    ):
        raise httpx.HTTPStatusError(
            "Retryable transcription response",
            request=response.request,
            response=response,
        )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise ResearchMediaError(
            "OpenAI returned an invalid transcription payload"
        )
    return payload


async def _transcribe_chunk(
    *,
    chunk: AudioChunk,
    api_key: str,
    model: str,
    timeout_seconds: int,
) -> dict[str, Any]:
    if model != "whisper-1":
        raise ResearchMediaError(
            "Timestamp transcription currently requires whisper-1"
        )

    last_error: Exception | None = None
    for attempt in range(1, 4):
        try:
            return await asyncio.to_thread(
                _post_transcription_sync,
                chunk=chunk,
                api_key=api_key,
                model=model,
                timeout_seconds=timeout_seconds,
            )
        except (
            httpx.HTTPError,
            ResearchMediaError,
        ) as exc:
            last_error = exc
            if attempt >= 3:
                break
            await asyncio.sleep(2 ** (attempt - 1))

    if isinstance(last_error, httpx.HTTPStatusError):
        status = last_error.response.status_code
        raise ResearchMediaError(
            f"OpenAI transcription failed with HTTP {status}"
        ) from last_error
    raise ResearchMediaError(
        f"OpenAI transcription failed: {last_error}"
    ) from last_error


async def transcribe_chunks(
    *,
    chunks: list[AudioChunk],
    api_key: str,
    model: str,
    timeout_seconds: int,
) -> TranscriptionResult:
    if not api_key:
        raise ResearchMediaError(
            "OPENAI_API_KEY is required for transcription"
        )

    segments: list[TranscriptSegment] = []
    language: str | None = None
    total_duration = 0.0

    for chunk in chunks:
        payload = await _transcribe_chunk(
            chunk=chunk,
            api_key=api_key,
            model=model,
            timeout_seconds=timeout_seconds,
        )
        if language is None and payload.get("language"):
            language = str(payload["language"])

        raw_segments = payload.get("segments")
        if not isinstance(raw_segments, list):
            raise ResearchMediaError(
                "Timestamp transcription returned no segments"
            )

        for raw in raw_segments:
            if not isinstance(raw, dict):
                continue
            text = str(
                raw.get("text") or ""
            ).strip()
            if not text:
                continue
            try:
                local_start = float(raw["start"])
                local_end = float(raw["end"])
            except (
                KeyError,
                TypeError,
                ValueError,
            ) as exc:
                raise ResearchMediaError(
                    "Transcription segment is missing timestamps"
                ) from exc

            segments.append(
                TranscriptSegment(
                    segment_index=len(segments),
                    start_seconds=(
                        chunk.start_seconds
                        + local_start
                    ),
                    end_seconds=(
                        chunk.start_seconds
                        + local_end
                    ),
                    transcript=text,
                    metadata={
                        "provider": "openai",
                        "model": model,
                        "chunk_index": chunk.index,
                        "avg_logprob": raw.get(
                            "avg_logprob"
                        ),
                        "no_speech_prob": raw.get(
                            "no_speech_prob"
                        ),
                    },
                )
            )

        total_duration += chunk.duration_seconds

    if not segments:
        raise ResearchMediaError(
            "Transcription produced no speech segments"
        )

    cost = (
        Decimal(str(total_duration))
        / Decimal("60")
        * WHISPER_COST_PER_MINUTE_USD
    ).quantize(Decimal("0.00000001"))

    return TranscriptionResult(
        segments=segments,
        duration_seconds=total_duration,
        language=language,
        cost_usd=cost,
        chunk_count=len(chunks),
    )


def parse_scene_timestamps(
    stderr: str,
) -> list[float]:
    values: list[float] = []
    for match in SCENE_TIME_RE.finditer(stderr):
        value = float(match.group(1))
        if not values or abs(
            value - values[-1]
        ) >= 0.25:
            values.append(value)
    return values


def _scale_filter(width: int) -> str:
    return (
        f"scale=min({max(64, width)}\\,iw):-2"
    )


def extract_scene_frames(
    *,
    video_path: Path,
    data_dir: str,
    source_id: UUID,
    threshold: float,
    max_frames: int,
    width: int,
    timeout: int,
) -> list[Keyframe]:
    frame_dir = resolve_storage_key(
        data_dir,
        f"frames/{source_id}/scene",
    )
    shutil.rmtree(
        frame_dir,
        ignore_errors=True,
    )
    frame_dir.mkdir(
        parents=True,
        exist_ok=True,
    )

    output = frame_dir / "scene-%06d.jpg"
    result = _run(
        [
            "ffmpeg",
            "-hide_banner",
            "-y",
            "-i",
            str(video_path),
            "-vf",
            (
                f"select=gt(scene\\,{threshold}),"
                f"showinfo,{_scale_filter(width)}"
            ),
            "-fps_mode",
            "vfr",
            "-frames:v",
            str(max_frames),
            "-q:v",
            "3",
            str(output),
        ],
        timeout=timeout,
    )

    timestamps = parse_scene_timestamps(
        result.stderr
    )
    files = sorted(
        frame_dir.glob("scene-*.jpg")
    )
    count = min(
        len(files),
        len(timestamps),
        max_frames,
    )
    root = research_root(data_dir)
    return [
        Keyframe(
            frame_kind="scene",
            frame_index=index,
            timestamp_seconds=timestamps[index],
            storage_key=files[index]
            .relative_to(root)
            .as_posix(),
            trigger_terms=[],
        )
        for index in range(count)
    ]


def extract_periodic_frames(
    *,
    video_path: Path,
    data_dir: str,
    source_id: UUID,
    every_seconds: int,
    max_frames: int,
    width: int,
    timeout: int,
) -> list[Keyframe]:
    if every_seconds <= 0:
        raise ValueError(
            "every_seconds must be positive"
        )
    frame_dir = resolve_storage_key(
        data_dir,
        f"frames/{source_id}/periodic",
    )
    shutil.rmtree(
        frame_dir,
        ignore_errors=True,
    )
    frame_dir.mkdir(
        parents=True,
        exist_ok=True,
    )
    output = frame_dir / "periodic-%06d.jpg"

    _run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(video_path),
            "-vf",
            (
                f"fps=1/{every_seconds},"
                f"{_scale_filter(width)}"
            ),
            "-frames:v",
            str(max_frames),
            "-q:v",
            "3",
            str(output),
        ],
        timeout=timeout,
    )

    files = sorted(
        frame_dir.glob("periodic-*.jpg")
    )[:max_frames]
    root = research_root(data_dir)
    return [
        Keyframe(
            frame_kind="periodic",
            frame_index=index,
            timestamp_seconds=float(
                index * every_seconds
            ),
            storage_key=path
            .relative_to(root)
            .as_posix(),
            trigger_terms=[],
        )
        for index, path in enumerate(files)
    ]


def transcript_trigger_points(
    segments: list[dict[str, Any]],
    *,
    max_frames: int,
    minimum_spacing_seconds: float = 3.0,
) -> list[tuple[float, list[str]]]:
    points: list[tuple[float, list[str]]] = []
    for segment in segments:
        text = str(
            segment.get("transcript") or ""
        ).lower()
        matches = [
            term
            for term in TRADING_TRIGGER_TERMS
            if term in text
        ]
        if not matches:
            continue
        try:
            start = float(segment["start_seconds"])
            end = float(segment["end_seconds"])
        except (
            KeyError,
            TypeError,
            ValueError,
        ):
            continue
        timestamp = max(
            0.0,
            (start + end) / 2.0,
        )
        if (
            points
            and timestamp - points[-1][0]
            < minimum_spacing_seconds
        ):
            combined = list(
                dict.fromkeys(
                    [
                        *points[-1][1],
                        *matches,
                    ]
                )
            )
            points[-1] = (
                points[-1][0],
                combined,
            )
            continue
        points.append(
            (
                timestamp,
                matches,
            )
        )
        if len(points) >= max_frames:
            break
    return points


def extract_trigger_frames(
    *,
    video_path: Path,
    data_dir: str,
    source_id: UUID,
    points: list[tuple[float, list[str]]],
    width: int,
    timeout: int,
) -> list[Keyframe]:
    frame_dir = resolve_storage_key(
        data_dir,
        f"frames/{source_id}/trigger",
    )
    shutil.rmtree(
        frame_dir,
        ignore_errors=True,
    )
    frame_dir.mkdir(
        parents=True,
        exist_ok=True,
    )
    root = research_root(data_dir)
    frames: list[Keyframe] = []

    for index, (timestamp, terms) in enumerate(
        points
    ):
        path = frame_dir / (
            f"trigger-{index:06d}.jpg"
        )
        _run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-ss",
                f"{timestamp:.3f}",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                "-vf",
                _scale_filter(width),
                "-q:v",
                "3",
                str(path),
            ],
            timeout=timeout,
        )
        if not path.exists():
            continue
        frames.append(
            Keyframe(
                frame_kind="transcript_trigger",
                frame_index=len(frames),
                timestamp_seconds=timestamp,
                storage_key=path
                .relative_to(root)
                .as_posix(),
                trigger_terms=terms,
            )
        )

    return frames


def expected_periodic_count(
    *,
    duration_seconds: float,
    every_seconds: int,
    max_frames: int,
) -> int:
    if duration_seconds <= 0:
        return 0
    return min(
        max_frames,
        max(
            1,
            math.ceil(
                duration_seconds
                / every_seconds
            ),
        ),
    )
