"""Research vision provider: DeepSeek default, Gemini option, no fallback."""

import asyncio
import base64
import json
import struct
from decimal import Decimal

import pytest

from app.ai.catalog import (
    MODEL_SPECS,
    VISION_MODEL_SPECS,
    estimate_cost_usd,
    get_model_spec,
    max_cost_usd,
    max_input_tokens_per_image,
    resolve_model_spec,
    vision_model_spec,
)
from app.ai.providers import (
    DEEPSEEK_VISION_MAX_IMAGES,
    AIProviderClient,
    AIProviderDisabledError,
    ProviderCallError,
    ProviderContentFilterError,
    VisionImageRejectedError,
    ai_role_provider_configured,
    detect_image_mime,
    image_dimensions,
    prepare_deepseek_vision_images,
)
from app.config import Settings
from app.services.research_vision import (
    build_segment_visual_summaries,
    parse_vision_response,
    select_vision_frames,
    vision_frame_context,
    ResearchVisionError,
)


def png_bytes(width: int = 64, height: int = 48, tail: bytes = b"") -> bytes:
    return (
        b"\x89PNG\r\n\x1a\n"
        + b"\x00\x00\x00\rIHDR"
        + struct.pack(">II", width, height)
        + b"\x08\x02\x00\x00\x00"
        + tail
    )


def jpeg_bytes(width: int = 1280, height: int = 720) -> bytes:
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00" + b"\x00" * 9
    sof0 = b"\xff\xc0" + struct.pack(">HBHH", 17, 8, height, width) + b"\x00" * 10
    return b"\xff\xd8" + app0 + sof0 + b"\xff\xd9"


def deepseek_payload(text: str, finish_reason: str = "stop") -> dict:
    return {
        "choices": [
            {
                "message": {"content": text},
                "finish_reason": finish_reason,
            }
        ],
        "usage": {
            "prompt_tokens": 2100,
            "completion_tokens": 300,
            "prompt_tokens_details": {"cached_tokens": 0},
        },
    }


class Recorder:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[dict] = []

    async def __call__(self, *, url, headers, json_body, timeout_seconds=90.0):
        self.calls.append(
            {
                "url": url,
                "headers": headers,
                "body": json_body,
                "timeout": timeout_seconds,
            }
        )
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def _client(monkeypatch, settings: Settings, responses) -> tuple[AIProviderClient, Recorder, list]:
    recorder = Recorder(responses)
    monkeypatch.setattr("app.ai.providers._post_json", recorder)
    client = AIProviderClient(settings)
    budget_calls: list[dict] = []

    async def budget(**kwargs):
        budget_calls.append(kwargs)

    monkeypatch.setattr(client.budget_guard, "assert_available", budget)
    return client, recorder, budget_calls


def _vision(client: AIProviderClient, images) -> object:
    return asyncio.run(
        client.call_vision(
            role="vision",
            system="Inspect evidence.",
            prompt="Analyze frame 1.",
            images=images,
            response_schema={
                "type": "object",
                "required": ["frames"],
                "properties": {"frames": {"type": "array"}},
            },
        )
    )


# --- settings and spec resolution -------------------------------------


def test_vision_provider_defaults_to_deepseek() -> None:
    settings = Settings()
    assert settings.research_vision_provider == "deepseek"
    spec = resolve_model_spec("vision", settings)
    assert spec.provider == "deepseek"
    assert spec.model == "deepseek-flash"
    assert spec.deepseek_thinking == "disabled"
    assert spec.max_output_tokens >= VISION_MODEL_SPECS["gemini"].max_output_tokens
    assert get_model_spec("vision") == spec


def test_vision_provider_gemini_option() -> None:
    settings = Settings(research_vision_provider=" Gemini ")
    assert settings.research_vision_provider == "gemini"
    spec = resolve_model_spec("vision", settings)
    assert (spec.provider, spec.model) == ("gemini", "gemini-3.8-flash")
    assert spec.max_output_tokens == 3200


def test_vision_provider_invalid_is_rejected() -> None:
    with pytest.raises(ValueError, match="RESEARCH_VISION_PROVIDER"):
        Settings(research_vision_provider="openai")
    with pytest.raises(ValueError):
        vision_model_spec("openai")


def test_other_roles_resolve_like_get_model_spec() -> None:
    settings = Settings(research_vision_provider="gemini")
    for role in MODEL_SPECS:
        if role == "vision":
            continue
        assert resolve_model_spec(role, settings) == get_model_spec(role)


