import asyncio
import base64
from pathlib import Path

import pytest

from app.ai.catalog import get_model_spec
from app.ai.providers import (
    AIProviderClient,
    ai_role_provider_configured,
)
from app.config import Settings
from app.services.research_ingestion import (
    ResearchIngestionError,
    resolve_storage_key,
    validate_youtube_url,
)
from app.services.research_media import (
    AudioChunk,
    _transcribe_chunk,
    expected_periodic_count,
    parse_scene_timestamps,
    transcript_trigger_points,
)
from app.services.research_vision import (
    build_segment_visual_summaries,
    parse_vision_response,
    select_vision_frames,
)
from app.services.research_rules import (
    attach_reviews,
    build_evidence_bundle,
    build_reextraction_focus,
    candidate_record,
    concepts_by_segment,
    entry_rule_contradictions,
    extraction_prompt,
    normalize_extraction,
    normalize_review,
    parse_json_payload,
    review_is_complete,
)


def test_entry_rule_consistency_rejects_impossible_structure() -> None:
    contradictions = entry_rule_contradictions(
        [
            {
                "timeframe_minutes": 1440,
                "feature": "trend_direction",
                "operator": "eq",
                "value": "downtrend",
            },
            {
                "timeframe_minutes": 1440,
                "feature": "higher_high",
                "operator": "eq",
                "value": True,
            },
        ]
    )

    assert any(
        item["code"] == "structure_state_conflict"
        for item in contradictions
    )


def test_entry_rule_consistency_accepts_coherent_uptrend() -> None:
    contradictions = entry_rule_contradictions(
        [
            {
                "timeframe_minutes": 1440,
                "feature": "market_structure",
                "operator": "eq",
                "value": "uptrend",
            },
            {
                "timeframe_minutes": 1440,
                "feature": "higher_high",
                "operator": "eq",
                "value": True,
            },
            {
                "timeframe_minutes": 1440,
                "feature": "higher_low",
                "operator": "eq",
                "value": True,
            },
        ]
    )

    assert contradictions == []


def test_entry_rule_consistency_rejects_empty_numeric_intersection() -> None:
    contradictions = entry_rule_contradictions(
        [
            {
                "timeframe_minutes": 15,
                "feature": "rsi_14",
                "operator": "gt",
                "value": 70,
            },
            {
                "timeframe_minutes": 15,
                "feature": "rsi_14",
                "operator": "lt",
                "value": 30,
            },
        ]
    )

    assert any(
        item["code"] == "empty_numeric_intersection"
        for item in contradictions
    )


def test_youtube_url_validation_accepts_supported_hosts() -> None:
    assert validate_youtube_url(
        "https://www.youtube.com/watch?v=abc123"
    ).startswith("https://www.youtube.com/")
    assert validate_youtube_url(
        "https://youtu.be/abc123"
    ) == "https://youtu.be/abc123"


@pytest.mark.parametrize(
    "url",
    [
        "http://youtube.com/watch?v=abc",
        "https://youtube.com.evil.test/watch?v=abc",
        "https://127.0.0.1/video.mp4",
        "https://example.com/video.mp4",
    ],
)
def test_youtube_url_validation_rejects_unsafe_or_unsupported_urls(
    url: str,
) -> None:
    with pytest.raises(ResearchIngestionError):
        validate_youtube_url(url)


def test_storage_key_cannot_escape_research_root(
    tmp_path: Path,
) -> None:
    with pytest.raises(
        ResearchIngestionError,
        match="Invalid research storage key",
    ):
        resolve_storage_key(
            str(tmp_path),
            "../outside/video.mp4",
        )


def test_research_rule_critic_uses_catalog_provider_key() -> None:
    settings = Settings(openai_api_key="test-openai-key")
    spec = get_model_spec("research_rules_critic")

    assert spec.provider == "openai"
    assert ai_role_provider_configured(
        settings,
        "research_rules_critic",
    ) is True
    # The critic never falls back to a Kimi key; KIMI_API_KEY exists again
    # only for the Strategy Lab AI panel (owner's decision 2026-10-28).
    assert ai_role_provider_configured(
        Settings(kimi_api_key="test-kimi-key"),
        "research_rules_critic",
    ) is False


