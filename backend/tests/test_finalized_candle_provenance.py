from pathlib import Path


MIGRATION = Path(
    "postgres/migrations/045_finalized_candle_provenance.sql"
)


def _migration() -> str:
    return MIGRATION.read_text(encoding="utf-8").lower()


def test_finalized_candle_versions_are_content_addressed_and_append_only() -> None:
    migration = _migration()

    assert "create table public.finalized_candle_versions" in migration
    assert "content_fingerprint text not null" in migration
    assert "check (length(content_fingerprint) = 64)" in migration
    assert "finalized_candle_versions_append_only" in migration
    assert "before update or delete on public.finalized_candle_versions" in migration
    assert "reject_strategy_history_mutation()" in migration


def test_market_candle_provenance_only_captures_closed_candles() -> None:
    migration = _migration()

    assert "after insert or update on public.market_candles" in migration
    assert "capture_market_candle_provenance()" in migration
    assert "make_interval(mins => new.interval_minutes)" in migration
    assert "<= observed_at" in migration
    assert (
        "market candle is not closed at provenance observation time"
        in migration
    )


def test_existing_market_candles_get_bounded_baseline_without_historical_bulk_copy() -> None:
    migration = _migration()

    assert "from public.market_candles candle" in migration
    assert "baseline_observed_at" in migration
    assert "from public.historical_candles" not in migration


def test_historical_source_is_supported_without_automatic_mass_trigger() -> None:
    migration = _migration()

    assert "'historical_candles'" in migration
    assert "record_finalized_candle_version" in migration
    assert "after insert or update on public.historical_candles" not in migration


def test_fingerprint_covers_identity_and_candle_content() -> None:
    migration = _migration()

    for field in (
        "source_table",
        "source_label",
        "exchange",
        "symbol",
        "interval_minutes",
        "open_time",
        "open",
        "high",
        "low",
        "close",
        "vwap",
        "volume_base",
        "trade_count",
    ):
        assert f"'{field}'" in migration

    assert "'sha256'" in migration
    assert "'finalized-candle-provenance-v1'" in migration


def test_consecutive_duplicate_content_is_deduped_but_reversions_are_preserved() -> None:
    migration = _migration()

    assert "pg_advisory_xact_lock" in migration
    assert "latest_fingerprint" in migration
    assert "if latest_fingerprint = fingerprint then" in migration
    assert "order by source_observed_at desc, id desc" in migration
    assert "unique (content_fingerprint)" not in migration


def test_nullable_historical_vwap_does_not_null_the_fingerprint_function() -> None:
    migration = _migration()
    function_start = migration.index(
        "create or replace function public.finalized_candle_content_fingerprint"
    )
    function_end = migration.index(
        "create or replace function public.record_finalized_candle_version"
    )
    fingerprint_function = migration[function_start:function_end]

    assert "\nstrict\n" not in fingerprint_function
    assert "when p_vwap is null then null" in fingerprint_function