def test_vision_provider_configured_follows_setting() -> None:
    deepseek_only = Settings(deepseek_api_key="k", gemini_api_key="")
    assert ai_role_provider_configured(deepseek_only, "vision")
    gemini_selected = Settings(
        deepseek_api_key="k",
        gemini_api_key="",
        research_vision_provider="gemini",
    )
    assert not ai_role_provider_configured(gemini_selected, "vision")


# --- cost bound -----------------------------------------------------------


def test_max_cost_counts_images_as_input_tokens() -> None:
    spec = VISION_MODEL_SPECS["deepseek"]
    without = max_cost_usd(spec=spec, input_tokens=5000)
    with_images = max_cost_usd(spec=spec, input_tokens=5000, image_count=4)
    assert max_input_tokens_per_image(spec) == 1024
    assert with_images == max_cost_usd(spec=spec, input_tokens=5000 + 4 * 1024)
    assert with_images > without
    # Existing callers without image_count are unchanged.
    assert max_cost_usd(spec=spec, input_tokens=5000, image_count=0) == without
    with pytest.raises(ValueError):
        max_cost_usd(spec=spec, input_tokens=1, image_count=-1)


def test_max_cost_with_images_bounds_real_deepseek_cost() -> None:
    spec = VISION_MODEL_SPECS["deepseek"]
    bound = max_cost_usd(spec=spec, input_tokens=3000, image_count=4)
    actual = estimate_cost_usd(
        spec=spec,
        input_tokens=3000 + 4 * 1024,
        output_tokens=spec.max_output_tokens,
    )
    assert bound >= actual > Decimal("0")


def test_gemini_image_bound_is_conservative() -> None:
    assert max_input_tokens_per_image(VISION_MODEL_SPECS["gemini"]) >= 1024


# --- image detection and limits -------------------------------------------


def test_image_mime_and_dimensions_from_bytes() -> None:
    assert detect_image_mime(png_bytes()) == "image/png"
    assert image_dimensions(png_bytes(640, 480), "image/png") == (640, 480)
    assert detect_image_mime(jpeg_bytes()) == "image/jpeg"
    assert image_dimensions(jpeg_bytes(1280, 720), "image/jpeg") == (1280, 720)
    gif = b"GIF89a" + struct.pack("<HH", 30, 20) + b"\x00" * 4
    assert detect_image_mime(gif) == "image/gif"
    assert image_dimensions(gif, "image/gif") == (30, 20)
    webp = b"RIFF" + b"\x00" * 4 + b"WEBPVP8X" + b"\x00" * 8 + (99).to_bytes(3, "little") + (49).to_bytes(3, "little")
    assert detect_image_mime(webp) == "image/webp"
    assert image_dimensions(webp, "image/webp") == (100, 50)
    assert detect_image_mime(b"%PDF-1.7") is None


def test_prepare_uses_detected_mime_not_declared() -> None:
    prepared = prepare_deepseek_vision_images(
        [{"ref": "frame_id=1", "data": png_bytes(), "mime_type": "image/jpeg"}]
    )
    assert prepared[0]["mime_type"] == "image/png"
    assert prepared[0]["url"].startswith("data:image/png;base64,")
    assert base64.b64decode(prepared[0]["url"].split(",", 1)[1]) == png_bytes()


def test_prepare_rejects_unsupported_format() -> None:
    with pytest.raises(VisionImageRejectedError, match="Unsupported"):
        prepare_deepseek_vision_images([{"ref": "r", "data": b"not an image"}])


def test_prepare_rejects_oversized_side() -> None:
    with pytest.raises(VisionImageRejectedError, match="8192"):
        prepare_deepseek_vision_images([{"ref": "r", "data": png_bytes(8193, 10)}])
    prepare_deepseek_vision_images([{"ref": "r", "data": png_bytes(8192, 10)}])


def test_prepare_uses_4096_side_limit_from_15_images() -> None:
    images = [{"ref": f"r{i}", "data": png_bytes(4097, 10)} for i in range(15)]
    with pytest.raises(VisionImageRejectedError, match="4096"):
        prepare_deepseek_vision_images(images)
    prepare_deepseek_vision_images(images[:14])


def test_prepare_rejects_too_many_images() -> None:
    images = [{"ref": "r", "data": png_bytes()}] * (DEEPSEEK_VISION_MAX_IMAGES + 1)
    with pytest.raises(VisionImageRejectedError, match="600"):
        prepare_deepseek_vision_images(images)


def test_prepare_rejects_oversized_base64(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.ai.providers.DEEPSEEK_VISION_MAX_IMAGE_BASE64_BYTES", 64
    )
    with pytest.raises(VisionImageRejectedError, match="32 MiB"):
        prepare_deepseek_vision_images(
            [{"ref": "r", "data": png_bytes(tail=b"\x00" * 200)}]
        )