def test_research_workers_do_not_reference_removed_kimi_setting() -> None:
    research_worker = Path("app/workers/research.py").read_text(
        encoding="utf-8"
    )
    review_worker = Path("app/workers/research_review.py").read_text(
        encoding="utf-8"
    )

    assert "settings.kimi_api_key" not in research_worker
    assert "settings.kimi_api_key" not in review_worker
    assert "research_rules_critic" in review_worker


def test_research_feature_requires_database_url() -> None:
    with pytest.raises(
        ValueError,
        match="DATABASE_URL is required",
    ):
        Settings(
            research_learning_enabled=True,
            database_url="",
        )


def test_research_schema_extends_existing_learning_engine() -> None:
    migration = Path(
        "postgres/migrations/003_research_learning.sql"
    ).read_text(encoding="utf-8").lower()

    assert "create table public.research_sources" in migration
    assert "create table public.research_jobs" in migration
    assert "create table public.research_segments" in migration
    assert "create table public.strategy_candidates" in migration
    assert "alter table public.ai_usage" in migration
    assert "research_job_id" in migration


def test_youtube_downloader_uses_configured_size_limit() -> None:
    source = Path(
        "app/services/research_ingestion.py"
    ).read_text(encoding="utf-8")

    assert '"max_filesize": max_bytes' in source
    assert "path.stat().st_size > max_bytes" in source


def test_scene_timestamp_parser_reads_ffmpeg_showinfo() -> None:
    stderr = (
        "[Parsed_showinfo_1] n:0 pts:100 pts_time:4.250 pos:0\n"
        "[Parsed_showinfo_1] n:1 pts:200 pts_time:9.875 pos:0\n"
    )

    assert parse_scene_timestamps(stderr) == [4.25, 9.875]


def test_transcript_trigger_points_find_trading_terms() -> None:
    points = transcript_trigger_points(
        [
            {
                "start_seconds": "10",
                "end_seconds": "14",
                "transcript": "We wait for a liquidity sweep into support.",
            },
            {
                "start_seconds": "30",
                "end_seconds": "34",
                "transcript": "The entry comes after the retest.",
            },
        ],
        max_frames=10,
    )

    assert points[0][0] == 12.0
    assert "liquidity" in points[0][1]
    assert "support" in points[0][1]
    assert points[1][0] == 32.0
    assert "entry" in points[1][1]
    assert "retest" in points[1][1]


def test_periodic_frame_count_is_bounded() -> None:
    assert expected_periodic_count(
        duration_seconds=95,
        every_seconds=10,
        max_frames=1200,
    ) == 10
    assert expected_periodic_count(
        duration_seconds=20000,
        every_seconds=10,
        max_frames=1200,
    ) == 1200


def test_research_media_schema_exists() -> None:
    migration = Path(
        "postgres/migrations/004_research_media.sql"
    ).read_text(encoding="utf-8").lower()

    assert "create table public.research_frames" in migration
    assert "transcript_trigger" in migration


def test_timestamp_transcription_is_explicitly_configured() -> None:
    settings = Settings(
        research_transcription_model="whisper-1",
    )

    assert settings.research_transcription_model == "whisper-1"
    assert settings.research_audio_chunk_seconds == 900


