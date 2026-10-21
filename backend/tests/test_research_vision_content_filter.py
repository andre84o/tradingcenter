import asyncio
import json
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest

import app.workers.research as worker
from app.ai.providers import (
    AIProviderClient,
    ProviderCallError,
    ProviderContentFilterError,
    ProviderResult,
    _post_json,
    is_content_filter_response,
)
from app.config import Settings
from app.services.research_vision import (
    VISION_SYSTEM,
    VISION_STATUS_CONTENT_FILTERED,
    _batch_prompt,
    analyze_vision_batch_isolating_content_filter,
    build_segment_visual_summaries,
    max_isolation_provider_calls,
    vision_frame_outcome,
)
from app.services.research_vision_recovery import (
    ResearchVisionRecoveryError,
    plan_vision_job_recovery,
)


GEMINI_CONTENT_FILTER_BODY = json.dumps(
    {
        "error": {
            "code": 400,
            "message": (
                "Request blocked due to copyright/recitation content. "
                "Please modify your input and retry. The generated content "
                "was filtered because it may contain material that "
                "resembles existing copyrighted works."
            ),
            "status": "INVALID_ARGUMENT",
        }
    }
)


# ---------------------------------------------------------------------------
# Provider layer
# ---------------------------------------------------------------------------


class _FakeAsyncClient:
    responses: list[httpx.Response] = []
    calls = 0

    def __init__(self, *args, **kwargs) -> None:
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args) -> None:
        return None

    async def post(self, url, headers, json):
        type(self).calls += 1
        return type(self).responses.pop(0)


def _patch_http(monkeypatch, responses: list[httpx.Response]) -> type:
    client = type(
        "Client",
        (_FakeAsyncClient,),
        {"responses": list(responses), "calls": 0},
    )
    monkeypatch.setattr("app.ai.providers.httpx.AsyncClient", client)

    async def no_sleep(delay):
        return None

    monkeypatch.setattr("app.ai.providers.asyncio.sleep", no_sleep)
    return client


def _post() -> dict:
    return asyncio.run(
        _post_json(
            url="https://example.invalid/v1",
            headers={},
            json_body={},
        )
    )


def test_gemini_content_filter_http_400_is_content_filter_error(
    monkeypatch,
) -> None:
    client = _patch_http(
        monkeypatch,
        [httpx.Response(400, text=GEMINI_CONTENT_FILTER_BODY)],
    )

    with pytest.raises(ProviderContentFilterError) as raised:
        _post()

    assert raised.value.status_code == 400
    assert raised.value.reason == "provider_content_filter"
    assert isinstance(raised.value, ProviderCallError)
    # Never retried inside the generic HTTP retry loop.
    assert client.calls == 1


def test_ordinary_http_400_stays_provider_call_error(
    monkeypatch,
) -> None:
    client = _patch_http(
        monkeypatch,
        [
            httpx.Response(
                400,
                text='{"error":{"message":"Invalid image data"}}',
            )
        ],
    )

    with pytest.raises(ProviderCallError) as raised:
        _post()

    assert not isinstance(raised.value, ProviderContentFilterError)
    assert client.calls == 1


def test_content_filter_detection_is_narrow() -> None:
    assert is_content_filter_response(400, GEMINI_CONTENT_FILTER_BODY)
    # Same text with another status is not the known filter response.
    assert not is_content_filter_response(500, GEMINI_CONTENT_FILTER_BODY)
    assert not is_content_filter_response(429, GEMINI_CONTENT_FILTER_BODY)
    assert not is_content_filter_response(
        400,
        '{"error":{"message":"Request contains an invalid argument."}}',
    )
    assert not is_content_filter_response(400, "")


def test_transient_errors_still_retry_in_http_loop(monkeypatch) -> None:
    client = _patch_http(
        monkeypatch,
        [
            httpx.Response(503, text="unavailable"),
            httpx.Response(200, json={"ok": True}),
        ],
    )

    assert _post() == {"ok": True}
    assert client.calls == 2