def test_request_body_limit_rejected_before_send(monkeypatch) -> None:
    monkeypatch.setattr("app.ai.providers.DEEPSEEK_VISION_MAX_REQUEST_BYTES", 100)
    client, recorder, _ = _client(
        monkeypatch, Settings(deepseek_api_key="k"), []
    )
    with pytest.raises(VisionImageRejectedError, match="48 MiB"):
        _vision(client, [{"ref": "frame_id=1", "data": png_bytes()}])
    assert recorder.calls == []


# --- DeepSeek vision call -------------------------------------------------


def test_deepseek_vision_request_body(monkeypatch) -> None:
    client, recorder, budget_calls = _client(
        monkeypatch,
        Settings(deepseek_api_key="ds-key"),
        [deepseek_payload('{"frames": []}')],
    )
    result = _vision(
        client,
        [
            {"ref": "frame_id=1", "data": jpeg_bytes(), "mime_type": "image/jpeg"},
            {"ref": "frame_id=2", "data": png_bytes(), "mime_type": "image/png"},
        ],
    )

    call = recorder.calls[0]
    assert call["url"] == "https://api.deepseek.com/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer ds-key"
    assert call["timeout"] == 180.0
    body = call["body"]
    assert body["model"] == "deepseek-flash"
    assert body["response_format"] == {"type": "json_object"}
    assert body["thinking"] == {"type": "disabled"}
    assert "reasoning_effort" not in body
    assert body["max_tokens"] == VISION_MODEL_SPECS["deepseek"].max_output_tokens
    system, user = body["messages"]
    assert system["role"] == "system" and isinstance(system["content"], str)
    assert '"required": ["frames"]' in system["content"]
    assert "json" in system["content"].lower()
    assert user["role"] == "user"
    content = user["content"]
    assert content[0] == {"type": "text", "text": "Analyze frame 1."}
    assert content[1] == {"type": "text", "text": "Image reference: frame_id=1"}
    assert content[2]["type"] == "image_url"
    assert content[2]["image_url"]["detail"] == "auto"
    assert content[2]["image_url"]["url"] == (
        "data:image/jpeg;base64," + base64.b64encode(jpeg_bytes()).decode()
    )
    assert content[3] == {"type": "text", "text": "Image reference: frame_id=2"}
    assert content[4]["image_url"]["url"].startswith("data:image/png;base64,")
    assert len(content) == 5
    # Images only in the user message.
    assert all(isinstance(message["content"], str) for message in body["messages"][:1])

    assert result.provider == "deepseek"
    assert result.model == "deepseek-flash"
    assert result.text == '{"frames": []}'
    assert result.input_tokens == 2100
    assert result.output_tokens == 300
    assert result.estimated_cost_usd > 0
    assert budget_calls == [{"provider": "deepseek", "role": "vision"}]


def test_deepseek_vision_raises_on_length(monkeypatch) -> None:
    client, _, _ = _client(
        monkeypatch,
        Settings(deepseek_api_key="k"),
        [deepseek_payload('{"frames": [', finish_reason="length")],
    )
    with pytest.raises(ProviderCallError, match="max_tokens"):
        _vision(client, [{"ref": "frame_id=1", "data": png_bytes()}])


def test_deepseek_vision_raises_on_empty_content(monkeypatch) -> None:
    client, _, _ = _client(
        monkeypatch,
        Settings(deepseek_api_key="k"),
        [deepseek_payload("  ")],
    )
    with pytest.raises(ProviderCallError, match="no model text"):
        _vision(client, [{"ref": "frame_id=1", "data": png_bytes()}])


def test_deepseek_content_filter_finish_reason(monkeypatch) -> None:
    client, _, _ = _client(
        monkeypatch,
        Settings(deepseek_api_key="k"),
        [deepseek_payload("", finish_reason="content_filter")],
    )
    with pytest.raises(ProviderContentFilterError) as raised:
        _vision(client, [{"ref": "frame_id=1", "data": png_bytes()}])
    assert raised.value.provider == "deepseek"
    assert raised.value.model == "deepseek-flash"


