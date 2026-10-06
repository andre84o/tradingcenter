from pathlib import Path


MIGRATION = Path(
    "postgres/migrations/046_provenance_canonicalization.sql"
)


def _migration() -> str:
    return MIGRATION.read_text(encoding="utf-8").lower()


def test_canonicalization_is_non_destructive() -> None:
    migration = _migration()

    assert "drop table" not in migration
    assert "truncate " not in migration
    assert "delete from public.finalized_feature_history_candles" not in migration
    assert "update public.finalized_feature_history_candles" not in migration
    assert "delete from public.paper_feature_history_audits" not in migration
    assert "update public.paper_feature_history_audits" not in migration


def test_legacy_fingerprints_map_to_canonical_versions() -> None:
    migration = _migration()

    assert (
        "create table public.legacy_feature_history_candle_mappings"
        in migration
    )
    assert "references public.finalized_candle_versions(id)" in migration
    assert "public.record_finalized_candle_version(" in migration
    assert "public.finalized_candle_content_fingerprint(" in migration
    assert "legacy-feature-history:" in migration
    assert "canonical_content_fingerprint" in migration
    assert "legacy_feature_history_candle_mappings_append_only" in migration
    assert "reject_strategy_history_mutation()" in migration


def test_legacy_backfill_does_not_invent_vwap() -> None:
    migration = _migration()

    assert (
        "legacy feature-history candles did not persist vwap"
        in migration
    )
    assert "legacy_row.close,\n        null," in migration
    assert "legacy_row.close,\n          null," in migration


def test_migration_fails_closed_when_legacy_audit_cannot_be_mapped() -> None:
    migration = _migration()

    assert (
        "audit.feature_history_source =\n"
        "       'public.finalized_feature_history_candles'"
        in migration
    )
    assert "unmapped legacy audit fingerprint" in migration
    assert "legacy audit(s) without candle fingerprints" in migration
    assert "legacy audit timeframe(s) without fingerprint arrays" in migration


def test_paper_shadow_setup_uses_runtime_and_canonical_guards() -> None:
    setup = Path("../deploy/setup-paper-shadow.sh").read_text(
        encoding="utf-8"
    ).lower()

    assert (
        "to_regclass('public.paper_feature_history_audits') "
        "is not null"
    ) in setup
    assert (
        "to_regclass('public.finalized_candle_versions') "
        "is not null"
    ) in setup
    assert (
        "to_regclass("
        "'public.legacy_feature_history_candle_mappings'"
        ") is not null"
    ) in setup
    assert "046_provenance_canonicalization.sql" in setup

    runtime_guard = setup.index(
        "to_regclass('public.paper_feature_history_audits') "
        "is not null"
    )
    runtime_migration = setup.index(
        "045_paper_feature_history_runtime.sql"
    )
    canonical_guard = setup.index(
        "to_regclass('public.finalized_candle_versions') "
        "is not null"
    )
    canonical_migration = setup.index(
        "045_finalized_candle_provenance.sql"
    )
    bridge_guard = setup.index(
        "to_regclass("
        "'public.legacy_feature_history_candle_mappings'"
        ") is not null"
    )
    bridge_migration = setup.index(
        "046_provenance_canonicalization.sql"
    )

    assert runtime_guard < runtime_migration
    assert canonical_guard < canonical_migration
    assert bridge_guard < bridge_migration
    assert canonical_migration < bridge_migration


def test_plpgsql_record_name_does_not_collide_with_sql_alias() -> None:
    migration = _migration()

    assert "legacy record;" not in migration
    assert "legacy_row record;" in migration
    assert "for legacy_row in" in migration
    assert "from public.finalized_feature_history_candles legacy_candle" in migration
    assert "legacy_candle.candle_fingerprint" in migration
    assert "source_label text;" not in migration
    assert "legacy_source_label_value text;" in migration
