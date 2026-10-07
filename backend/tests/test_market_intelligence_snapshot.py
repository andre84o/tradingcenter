from datetime import datetime, timezone
from pathlib import Path

from app.services.market_intelligence_snapshot import (
    build_market_intelligence_snapshot,
)


NOW = datetime(2026, 10, 7, 10, 0, tzinfo=timezone.utc)


def test_market_intel_snapshot_freezes_sources_and_authority() -> None:
    snapshot = build_market_intelligence_snapshot(
        symbols=["ETH/USD", "BTC/USD"],
        news_context={
            "events": [
                {
                    "headline": "Policy update",
                    "source": "federal_reserve",
                    "url": "https://example.test/fed",
                    "event_time": "2026-10-07T09:30:00+00:00",
                }
            ]
        },
        macro_context={
            "provider": "fred",
            "series": {
                "DGS10": {
                    "date": "2026-10-06",
                    "value": 4.1,
                    "source_url": "https://fred.test/DGS10",
                }
            },
        },
        observed_at=NOW,
        available_at=NOW,
    )

    assert snapshot["symbols"] == ["BTC/USD", "ETH/USD"]
    assert len(snapshot["source_manifest"]) == 2
    assert len(snapshot["snapshot_fingerprint"]) == 64
    assert not any(snapshot["authority"].values())


def test_market_intel_migration_is_append_only() -> None:
    sql = Path(
        "postgres/migrations/069_market_intelligence_snapshots.sql"
    ).read_text(encoding="utf-8").lower()

    assert (
        "create table public.market_intelligence_snapshots"
        in sql
    )
    assert (
        "create table public.intelligence_market_intelligence_snapshots"
        in sql
    )
    assert "market_intelligence_snapshots_immutable" in sql
    assert "intelligence_market_intel_snapshot_links_immutable" in sql
    assert "check (execution_authority = false)" in sql
    assert "check (paper_mutation_authority = false)" in sql
    assert "check (risk_guard_mutation_authority = false)" in sql
    assert "check (promotion_authority = false)" in sql
    assert "check (live_execution_authority = false)" in sql
