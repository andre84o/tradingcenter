from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_confidence_calibration_migration_contract() -> None:
    sql = (
        ROOT
        / "postgres"
        / "migrations"
        / "070_confidence_calibration.sql"
    ).read_text()

    assert "confidence_calibration_observations" in sql
    assert "confidence_calibration_runs" in sql
    assert "brier_component" in sql
    assert "execution_authority = false" in sql
    assert "trade_learning_outcome_id" in sql
    assert "strategy_version_id" in sql
    assert "primary_regime" in sql


def test_execution_order_fill_identity_migration_contract() -> None:
    sql = (
        ROOT
        / "postgres"
        / "migrations"
        / "071_execution_order_fill_identity.sql"
    ).read_text()

    assert "create table public.execution_orders" in sql
    assert "create table public.execution_fills" in sql
    assert "execution_orders_exchange_order_unique" in sql
    assert "execution_fills_exchange_trade_unique" in sql
    assert "drop index if exists public.trades_decision_unique" in sql
    assert "create index if not exists trades_decision_idx" in sql
    assert "execution_order_id" in sql
    assert "execution_fill_id" in sql
    assert "position_episode_id" in sql


def test_execution_order_lifecycle_migration_contract() -> None:
    sql = (
        ROOT
        / "postgres"
        / "migrations"
        / "072_execution_order_lifecycle.sql"
    ).read_text()

    assert "create table public.execution_order_events" in sql
    assert "event_sequence bigint generated always as identity" in sql
    assert "execution_order_events_source_event_unique" in sql
    assert "execution_order_events_append_only" in sql
    assert "migration_072_backfill" in sql
    assert "create or replace view public.execution_order_aggregates" in sql
    assert "filled_quantity" in sql
    assert "remaining_quantity" in sql
    assert "average_fill_price_usd" in sql
    assert "fill_count" in sql
