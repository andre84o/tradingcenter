from pathlib import Path

import pytest

from app.config import Settings
from app.services.research_ingestion import (
    ResearchIngestionError,
    classify_upload,
    validate_source_notes,
)
from app.services.research_rules import build_evidence_bundle
from app.services.research_vision import (
    build_segment_visual_summaries,
    select_vision_frames,
)


def test_multimodal_upload_classification() -> None:
    assert classify_upload("strategy.png", "image/png") == "image"
    assert classify_upload("lesson.mp4", "video/mp4") == "video"
    assert classify_upload("notes.pdf", "application/pdf") == "pdf"
    assert classify_upload("NOTES.PDF", "application/octet-stream") == "pdf"
    assert classify_upload("book.epub", "application/epub+zip") == "epub"
    assert classify_upload("book.epub", "application/octet-stream") == "epub"

    with pytest.raises(
        ResearchIngestionError,
        match="Unsupported research upload format",
    ):
        classify_upload("notes.docx", "application/msword")


def test_source_notes_are_trimmed_and_bounded() -> None:
    assert validate_source_notes(
        "  Enter after reclaim.  ",
        max_chars=100,
    ) == "Enter after reclaim."

    with pytest.raises(
        ResearchIngestionError,
        match="Strategy notes exceed",
    ):
        validate_source_notes("x" * 101, max_chars=100)


def test_source_image_is_selected_for_single_vision_pass(
    tmp_path: Path,
) -> None:
    image_dir = tmp_path / "uploads" / "source"
    image_dir.mkdir(parents=True)
    (image_dir / "source.png").write_bytes(b"image-payload")

    selection = select_vision_frames(
        [
            {
                "id": 7,
                "frame_kind": "source_image",
                "timestamp_seconds": 0,
                "storage_key": "uploads/source/source.png",
            }
        ],
        data_dir=str(tmp_path),
        max_frames=1,
        max_trigger_frames=0,
        max_scene_frames=0,
        minimum_spacing_seconds=2,
    )

    assert [row["id"] for row in selection.selected] == [7]
    assert selection.decisions[0]["reason"] == "selected"


def test_visible_text_from_image_survives_as_visual_evidence() -> None:
    summaries = build_segment_visual_summaries(
        [
            {
                "segment_index": 0,
                "start_seconds": 0,
                "end_seconds": 0,
                "metadata": {
                    "source_kind": "image",
                    "manual_text": True,
                },
            }
        ],
        [
            {
                "id": 101,
                "timestamp_seconds": 0,
                "metadata": {
                    "vision": {
                        "relevant": False,
                        "chart_visible": False,
                        "summary": "",
                        "visible_text": [
                            "Entry after liquidity sweep",
                            "Stop below previous low",
                        ],
                    }
                },
            }
        ],
    )

    assert summaries[0]["vision_frame_ids"] == [101]
    assert "Entry after liquidity sweep" in summaries[0]["visual_summary"]
    assert "Stop below previous low" in summaries[0]["visual_summary"]


def test_manual_notes_and_visual_evidence_reach_rule_extraction() -> None:
    bundle = build_evidence_bundle(
        [
            {
                "segment_index": 0,
                "start_seconds": 0,
                "end_seconds": 0,
                "transcript": "",
                "visual_summary": "Chart confirms a reclaim.",
            }
        ],
        max_chars=5000,
        source_notes="Enter only after the reclaim closes above support.",
    )

    assert "SOURCE NOTES" in bundle
    assert "Enter only after the reclaim" in bundle
    assert "Chart confirms a reclaim." in bundle


def test_advisory_critic_review_is_enabled_by_default() -> None:
    assert Settings().research_rule_review_enabled is True