def test_transcription_runs_sync_multipart_in_thread(
    tmp_path: Path,
    monkeypatch,
) -> None:
    audio_path = tmp_path / "chunk.mp3"
    audio_path.write_bytes(b"fake-audio")
    captured = {}

    class FakeResponse:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "language": "en",
                "segments": [
                    {
                        "start": 0.0,
                        "end": 1.0,
                        "text": "test",
                    }
                ],
            }

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(
            self,
            exc_type,
            exc,
            traceback,
        ):
            return False

        def post(
            self,
            url,
            *,
            headers,
            data,
            files,
        ):
            captured["file_payload"] = files["file"][1].read()
            captured["data"] = data
            return FakeResponse()

    monkeypatch.setattr(
        "app.services.research_media.httpx.Client",
        FakeClient,
    )

    result = asyncio.run(
        _transcribe_chunk(
            chunk=AudioChunk(
                index=0,
                path=audio_path,
                start_seconds=0.0,
                duration_seconds=1.0,
            ),
            api_key="test-key",
            model="whisper-1",
            timeout_seconds=60,
        )
    )

    assert captured["file_payload"] == b"fake-audio"
    assert captured["data"]["timestamp_granularities[]"] == "segment"
    assert result["segments"][0]["text"] == "test"


def test_vision_selection_prioritizes_and_deduplicates(
    tmp_path: Path,
) -> None:
    data_dir = str(tmp_path)
    frame_dir = tmp_path / "frames" / "source"
    frame_dir.mkdir(parents=True)
    payloads = {
        "trigger.jpg": b"same-image",
        "scene.jpg": b"scene-image",
        "periodic-duplicate.jpg": b"same-image",
        "periodic.jpg": b"periodic-image",
    }
    for name, payload in payloads.items():
        (frame_dir / name).write_bytes(payload)

    frames = [
        {
            "id": 1,
            "frame_kind": "transcript_trigger",
            "timestamp_seconds": 10,
            "storage_key": "frames/source/trigger.jpg",
        },
        {
            "id": 2,
            "frame_kind": "scene",
            "timestamp_seconds": 10.5,
            "storage_key": "frames/source/scene.jpg",
        },
        {
            "id": 3,
            "frame_kind": "periodic",
            "timestamp_seconds": 20,
            "storage_key": (
                "frames/source/periodic-duplicate.jpg"
            ),
        },
        {
            "id": 4,
            "frame_kind": "periodic",
            "timestamp_seconds": 30,
            "storage_key": "frames/source/periodic.jpg",
        },
    ]

    selection = select_vision_frames(
        frames,
        data_dir=data_dir,
        max_frames=3,
        max_trigger_frames=1,
        max_scene_frames=1,
        minimum_spacing_seconds=2,
    )

    assert [
        row["id"]
        for row in selection.selected
    ] == [1, 4]
    decisions = {
        row["frame_id"]: row
        for row in selection.decisions
    }
    assert decisions[2]["reason"] == (
        "nearby_higher_priority_frame"
    )
    assert decisions[3]["reason"] == "exact_duplicate"


def test_vision_response_requires_every_frame() -> None:
    payload = {
        "frames": [
            {
                "frame_id": 10,
                "relevant": True,
                "chart_visible": True,
                "confidence": 0.8,
                "summary": "Chart with a marked support area.",
                "timeframe_text": "15m",
                "symbol_text": "BTCUSD",
                "market_state": "range",
                "visible_concepts": ["support"],
                "indicators": [],
                "annotations": [],
                "visible_text": [],
                "cautions": [],
            }
        ]
    }

    parsed = parse_vision_response(
        __import__("json").dumps(payload),
        expected_frame_ids={10},
    )

    assert parsed[0]["frame_id"] == 10
    assert parsed[0]["market_state"] == "range"

    with pytest.raises(
        Exception,
        match="missing frame ids",
    ):
        parse_vision_response(
            __import__("json").dumps(payload),
            expected_frame_ids={10, 11},
        )


def test_segment_visual_summary_uses_nearby_frame() -> None:
    summaries = build_segment_visual_summaries(
        [
            {
                "segment_index": 0,
                "start_seconds": 10,
                "end_seconds": 15,
            }
        ],
        [
            {
                "id": 99,
                "timestamp_seconds": 12,
                "metadata": {
                    "vision": {
                        "relevant": True,
                        "chart_visible": True,
                        "summary": "Resistance is drawn above price.",
                    }
                },
            }
        ],
    )

    assert summaries[0]["vision_frame_ids"] == [99]
    assert "Resistance" in summaries[0]["visual_summary"]