def test_deepseek_http_error_is_ordinary_and_never_calls_gemini(monkeypatch) -> None:
    client, recorder, budget_calls = _client(
        monkeypatch,
        Settings(deepseek_api_key="k", gemini_api_key="g"),
        [ProviderCallError("Provider returned HTTP 400: bad request")],
    )
    gemini_calls: list = []

    async def gemini_spy(*args, **kwargs):
        gemini_calls.append(1)
        raise AssertionError("Gemini must never be called automatically")

    monkeypatch.setattr(client, "_call_gemini_vision", gemini_spy)
    with pytest.raises(ProviderCallError) as raised:
        _vision(client, [{"ref": "frame_id=1", "data": png_bytes()}])
    assert not isinstance(raised.value, ProviderContentFilterError)
    assert gemini_calls == []
    assert len(recorder.calls) == 1
    assert "api.deepseek.com" in recorder.calls[0]["url"]
    assert budget_calls == [{"provider": "deepseek", "role": "vision"}]


def test_gemini_selected_never_calls_deepseek(monkeypatch) -> None:
    client, recorder, budget_calls = _client(
        monkeypatch,
        Settings(deepseek_api_key="k", gemini_api_key="g", research_vision_provider="gemini"),
        [ProviderCallError("Provider returned HTTP 500: boom")],
    )
    with pytest.raises(ProviderCallError):
        _vision(client, [{"ref": "frame_id=1", "data": png_bytes()}])
    assert len(recorder.calls) == 1
    assert "generativelanguage.googleapis.com" in recorder.calls[0]["url"]
    assert budget_calls == [{"provider": "gemini", "role": "vision"}]


def test_vision_kill_switch_blocks_before_any_call(monkeypatch) -> None:
    monkeypatch.setattr(
        Settings, "ai_role_enabled", lambda self, role: role != "vision"
    )
    client, recorder, budget_calls = _client(
        monkeypatch, Settings(deepseek_api_key="k"), []
    )
    with pytest.raises(AIProviderDisabledError):
        _vision(client, [{"ref": "frame_id=1", "data": png_bytes()}])
    assert recorder.calls == []
    assert budget_calls == []


def test_rejected_image_is_not_sent_and_not_budget_checked(monkeypatch) -> None:
    client, recorder, budget_calls = _client(
        monkeypatch, Settings(deepseek_api_key="k"), []
    )
    with pytest.raises(VisionImageRejectedError):
        _vision(client, [{"ref": "frame_id=1", "data": b"garbage"}])
    assert recorder.calls == []
    assert budget_calls == []


def test_parse_vision_response_errors_are_provider_neutral() -> None:
    with pytest.raises(ResearchVisionError) as raised:
        parse_vision_response("not json", expected_frame_ids={1})
    assert "Gemini" not in str(raised.value)
    with pytest.raises(ResearchVisionError) as raised:
        parse_vision_response(json.dumps({"frames": []}), expected_frame_ids={1})
    assert "Gemini" not in str(raised.value)
    assert "vision provider" in str(raised.value).lower()


# --- document figures -----------------------------------------------------


def _write(tmp_path, name: str, payload: bytes) -> str:
    frame_dir = tmp_path / "frames" / "source"
    frame_dir.mkdir(parents=True, exist_ok=True)
    (frame_dir / name).write_bytes(payload)
    return f"frames/source/{name}"


def test_document_images_selected_like_source_images(tmp_path) -> None:
    frames = [
        {
            "id": 1,
            "frame_kind": "document_image",
            "timestamp_seconds": 0,
            "storage_key": _write(tmp_path, "doc-1.png", png_bytes(tail=b"a")),
            "metadata": {"segment_index": 2},
        },
        {
            "id": 2,
            "frame_kind": "document_image",
            "timestamp_seconds": 0,
            "storage_key": _write(tmp_path, "doc-2.png", png_bytes(tail=b"b")),
            "metadata": {"segment_index": 0},
        },
        {
            "id": 3,
            "frame_kind": "document_image",
            "timestamp_seconds": 0,
            "storage_key": _write(tmp_path, "doc-3.png", png_bytes(tail=b"a")),
            "metadata": {"segment_index": 5},
        },
        {
            "id": 4,
            "frame_kind": "document_image",
            "timestamp_seconds": 0,
            "storage_key": _write(tmp_path, "doc-4.png", png_bytes(tail=b"c")),
            "metadata": {"segment_index": 1},
        },
        {
            "id": 5,
            "frame_kind": "document_image",
            "timestamp_seconds": 0,
            "storage_key": _write(tmp_path, "doc-5.png", png_bytes(tail=b"d")),
            "metadata": {"segment_index": 7},
        },
        {
            "id": 6,
            "frame_kind": "document_image",
            "timestamp_seconds": 0,
            "storage_key": _write(tmp_path, "doc-6.png", png_bytes(tail=b"e")),
            "metadata": {"segment_index": 8},
        },
    ]
    # Scene/trigger quotas of 0 do not limit document figures; the shared
    # timestamp 0 does not trigger the spacing rule.
    selection = select_vision_frames(
        frames,
        data_dir=str(tmp_path),
        max_frames=4,
        max_trigger_frames=0,
        max_scene_frames=0,
        minimum_spacing_seconds=2,
    )
    assert [row["id"] for row in selection.selected] == [2, 4, 1, 5]
    reasons = {row["frame_id"]: row["reason"] for row in selection.decisions}
    assert reasons[3] == "exact_duplicate"
    assert reasons[6] == "global_cap"
    assert reasons[1] == reasons[2] == reasons[4] == reasons[5] == "selected"