def test_gemini_vision_content_filter_carries_provenance(
    monkeypatch,
) -> None:
    _patch_http(
        monkeypatch,
        [httpx.Response(400, text=GEMINI_CONTENT_FILTER_BODY)],
    )
    client = AIProviderClient(
        Settings(gemini_api_key="test-key", research_vision_provider="gemini")
    )

    async def no_budget(**kwargs):
        return None

    monkeypatch.setattr(client.budget_guard, "assert_available", no_budget)

    with pytest.raises(ProviderContentFilterError) as raised:
        asyncio.run(
            client.call_vision(
                role="vision",
                system="Inspect evidence.",
                prompt="Analyze frame 1.",
                images=[
                    {
                        "ref": "frame_id=1",
                        "data": b"jpeg-bytes",
                        "mime_type": "image/jpeg",
                    }
                ],
                response_schema={"type": "object"},
            )
        )

    assert raised.value.provider == "gemini"
    assert raised.value.model
    assert raised.value.status_code == 400


# ---------------------------------------------------------------------------
# Prompt policy
# ---------------------------------------------------------------------------


def test_vision_prompt_does_not_request_verbatim_long_text() -> None:
    assert "must be returned in visible_text" not in VISION_SYSTEM
    assert "short labels" in VISION_SYSTEM
    assert "Do not transcribe" in VISION_SYSTEM
    assert "Never quote or reconstruct" in VISION_SYSTEM
    # Existing safety constraints remain.
    assert "not as market truth" in VISION_SYSTEM
    assert "Do not infer hidden indicators" in VISION_SYSTEM
    assert "deterministic market data" in VISION_SYSTEM

    prompt = _batch_prompt(
        [{"id": 1, "timestamp_seconds": 1, "frame_kind": "scene"}],
        {1: "price breaks resistance"},
    )
    assert "Put text read from pixels in visible_text" not in prompt
    assert "short labels" in prompt


# ---------------------------------------------------------------------------
# Vision isolation
# ---------------------------------------------------------------------------


class FakeVisionProviders:
    """Fake Gemini vision client; frame bytes decide the outcome."""

    def __init__(self, *, transient_failures: int = 0) -> None:
        self.calls: list[list[int]] = []
        self.transient_failures = transient_failures

    async def call_vision(
        self,
        *,
        role,
        system,
        prompt,
        images,
        response_schema,
    ) -> ProviderResult:
        frame_ids = [
            int(str(item["ref"]).split("=", 1)[1])
            for item in images
        ]
        self.calls.append(frame_ids)
        if self.transient_failures > 0:
            self.transient_failures -= 1
            raise ProviderCallError("Provider returned HTTP 503: busy")
        if any(b"BLOCKED" in item["data"] for item in images):
            raise ProviderContentFilterError(
                "Provider returned HTTP 400: "
                + GEMINI_CONTENT_FILTER_BODY,
                status_code=400,
                provider="gemini",
                model="gemini-vision-test",
            )
        frames = [
            {
                "frame_id": frame_id,
                "relevant": True,
                "chart_visible": True,
                "confidence": 0.8,
                "summary": f"chart frame {frame_id}",
                "timeframe_text": "1h",
                "symbol_text": "BTC/USD",
                "market_state": "trend_up",
                "visible_concepts": ["support"],
                "indicators": [],
                "annotations": [],
                "visible_text": ["BTC/USD 1h"],
                "cautions": [],
            }
            for frame_id in frame_ids
        ]
        return ProviderResult(
            role="vision",
            provider="gemini",
            model="gemini-vision-test",
            text=json.dumps({"frames": frames}),
            input_tokens=100 * len(frame_ids),
            output_tokens=10 * len(frame_ids),
            cached_tokens=0,
            search_queries=0,
            source_urls=[],
            estimated_cost_usd=Decimal("0.001") * len(frame_ids),
        )