def test_gemini_vision_payload_has_images_and_no_search(
    monkeypatch,
) -> None:
    captured = {}

    async def fake_post_json(
        *,
        url,
        headers,
        json_body,
        timeout_seconds=90.0,
    ):
        captured["body"] = json_body
        return {
            "steps": [
                {
                    "type": "model_output",
                    "content": [
                        {
                            "type": "text",
                            "text": '{"frames":[]}',
                        }
                    ],
                }
            ],
            "usage": {
                "total_input_tokens": 100,
                "total_output_tokens": 20,
                "total_cached_tokens": 0,
            },
            "status": "completed",
        }

    monkeypatch.setattr(
        "app.ai.providers._post_json",
        fake_post_json,
    )
    client = AIProviderClient(
        Settings(
            gemini_api_key="test-key",
            research_vision_provider="gemini",
        )
    )

    result = asyncio.run(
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
            response_schema={
                "type": "object",
                "properties": {},
            },
        )
    )

    body = captured["body"]
    assert "tools" not in body
    assert body["response_format"]["mime_type"] == (
        "application/json"
    )
    image_item = next(
        item
        for item in body["input"]
        if item["type"] == "image"
    )
    assert base64.b64decode(
        image_item["data"]
    ) == b"jpeg-bytes"
    assert result.provider == "gemini"



def test_rule_extraction_keeps_supported_and_missing_features() -> None:
    normalized = normalize_extraction(
        {
            "source_summary": "Liquidity sweep and retest setup.",
            "concepts": [
                {
                    "name": "liquidity sweep",
                    "description": "Sweep below support before reclaim.",
                    "confidence": 0.9,
                    "segment_indexes": [1, 2, 999],
                }
            ],
            "candidates": [
                {
                    "title": "Sweep retest long",
                    "hypothesis": "A sweep and reclaim improves entries.",
                    "direction": "long",
                    "trading_style": "day",
                    "entry_rules": [
                        {
                            "timeframe_minutes": 15,
                            "feature": "macd_histogram",
                            "operator": "gt",
                            "value": 0,
                            "rationale": "Momentum confirmation.",
                        },
                        {
                            "timeframe_minutes": 5,
                            "feature": "liquidity_sweep",
                            "operator": "eq",
                            "value": True,
                            "rationale": "Source setup.",
                        },
                    ],
                    "exit_rules": [],
                    "risk_rules": {
                        "stop_reference": "below sweep low",
                        "target_reference": "nearest resistance",
                    },
                    "required_features": [
                        "retest_confirmation",
                    ],
                    "evidence_segment_indexes": [1, 2],
                    "uncertainties": [],
                }
            ],
        },
        valid_segment_indexes={1, 2, 3},
        max_candidates=6,
    )

    assert normalized["concepts"][0]["name"] == (
        "liquidity_sweep"
    )
    assert normalized["concepts"][0]["segment_indexes"] == [
        1,
        2,
    ]
    candidate = normalized["candidates"][0]
    assert candidate["entry_rules"] == [
        {
            "timeframe_minutes": 15,
            "feature": "macd_histogram",
            "operator": "gt",
            "value": 0,
            "rationale": "Momentum confirmation.",
        }
    ]
    assert candidate["feature_complete"] is False
    assert set(candidate["required_features"]) == {
        "liquidity_sweep",
        "retest_confirmation",
    }
    assert candidate["unresolved_rules"]["entry_rules"] == [
        {
            "timeframe_minutes": 5,
            "feature": "liquidity_sweep",
            "operator": "eq",
            "value": True,
            "rationale": "Source setup.",
        }
    ]
    assert candidate["unresolved_rules"]["exit_rules"] == []


