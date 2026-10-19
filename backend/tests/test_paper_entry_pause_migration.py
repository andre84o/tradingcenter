"""Static safety regression for the DB-enforced PAPER entry barrier.

A concurrency test against a disposable PostgreSQL instance is required before
production activation; source inspection alone cannot prove lock behavior.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "postgres/migrations/087_paper_entry_pause.sql"


def test_paper_entry_migration_is_registered():
    manifest = (ROOT / "postgres/migrations/manifest.txt").read_text()
    assert manifest.splitlines()[-1] == "087_paper_entry_pause.sql"


def test_entry_guard_targets_position_increases_only():
    sql = MIGRATION.read_text().lower()
    assert "before insert or update of quantity on public.paper_positions" in sql
    assert "new.quantity <= old.quantity" in sql
    assert "if new.quantity <= 0" in sql
    assert "for share" in sql
    assert "if not found or paused is distinct from false" in sql
    assert "raise exception 'paper_entry_paused'" in sql
    assert "entries_paused boolean not null default false" in sql
    assert "begin;" in sql and "commit;" in sql


def test_no_changes_to_live_or_paper_trade_ledgers():
    sql = MIGRATION.read_text().lower()
    assert "update public.paper_accounts" not in sql
    assert "update public.trades" not in sql
    assert "live_trading_enabled" not in sql