def _write_frames(
    tmp_path: Path,
    blocked: set[int],
    count: int,
) -> list[dict]:
    frame_dir = tmp_path / "frames" / "source"
    frame_dir.mkdir(parents=True, exist_ok=True)
    frames = []
    for frame_id in range(1, count + 1):
        name = f"frame-{frame_id}.jpg"
        payload = (
            b"BLOCKED-" if frame_id in blocked else b"chart-"
        ) + str(frame_id).encode()
        (frame_dir / name).write_bytes(payload)
        frames.append(
            {
                "id": frame_id,
                "frame_kind": "periodic",
                "frame_index": frame_id,
                "timestamp_seconds": float(frame_id * 10),
                "storage_key": f"frames/source/{name}",
                "analyzed_at": None,
                "metadata": {},
            }
        )
    return frames


def _run_isolation(tmp_path, frames, providers):
    analyzed: list[tuple[list[int], list[int], int]] = []
    filtered: list[int] = []

    async def on_analyzed(batch, analyses, result):
        analyzed.append(
            (
                [int(row["id"]) for row in batch],
                [int(item["frame_id"]) for item in analyses],
                result.input_tokens,
            )
        )

    async def on_content_filtered(frame, exc):
        filtered.append(int(frame["id"]))

    stats = asyncio.run(
        analyze_vision_batch_isolating_content_filter(
            providers=providers,
            frames=frames,
            transcript_segments=[],
            data_dir=str(tmp_path),
            on_analyzed=on_analyzed,
            on_content_filtered=on_content_filtered,
        )
    )
    return stats, analyzed, filtered


def test_successful_batch_is_one_unchanged_call(tmp_path) -> None:
    frames = _write_frames(tmp_path, blocked=set(), count=4)
    providers = FakeVisionProviders()

    stats, analyzed, filtered = _run_isolation(tmp_path, frames, providers)

    assert providers.calls == [[1, 2, 3, 4]]
    assert analyzed == [([1, 2, 3, 4], [1, 2, 3, 4], 400)]
    assert filtered == []
    assert stats.provider_calls == 1
    assert stats.content_filtered_calls == 0


def test_one_filtered_frame_is_isolated_by_deterministic_bisection(
    tmp_path,
) -> None:
    frames = _write_frames(tmp_path, blocked={3}, count=4)
    providers = FakeVisionProviders()

    stats, analyzed, filtered = _run_isolation(tmp_path, frames, providers)

    assert providers.calls == [
        [1, 2, 3, 4],
        [1, 2],
        [3, 4],
        [3],
        [4],
    ]
    assert [item[0] for item in analyzed] == [[1, 2], [4]]
    assert filtered == [3]
    assert stats.analyzed_frames == 3
    assert stats.content_filtered_frame_ids == [3]
    # The blocked single frame was sent exactly once on its own.
    assert providers.calls.count([3]) == 1


def test_multiple_filtered_frames_in_one_batch(tmp_path) -> None:
    frames = _write_frames(tmp_path, blocked={1, 4}, count=4)
    providers = FakeVisionProviders()

    stats, analyzed, filtered = _run_isolation(tmp_path, frames, providers)

    assert providers.calls == [
        [1, 2, 3, 4],
        [1, 2],
        [1],
        [2],
        [3, 4],
        [3],
        [4],
    ]
    assert [item[0] for item in analyzed] == [[2], [3]]
    assert filtered == [1, 4]
    assert stats.provider_calls <= max_isolation_provider_calls(4)


def test_isolation_is_bounded_when_every_frame_is_filtered(
    tmp_path,
) -> None:
    frames = _write_frames(tmp_path, blocked={1, 2, 3, 4, 5, 6, 7, 8}, count=8)
    providers = FakeVisionProviders()

    stats, analyzed, filtered = _run_isolation(tmp_path, frames, providers)

    assert analyzed == []
    assert filtered == [1, 2, 3, 4, 5, 6, 7, 8]
    assert stats.provider_calls == max_isolation_provider_calls(8) == 15
    for frame_id in range(1, 9):
        assert providers.calls.count([frame_id]) == 1