def test_price_action_features_are_supported_by_rule_normalizer() -> None:
    normalized = normalize_extraction(
        {
            "source_summary": "Price action continuation.",
            "concepts": [],
            "candidates": [
                {
                    "title": "HH HL continuation",
                    "hypothesis": "Higher highs and lows continue upward.",
                    "direction": "long",
                    "trading_style": "day",
                    "entry_rules": [
                        {
                            "timeframe_minutes": 15,
                            "feature": "higher_high",
                            "operator": "eq",
                            "value": True,
                        },
                        {
                            "timeframe_minutes": 15,
                            "feature": "higher_low",
                            "operator": "eq",
                            "value": True,
                        },
                        {
                            "timeframe_minutes": 15,
                            "feature": "trend_direction",
                            "operator": "eq",
                            "value": "uptrend",
                        },
                    ],
                    "exit_rules": [],
                    "required_features": [],
                }
            ],
        },
        valid_segment_indexes={0},
        max_candidates=6,
    )

    candidate = normalized["candidates"][0]
    assert candidate["feature_complete"] is True
    assert candidate["required_features"] == []
    assert len(candidate["entry_rules"]) == 3




def test_rule_extraction_preserves_feature_spec_for_builder() -> None:
    normalized = normalize_extraction(
        {
            "source_summary": "Close above a previous swing high.",
            "concepts": [],
            "candidates": [
                {
                    "title": "Swing high breakout",
                    "hypothesis": (
                        "A close above the previous swing high "
                        "confirms the entry."
                    ),
                    "direction": "long",
                    "trading_style": "day",
                    "entry_rules": [
                        {
                            "timeframe_minutes": 15,
                            "feature": (
                                "close_above_previous_swing_high"
                            ),
                            "operator": "eq",
                            "value": True,
                            "rationale": "Source rule.",
                        }
                    ],
                    "exit_rules": [],
                    "required_features": [
                        "close_above_previous_swing_high"
                    ],
                    "feature_specs": [
                        {
                            "feature_key": (
                                "close_above_previous_swing_high"
                            ),
                            "mode": "derived_expression",
                            "value_type": "boolean",
                            "primitive_features": [
                                "candle_close",
                                "previous_swing_high",
                            ],
                            "expression": {
                                "op": "gt",
                                "args": [
                                    {"field": "candle_close"},
                                    {
                                        "field": (
                                            "previous_swing_high"
                                        )
                                    },
                                ],
                            },
                            "rationale": "Direct source semantics.",
                        }
                    ],
                }
            ],
        },
        valid_segment_indexes={0},
        max_candidates=6,
    )

    candidate = normalized["candidates"][0]
    assert candidate["feature_specs"] == [
        {
            "feature_key": (
                "close_above_previous_swing_high"
            ),
            "mode": "derived_expression",
            "value_type": "boolean",
            "primitive_features": [
                "candle_close",
                "previous_swing_high",
            ],
            "expression": {
                "op": "gt",
                "args": [
                    {"field": "candle_close"},
                    {
                        "field": "previous_swing_high"
                    },
                ],
            },
            "required_context": [],
            "rationale": "Direct source semantics.",
            "limitations": [],
        }
    ]


def test_critic_review_is_advisory_for_adapter_eligibility() -> None:
    extracted = {
        "source_summary": "Test",
        "concepts": [],
        "candidates": [
            {
                "title": "A",
                "hypothesis": "A",
                "feature_complete": True,
                "direction": "long",
            },
            {
                "title": "B",
                "hypothesis": "B",
                "feature_complete": True,
                "direction": "long",
            },
        ],
    }
    review = normalize_review(
        {
            "reviews": [
                {
                    "candidate_index": 0,
                    "verdict": "supported",
                    "confidence": 0.8,
                    "notes": ["Supported."],
                },
                {
                    "candidate_index": 1,
                    "verdict": "contradictory",
                    "confidence": 0.9,
                },
            ]
        },
        candidate_count=2,
    )

    final = attach_reviews(
        extracted,
        review,
    )

    assert final["candidates"][0][
        "eligible_for_rule_adapter"
    ] is True
    assert final["candidates"][1][
        "eligible_for_rule_adapter"
    ] is True
    assert final["candidates"][1]["review"][
        "verdict"
    ] == "contradictory"


