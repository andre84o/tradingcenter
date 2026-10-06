from pathlib import Path


def test_capability_remediation_migration_extends_b2_event_audit() -> None:
    migration = Path(
        "postgres/migrations/061_capability_remediation_events.sql"
    ).read_text(encoding="utf-8").lower()

    assert "research_capability_approval_events_event_type_check" in migration
    assert "'remediation_queued'" in migration
    assert "'remediation_blocked'" in migration
    assert "'remediation_noop'" in migration