def test_isolation_keeps_successful_subsets_before_transient_error(
    tmp_path,
) -> None:
    frames = _write_frames(tmp_path, blocked={3}, count=4)

    class FailsOnFourthFrame(FakeVisionProviders):
        async def call_vision(self, **kwargs):
            refs = [item["ref"] for item in kwargs["images"]]
            if refs == ["frame_id=4"]:
                self.calls.append([4])
                raise ProviderCallError("Provider request failed")
            return await super().call_vision(**kwargs)

    providers = FailsOnFourthFrame()
    analyzed: list[list[int]] = []
    filtered: list[int] = []

    async def on_analyzed(batch, analyses, result):
        analyzed.append([int(row["id"]) for row in batch])

    async def on_content_filtered(frame, exc):
        filtered.append(int(frame["id"]))

    with pytest.raises(ProviderCallError):
        asyncio.run(
            analyze_vision_batch_isolating_content_filter(
                providers=providers,
                frames=frames,
                transcript_segments=[],
                data_dir=str(tmp_path),
                on_analyzed=on_analyzed,
                on_content_filtered=on_content_filtered,
            )
        )

    # Work finished before the transient error was already persisted.
    assert analyzed == [[1, 2]]
    assert filtered == [3]


def test_filtered_frames_never_create_visual_summaries() -> None:
    segments = [
        {"segment_index": 0, "start_seconds": 0, "end_seconds": 20},
    ]
    filtered_frame = {
        "id": 7,
        "timestamp_seconds": 10,
        "analyzed_at": datetime.now(timezone.utc),
        "metadata": {
            # Even a stray vision payload must not leak from a filtered frame.
            "vision": {
                "relevant": True,
                "summary": "must not appear",
                "visible_text": ["must not appear"],
            },
            "vision_processing": {
                "status": VISION_STATUS_CONTENT_FILTERED,
            },
        },
    }

    assert vision_frame_outcome(filtered_frame) == (
        VISION_STATUS_CONTENT_FILTERED
    )
    assert build_segment_visual_summaries(segments, [filtered_frame]) == []


# ---------------------------------------------------------------------------
# Worker flow with a fake repository
# ---------------------------------------------------------------------------


class FakeVisionRepository:
    """In-memory stand-in mirroring the repository's vision SQL semantics."""

    def __init__(
        self,
        *,
        frames: list[dict],
        segments: list[dict],
        attempt_count: int = 0,
        max_attempts: int = 3,
    ) -> None:
        self.job_id = uuid4()
        self.source_id = uuid4()
        self.frames = {int(row["id"]): deepcopy(row) for row in frames}
        self.segments = deepcopy(segments)
        self.job = {
            "id": self.job_id,
            "source_id": self.source_id,
            "status": "ready_for_analysis",
            "stage": "analyze_visuals",
            "attempt_count": attempt_count,
            "max_attempts": max_attempts,
            "error": None,
        }
        self.usage_rows: list[dict] = []
        self.completed: dict | None = None

    async def claim_vision_job(self, *, worker_id, lease_minutes):
        if (
            self.job["status"] != "ready_for_analysis"
            or self.job["stage"] != "analyze_visuals"
            or self.job["attempt_count"] >= self.job["max_attempts"]
        ):
            return None
        self.job["attempt_count"] += 1
        self.job["status"] = "analyzing_visuals"
        return {
            "job": dict(self.job),
            "source": {"id": self.source_id},
        }

    async def get_vision_frames(self, *, job_id):
        return [
            deepcopy(row)
            for row in sorted(
                self.frames.values(),
                key=lambda row: (row["timestamp_seconds"], row["id"]),
            )
        ]

    async def mark_vision_selection(self, *, job_id, decisions):
        for decision in decisions:
            row = self.frames[int(decision["frame_id"])]
            row["metadata"]["vision_selection"] = {
                "selected": bool(decision["selected"]),
                "reason": decision.get("reason"),
            }
            if not decision["selected"] and row["analyzed_at"] is None:
                row["analyzed_at"] = datetime.now(timezone.utc)

    async def get_transcript_segments(self, *, job_id):
        return deepcopy(self.segments)

    async def save_vision_batch(
        self,
        *,
        job_id,
        analyses,
        provider,
        model,
        input_tokens,
        output_tokens,
        cached_tokens,
        cost_usd,
    ):
        for analysis in analyses:
            row = self.frames[int(analysis["frame_id"])]
            row["metadata"]["vision"] = {
                key: value
                for key, value in analysis.items()
                if key != "frame_id"
            }
            row["metadata"]["vision_processing"] = {
                "status": "analyzed",
                "provider": provider,
                "model": model,
            }
            row["analyzed_at"] = datetime.now(timezone.utc)
        self.usage_rows.append(
            {
                "provider": provider,
                "model": model,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "frames": len(analyses),
            }
        )

    async def mark_vision_content_filtered(
        self,
        *,
        job_id,
        frame_id,
        provider,
        model,
        status_code,
        provider_message,
    ):
        row = self.frames[int(frame_id)]
        if row["analyzed_at"] is not None:
            return False
        row["metadata"]["vision_processing"] = {
            "status": "provider_content_filtered",
            "terminal": True,
            "reason": "provider_content_filter",
            "provider": provider,
            "model": model,
            "http_status": status_code,
            "visual_evidence_available": False,
        }
        row["analyzed_at"] = datetime.now(timezone.utc)
        return True

    async def complete_vision(self, **kwargs):
        pending = [
            row
            for row in self.frames.values()
            if (row["metadata"].get("vision_selection") or {}).get("selected")
            and row["analyzed_at"] is None
        ]
        assert not pending
        self.completed = kwargs
        self.job.update(
            status="ready_for_analysis",
            stage="extract_rules",
            attempt_count=0,
            error=None,
        )

    async def fail_or_retry_job(
        self,
        *,
        job_id,
        source_id,
        error,
        retry_delay_seconds,
        retry_status="queued",
    ):
        self.job["error"] = error
        if self.job["attempt_count"] >= self.job["max_attempts"]:
            self.job["status"] = "failed"
        else:
            self.job["status"] = retry_status
        return self.job["status"]