def test_document_images_rank_before_video_kinds(tmp_path) -> None:
    frames = [
        {
            "id": 10,
            "frame_kind": "periodic",
            "timestamp_seconds": 0,
            "storage_key": _write(tmp_path, "p.png", png_bytes(tail=b"p")),
        },
        {
            "id": 11,
            "frame_kind": "document_image",
            "timestamp_seconds": 0,
            "storage_key": _write(tmp_path, "d.png", png_bytes(tail=b"d")),
            "metadata": {"segment_index": 0},
        },
    ]
    selection = select_vision_frames(
        frames,
        data_dir=str(tmp_path),
        max_frames=1,
        max_trigger_frames=1,
        max_scene_frames=1,
        minimum_spacing_seconds=0,
    )
    assert [row["id"] for row in selection.selected] == [11]


def test_document_figure_context_is_its_section() -> None:
    segments = [
        {"segment_index": 0, "start_seconds": 0, "end_seconds": 0, "transcript": "Intro text."},
        {"segment_index": 1, "start_seconds": 0, "end_seconds": 0, "transcript": "Breakout needs volume."},
    ]
    figure = {"id": 7, "frame_kind": "document_image", "timestamp_seconds": 0, "metadata": {"segment_index": 1}}
    assert vision_frame_context(figure, segments) == "Breakout needs volume."
    video = {"id": 8, "frame_kind": "scene", "timestamp_seconds": 0}
    assert "Intro text." in vision_frame_context(video, segments)


def _analyzed(frame_id: int, segment_index: int | None, summary: str, *, relevant=True) -> dict:
    metadata: dict = {"vision": {"relevant": relevant, "chart_visible": relevant, "summary": summary}}
    if segment_index is not None:
        metadata["segment_index"] = segment_index
    return {
        "id": frame_id,
        "frame_kind": "document_image" if segment_index is not None else "scene",
        "timestamp_seconds": 0,
        "metadata": metadata,
    }


def test_document_figures_attach_by_segment_index() -> None:
    segments = [
        {"segment_index": index, "start_seconds": 0, "end_seconds": 0, "metadata": {"source_kind": "document"}}
        for index in range(3)
    ]
    summaries = build_segment_visual_summaries(
        segments,
        [
            _analyzed(21, 2, "Cup and handle on daily chart."),
            _analyzed(20, 2, "Volume spike at breakout."),
            _analyzed(22, 0, "Moving average crossover."),
            _analyzed(23, 1, "Decorative ornament.", relevant=False),
        ],
    )
    by_index = {row["segment_index"]: row for row in summaries}
    assert set(by_index) == {0, 2}
    assert by_index[2]["vision_frame_ids"] == [20, 21]
    assert by_index[0]["vision_frame_ids"] == [22]
    assert "[figure frame_id=20] Volume spike" in by_index[2]["visual_summary"]
    # Segment 0 never receives segment 2's figures by timestamp.
    assert "Cup and handle" not in by_index[0]["visual_summary"]


def test_document_section_without_figures_borrows_nothing() -> None:
    segments = [
        {"segment_index": 0, "start_seconds": 0, "end_seconds": 0, "metadata": {"source_kind": "document"}},
        {"segment_index": 1, "start_seconds": 0, "end_seconds": 0, "metadata": {"source_kind": "document"}},
    ]
    summaries = build_segment_visual_summaries(
        segments,
        [_analyzed(30, 1, "Head and shoulders.")],
    )
    assert [row["segment_index"] for row in summaries] == [1]


def test_video_frames_keep_timestamp_matching() -> None:
    segments = [{"segment_index": 0, "start_seconds": 10, "end_seconds": 20}]
    frame = _analyzed(40, None, "Resistance line.")
    frame["timestamp_seconds"] = 15
    summaries = build_segment_visual_summaries(segments, [frame])
    assert summaries[0]["vision_frame_ids"] == [40]
    assert summaries[0]["visual_summary"].startswith("[15.0s]")
