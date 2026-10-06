from pathlib import Path

from app.services.research_schema_reextraction import (
    REEXTRACTION_REASON_FEATURE_SPEC,
    has_legacy_extraction_schema,
    has_terminal_insufficient_source_evidence,
    has_terminal_post_reextract_source_evidence_gap,
    should_force_provider_reextraction,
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



def test_feature_reextraction_attempts_are_reason_scoped() -> None:
    migration = Path(
        "postgres/migrations/044_feature_reextract_reason_scope.sql"
    ).read_text(encoding="utf-8").lower()

    assert "reason," in migration
    assert (
        "research_reextract_source_target_reason_attempt_uniq"
        in migration
    )


def test_only_feature_spec_retry_forces_provider_reextraction() -> None:
    assert should_force_provider_reextraction(
        {"reason": REEXTRACTION_REASON_FEATURE_SPEC}
    )
    assert not should_force_provider_reextraction(
        {"reason": "legacy_schema_detected"}
    )
    assert not should_force_provider_reextraction(None)



def test_post_reextract_groundless_history_gap_is_terminal() -> None:
    assert has_terminal_post_reextract_source_evidence_gap(
        extraction_schema_version=CURRENT_SCHEMA,
        current_schema_version=CURRENT_SCHEMA,
        completed_feature_reextract_attempts=1,
        resolutions=[
            {
                "status": "reextract_required",
                "reason": (
                    "feature_engine_v2_requires_"
                    "source_grounded_history_spec"
                ),
                "spec": {
                    "mode": "pattern_geometry",
                    "history_spec": None,
                },
                "source_evidence": [],
            },
            {
                "status": "spec_ready",
                "reason": "deterministic_semantics_not_yet_verified",
                "spec": {"mode": "unimplemented_concept"},
                "source_evidence": [],
            },
        ],
    )


def test_post_reextract_b7_spec_ready_gap_is_terminal_only_after_retry() -> None:
    resolutions = [
        {
            "status": "spec_ready",
            "reason": "deterministic_semantics_not_yet_verified",
            "spec": {
                "mode": "unimplemented_concept",
                "history_spec": None,
                "verification": {
                    "auto_implementable": False,
                },
            },
            "source_evidence": [{"segment_index": 1}],
        }
    ]

    assert not has_terminal_post_reextract_source_evidence_gap(
        extraction_schema_version=CURRENT_SCHEMA,
        current_schema_version=CURRENT_SCHEMA,
        completed_feature_reextract_attempts=0,
        resolutions=resolutions,
    )
    assert has_terminal_post_reextract_source_evidence_gap(
        extraction_schema_version=CURRENT_SCHEMA,
        current_schema_version=CURRENT_SCHEMA,
        completed_feature_reextract_attempts=1,
        resolutions=resolutions,
    )


def test_post_reextract_policy_requires_completed_retry() -> None:
    assert not has_terminal_post_reextract_source_evidence_gap(
        extraction_schema_version=CURRENT_SCHEMA,
        current_schema_version=CURRENT_SCHEMA,
        completed_feature_reextract_attempts=0,
        resolutions=[
            {
                "status": "reextract_required",
                "reason": (
                    "feature_engine_v2_requires_"
                    "source_grounded_history_spec"
                ),
                "spec": {
                    "mode": "stateful_sequence",
                    "history_spec": None,
                },
                "source_evidence": [],
            }
        ],
    )


def test_post_reextract_concept_evidence_does_not_buy_another_retry() -> None:
    resolution = {
        "status": "reextract_required",
        "reason": (
            "feature_engine_v2_requires_"
            "source_grounded_history_spec"
        ),
        "spec": {
            "mode": "contextual_boundary",
            "history_spec": None,
        },
        "source_evidence": [{"segment_index": 2}],
    }
    assert has_terminal_post_reextract_source_evidence_gap(
        extraction_schema_version=CURRENT_SCHEMA,
        current_schema_version=CURRENT_SCHEMA,
        completed_feature_reextract_attempts=1,
        resolutions=[resolution],
    )


def test_post_reextract_policy_preserves_concrete_history_spec() -> None:
    resolution = {
        "status": "reextract_required",
        "reason": (
            "feature_engine_v2_requires_"
            "source_grounded_history_spec"
        ),
        "spec": {
            "mode": "contextual_boundary",
            "history_spec": {
                "lookback_bars": 20,
                "parameter_provenance": {
                    "source": "source_evidence",
                    "segment_indexes": [2],
                },
            },
        },
        "source_evidence": [{"segment_index": 2}],
    }
    assert not has_terminal_post_reextract_source_evidence_gap(
        extraction_schema_version=CURRENT_SCHEMA,
        current_schema_version=CURRENT_SCHEMA,
        completed_feature_reextract_attempts=1,
        resolutions=[resolution],
    )