def test_missing_critic_review_stays_pending_without_blocking() -> None:
    extracted = {
        "source_summary": "Test",
        "concepts": [],
        "candidates": [
            {
                "title": "A",
                "hypothesis": "A",
                "feature_complete": True,
                "direction": "long",
            }
        ],
    }

    final = attach_reviews(
        extracted,
        {"reviews": {}, "source_notes": []},
    )

    candidate = final["candidates"][0]
    assert candidate["review"]["status"] == "pending"
    assert candidate["review"]["verdict"] is None
    assert candidate[
        "eligible_for_rule_adapter"
    ] is True


def test_candidate_id_is_deterministic() -> None:
    from uuid import uuid4

    source_id = uuid4()
    candidate = {
        "title": "MACD support entry",
        "hypothesis": "Positive MACD near support.",
        "direction": "long",
        "trading_style": "day",
        "entry_rules": [],
        "exit_rules": [],
        "risk_rules": {},
        "required_features": [],
        "evidence_segment_indexes": [1],
        "uncertainties": [],
        "deterministic_rule_count": 1,
        "feature_complete": True,
        "eligible_for_rule_adapter": True,
        "review": {
            "verdict": "supported",
        },
    }

    first = candidate_record(
        source_id=source_id,
        candidate_index=0,
        candidate=candidate,
        concepts=[],
        source_summary="Summary",
    )
    second = candidate_record(
        source_id=source_id,
        candidate_index=0,
        candidate=candidate,
        concepts=[],
        source_summary="Summary",
    )

    assert first["id"] == second["id"]
    assert first["status"] == "draft"
    assert first["genome"]["research_only"] is True
    assert first["evidence"][
        "deterministic_testability"
    ]["compiler_state"] == "ready_for_rule_adapter"
    assert first["evidence"][
        "deterministic_testability"
    ]["critic_review_policy"] == "advisory_only"


def test_evidence_bundle_preserves_visual_context() -> None:
    bundle = build_evidence_bundle(
        [
            {
                "segment_index": 7,
                "start_seconds": 10,
                "end_seconds": 15,
                "transcript": "Wait for the retest.",
                "visual_summary": "Support line is visible.",
            }
        ],
        max_chars=5000,
    )

    assert "SEGMENT 7" in bundle
    assert "Wait for the retest." in bundle
    assert "Support line is visible." in bundle


def test_rule_catalog_roles_exist() -> None:
    from app.ai.catalog import get_model_spec

    assert get_model_spec(
        "research_rules"
    ).provider == "deepseek"
    assert get_model_spec(
        "research_rules_critic"
    ).provider == "openai"



def test_rule_json_parser_accepts_wrapped_object() -> None:
    payload = parse_json_payload(
        "Model note before JSON.\n"
        '{"source_summary":"ok","concepts":[],"candidates":[]}'
        "\nTrailing note."
    )

    assert payload["source_summary"] == "ok"


def test_rule_json_parser_rejects_truncated_object() -> None:
    with pytest.raises(
        Exception,
        match="invalid or truncated JSON",
    ):
        parse_json_payload(
            '{"source_summary":"cut off","concepts":['
        )



def test_critic_review_must_cover_every_candidate() -> None:
    incomplete = normalize_review(
        {
            "reviews": [
                {
                    "candidate_index": 0,
                    "verdict": "supported",
                    "confidence": 0.9,
                }
            ]
        },
        candidate_count=2,
    )

    assert review_is_complete(
        incomplete,
        candidate_count=2,
    ) is False

    complete = normalize_review(
        {
            "reviews": [
                {
                    "candidate_index": 0,
                    "verdict": "supported",
                    "confidence": 0.9,
                },
                {
                    "candidate_index": 1,
                    "verdict": "weak",
                    "confidence": 0.6,
                },
            ]
        },
        candidate_count=2,
    )

    assert review_is_complete(
        complete,
        candidate_count=2,
    ) is True