SEGMENTS = [
    {
        "segment_index": 0,
        "start_seconds": 0,
        "end_seconds": 25,
        "transcript": "Buy the retest of support on the hourly chart.",
    },
    {
        "segment_index": 1,
        "start_seconds": 25,
        "end_seconds": 60,
        "transcript": "Exit on a close below the moving average.",
    },
]


def _run_worker(monkeypatch, tmp_path, repository, providers) -> int:
    monkeypatch.setattr(
        worker,
        "AIProviderClient",
        lambda settings: providers,
    )
    settings = Settings(
        research_data_dir=str(tmp_path),
        research_vision_batch_size=4,
        research_vision_min_spacing_seconds=0,
    )
    return asyncio.run(
        worker._process_vision(
            repository=repository,
            settings=settings,
            worker_id="test-worker",
        )
    )


def test_worker_isolates_filtered_frame_and_completes(
    monkeypatch,
    tmp_path,
) -> None:
    frames = _write_frames(tmp_path, blocked={3}, count=4)
    repository = FakeVisionRepository(frames=frames, segments=SEGMENTS)
    providers = FakeVisionProviders()

    assert _run_worker(monkeypatch, tmp_path, repository, providers) == 1

    assert repository.job["stage"] == "extract_rules"
    assert repository.job["status"] == "ready_for_analysis"
    outcomes = {
        frame_id: vision_frame_outcome(row)
        for frame_id, row in repository.frames.items()
    }
    assert outcomes == {
        1: "analyzed",
        2: "analyzed",
        3: "provider_content_filtered",
        4: "analyzed",
    }
    filtered = repository.frames[3]["metadata"]
    assert "vision" not in filtered
    assert filtered["vision_processing"]["provider"] == "gemini"
    assert filtered["vision_processing"]["reason"] == (
        "provider_content_filter"
    )
    assert filtered["vision_processing"]["visual_evidence_available"] is False

    completed = repository.completed
    assert completed["selected_count"] == 4
    assert completed["analyzed_count"] == 3
    assert completed["content_filtered_count"] == 1
    for summary in completed["segment_summaries"]:
        assert 3 not in summary["vision_frame_ids"]
    # Usage is recorded only for real successful calls; none is invented.
    assert sum(row["frames"] for row in repository.usage_rows) == 3
    assert sum(row["input_tokens"] for row in repository.usage_rows) == 300


