from pathlib import Path

from app.services.research_schema_reextraction import (
    REEXTRACTION_REASON_FEATURE_SPEC,
    has_legacy_extraction_schema,
    has_terminal_insufficient_source_evidence,
)


CURRENT_SCHEMA = "price-action-v2"


def test_schema_reextraction_migration_tracks_candidate_version_and_provenance() -> None:
    migration = Path(
        "postgres/migrations/042_research_schema_reextraction.sql"
    ).read_text(encoding="utf-8").lower()

    assert "extraction_schema_version" in migration
    assert "create table if not exists public.research_source_reextractions" in migration
    assert "original_extraction_schema_version" in migration
    assert "target_extraction_schema_version" in migration
    assert "attempt_number" in migration
    assert "legacy_schema_detected" in migration


def test_legacy_schema_detection_is_exact_not_lexical() -> None:
    assert has_legacy_extraction_schema(
        {
            "status": "needs_feature",
            "extraction_schema_version": "price-action-v1",
        },
        current_schema_version=CURRENT_SCHEMA,
    )
    assert not has_legacy_extraction_schema(
        {
            "status": "needs_feature",
            "extraction_schema_version": CURRENT_SCHEMA,
        },
        current_schema_version=CURRENT_SCHEMA,
    )
    assert not has_legacy_extraction_schema(
        {
            "status": "rejected",
            "extraction_schema_version": "price-action-v1",
        },
        current_schema_version=CURRENT_SCHEMA,
    )


def test_current_unimplemented_concept_is_terminal_source_evidence_gap() -> None:
    assert has_terminal_insufficient_source_evidence(
        extraction_schema_version=CURRENT_SCHEMA,
        current_schema_version=CURRENT_SCHEMA,
        resolutions=[
            {
                "status": "spec_ready",
                "reason": "deterministic_semantics_not_yet_verified",
                "spec": {"mode": "unimplemented_concept"},
            }
        ],
    )


def test_legacy_or_engine_support_gap_is_not_terminal_source_evidence() -> None:
    resolution = [
        {
            "status": "spec_ready",
            "reason": "deterministic_semantics_not_yet_verified",
            "spec": {"mode": "unimplemented_concept"},
        }
    ]
    assert not has_terminal_insufficient_source_evidence(
        extraction_schema_version="price-action-v1",
        current_schema_version=CURRENT_SCHEMA,
        resolutions=resolution,
    )
    assert not has_terminal_insufficient_source_evidence(
        extraction_schema_version=CURRENT_SCHEMA,
        current_schema_version=CURRENT_SCHEMA,
        resolutions=[
            {
                "status": "spec_ready",
                "reason": "generated_spec_requires_engine_support",
                "spec": {"mode": "pattern_geometry"},
            }
        ],
    )



def test_feature_spec_reextraction_reason_is_migrated_and_explicit() -> None:
    migration = Path(
        "postgres/migrations/043_bounded_feature_reextraction.sql"
    ).read_text(encoding="utf-8").lower()

    assert REEXTRACTION_REASON_FEATURE_SPEC == "feature_spec_reextract"
    assert "feature_spec_reextract" in migration
    assert "research_source_reextractions_reason_check" in migration