def test_extraction_prompt_renders_history_spec_without_runtime_placeholders() -> None:
    prompt = extraction_prompt(
        evidence_bundle=(
            "SEGMENT 0 [0.0-1.0s]\n"
            "TRANSCRIPT_OR_NOTES: sweep then reclaim\n"
            "VISUAL_EVIDENCE: (none)\n"
        ),
        max_candidates=1,
    )

    assert "history_spec" in prompt
    assert "parameter_provenance" in prompt
    assert "source_evidence" in prompt
    assert "MUST be a JSON object AST node" in prompt
    assert '"rolling": {' in prompt
    assert '"capture": "boundary"' in prompt
    assert "internal history helpers" in prompt
    assert "never a string" in prompt
    assert "Bear/bull trap rules are stateful" in prompt
    assert "bear_trap_reversal" in prompt
    assert "bull_trap_reversal" in prompt
    assert "Do not translate" in prompt
    assert "previous swing low/high" in prompt


def test_reextraction_focus_preserves_blocking_feature_and_rule_context() -> None:
    focus = build_reextraction_focus(
        {
            "id": "candidate-1",
            "title": "Triangle continuation",
            "hypothesis": "A narrowing triangle may break upward.",
            "genome": {
                "trading_style": "swing",
                "rule_spec": {
                    "direction": "long",
                    "required_features": [
                        "symmetrical_triangle_midline",
                    ],
                    "unresolved_rules": {
                        "entry_rules": [
                            {
                                "timeframe_minutes": 60,
                                "feature": "symmetrical_triangle_midline",
                                "operator": "gt",
                                "value": 0,
                                "rationale": "Source-defined triangle rule.",
                            }
                        ],
                        "exit_rules": [],
                    },
                },
            },
            "evidence": {
                "feature_builder": {
                    "resolutions": [
                        {
                            "feature_key": "symmetrical_triangle_midline",
                            "canonical_feature": (
                                "symmetrical_triangle_midline"
                            ),
                            "status": "reextract_required",
                            "reason": (
                                "feature_engine_v2_requires_"
                                "source_grounded_history_spec"
                            ),
                            "source_evidence": [
                                {"segment_indexes": [3, 5]}
                            ],
                            "spec": {
                                "mode": "pattern_geometry",
                                "required_context": [
                                    "symmetrical_triangle_upper_boundary",
                                    "symmetrical_triangle_lower_boundary",
                                ],
                            },
                        }
                    ]
                }
            },
        }
    )

    assert focus["candidate_id"] == "candidate-1"
    assert len(focus["features"]) == 1
    feature = focus["features"][0]
    assert feature["feature_key"] == "symmetrical_triangle_midline"
    assert feature["prior_mode"] == "pattern_geometry"
    assert feature["source_evidence_segment_indexes"] == [3, 5]
    assert feature["unresolved_rules"][0]["side"] == "entry_rules"
    assert feature["unresolved_rules"][0]["timeframe_minutes"] == 60


def test_reextraction_prompt_targets_triangle_without_inventing_geometry() -> None:
    prompt = extraction_prompt(
        evidence_bundle=(
            "SEGMENT 3 [20.0-30.0s]\n"
            "TRANSCRIPT_OR_NOTES: triangle narrows\n"
            "VISUAL_EVIDENCE: converging lines\n"
        ),
        max_candidates=1,
        reextraction_focus={
            "candidate_id": "candidate-1",
            "features": [
                {
                    "feature_key": "symmetrical_triangle_midline",
                    "prior_status": "reextract_required",
                    "unresolved_rules": [],
                }
            ],
        },
    )

    assert "BOUNDED FEATURE-SPEC RE-EXTRACTION" in prompt
    assert "symmetrical_triangle_midline" in prompt
    assert "Preserve the same feature_key" in prompt
    assert "MUST NOT invent a pivot span" in prompt
    assert "source-grounded boundary expressions" in prompt