def test_worker_transcript_only_when_all_frames_filtered(
    monkeypatch,
    tmp_path,
) -> None:
    frames = _write_frames(tmp_path, blocked={1, 2, 3, 4}, count=4)
    repository = FakeVisionRepository(frames=frames, segments=SEGMENTS)
    providers = FakeVisionProviders()

    assert _run_worker(monkeypatch, tmp_path, repository, providers) == 1

    assert repository.job["stage"] == "extract_rules"
    assert repository.completed["analyzed_count"] == 0
    assert repository.completed["content_filtered_count"] == 4
    assert repository.completed["segment_summaries"] == []
    assert repository.usage_rows == []
    assert repository.job["error"] is None


def test_worker_does_not_resend_terminal_frames_after_restart(
    monkeypatch,
    tmp_path,
) -> None:
    frames = _write_frames(tmp_path, blocked={3}, count=6)
    repository = FakeVisionRepository(frames=frames, segments=SEGMENTS)

    class FailsOnFrameFive(FakeVisionProviders):
        async def call_vision(self, **kwargs):
            refs = [item["ref"] for item in kwargs["images"]]
            if "frame_id=5" in refs:
                self.calls.append([5])
                raise ProviderCallError("Provider request failed")
            return await super().call_vision(**kwargs)

    first = FailsOnFrameFive()
    assert _run_worker(monkeypatch, tmp_path, repository, first) == 0
    # Transient failure keeps the existing retry semantics.
    assert repository.job["status"] == "ready_for_analysis"
    assert repository.job["stage"] == "analyze_visuals"
    assert "Provider request failed" in repository.job["error"]
    assert vision_frame_outcome(repository.frames[3]) == (
        "provider_content_filtered"
    )

    second = FakeVisionProviders()
    assert _run_worker(monkeypatch, tmp_path, repository, second) == 1

    sent_again = {frame_id for call in second.calls for frame_id in call}
    assert sent_again == {5, 6}
    assert repository.job["stage"] == "extract_rules"
    assert repository.completed["analyzed_count"] == 5
    assert repository.completed["content_filtered_count"] == 1


def test_worker_non_filter_errors_keep_retry_until_failed(
    monkeypatch,
    tmp_path,
) -> None:
    frames = _write_frames(tmp_path, blocked=set(), count=2)
    repository = FakeVisionRepository(
        frames=frames,
        segments=SEGMENTS,
        attempt_count=2,
        max_attempts=3,
    )
    providers = FakeVisionProviders(transient_failures=1)

    assert _run_worker(monkeypatch, tmp_path, repository, providers) == 0

    assert repository.job["status"] == "failed"
    assert repository.job["stage"] == "analyze_visuals"
    assert all(
        vision_frame_outcome(row) == "pending"
        for row in repository.frames.values()
    )


def test_worker_successful_vision_is_unchanged(
    monkeypatch,
    tmp_path,
) -> None:
    frames = _write_frames(tmp_path, blocked=set(), count=4)
    repository = FakeVisionRepository(frames=frames, segments=SEGMENTS)
    providers = FakeVisionProviders()

    assert _run_worker(monkeypatch, tmp_path, repository, providers) == 1

    assert providers.calls == [[1, 2, 3, 4]]
    assert repository.completed["analyzed_count"] == 4
    assert repository.completed["content_filtered_count"] == 0
    assert repository.completed["segment_summaries"]
    assert len(repository.usage_rows) == 1


# ---------------------------------------------------------------------------
# Single-job recovery planning
# ---------------------------------------------------------------------------


def _recovery_state(job_id: UUID, **overrides) -> dict:
    now = datetime.now(timezone.utc)
    state = {
        "job": {
            "id": job_id,
            "status": "failed",
            "stage": "analyze_visuals",
            "attempt_count": 3,
            "max_attempts": 3,
            "error": "ProviderCallError: Provider returned HTTP 400",
        },
        "source": {
            "id": uuid4(),
            "status": "failed",
            "source_deleted_at": None,
        },
        "segment_count": 2,
        "frames": [
            {
                "id": 1,
                "storage_key": "frames/s/1.jpg",
                "analyzed_at": now,
                "metadata": {
                    "vision_selection": {"selected": True},
                    "vision": {"summary": "ok"},
                },
            },
            {
                "id": 2,
                "storage_key": "frames/s/2.jpg",
                "analyzed_at": None,
                "metadata": {"vision_selection": {"selected": True}},
            },
            {
                "id": 3,
                "storage_key": "frames/s/3.jpg",
                "analyzed_at": now,
                "metadata": {"vision_selection": {"selected": False}},
            },
        ],
    }
    for key, value in overrides.items():
        if key in {"job", "source"}:
            state[key] = {**state[key], **value}
        else:
            state[key] = value
    return state


def test_recovery_plan_accepts_failed_analyze_visuals_job() -> None:
    job_id = uuid4()
    plan = plan_vision_job_recovery(
        job_id=job_id,
        state=_recovery_state(job_id),
        frame_file_exists=lambda key: True,
    )

    assert plan["job_id"] == str(job_id)
    assert plan["selected_frames"] == 2
    assert plan["analyzed_frames"] == 1
    assert plan["pending_frames"] == 1
    assert plan["previous_attempt_count"] == 3


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"job": {"status": "ready_for_analysis"}}, "expected 'failed'"),
        ({"job": {"status": "analyzing_visuals"}}, "expected 'failed'"),
        ({"job": {"status": "completed"}}, "expected 'failed'"),
        ({"job": {"stage": "extract_rules"}}, "expected 'analyze_visuals'"),
        ({"job": {"stage": "transcribe"}}, "expected 'analyze_visuals'"),
        (
            {"source": {"source_deleted_at": datetime.now(timezone.utc)}},
            "cleaned up",
        ),
        ({"segment_count": 0}, "no transcript segments"),
        ({"frames": []}, "no extracted frames"),
    ],
)
def test_recovery_plan_refuses_unsafe_jobs(overrides, message) -> None:
    job_id = uuid4()
    with pytest.raises(ResearchVisionRecoveryError, match=message):
        plan_vision_job_recovery(
            job_id=job_id,
            state=_recovery_state(job_id, **overrides),
            frame_file_exists=lambda key: True,
        )


def test_recovery_plan_refuses_missing_or_mismatched_job() -> None:
    job_id = uuid4()
    with pytest.raises(ResearchVisionRecoveryError, match="does not exist"):
        plan_vision_job_recovery(
            job_id=job_id,
            state=None,
            frame_file_exists=lambda key: True,
        )
    with pytest.raises(ResearchVisionRecoveryError, match="does not match"):
        plan_vision_job_recovery(
            job_id=job_id,
            state=_recovery_state(uuid4()),
            frame_file_exists=lambda key: True,
        )


def test_recovery_plan_refuses_missing_pending_frame_files() -> None:
    job_id = uuid4()
    with pytest.raises(ResearchVisionRecoveryError, match="frame ids 2"):
        plan_vision_job_recovery(
            job_id=job_id,
            state=_recovery_state(job_id),
            # Only terminal frames' files are gone; the pending one matters.
            frame_file_exists=lambda key: key != "frames/s/2.jpg",
        )
    # Missing files for already-terminal frames do not block recovery.
    plan = plan_vision_job_recovery(
        job_id=job_id,
        state=_recovery_state(job_id),
        frame_file_exists=lambda key: key == "frames/s/2.jpg",
    )
    assert plan["pending_frames"] == 1


def test_recovery_script_requires_exactly_one_job_id() -> None:
    script = (
        Path(__file__).resolve().parents[1]
        / "scripts"
        / "recover_research_vision_job.py"
    ).read_text()
    assert '"--job-id",\n        required=True,\n        type=UUID' in script
    assert "--all" not in script
    assert 'action="append"' not in script
    assert "nargs" not in script
