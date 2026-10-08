#!/usr/bin/env python3
"""Exercise migration 076 transactionally on isolated schema-only test DB.

Never run against tradingcenter or any database other than the explicitly
named schema-only database. Every operation is rolled back, including DDL.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

from psycopg import connect

MIGRATION = Path(__file__).resolve().parents[1] / "backend/postgres/migrations/076_autonomous_strategy_evolution.sql"
SAFE_DATABASE = "tradingcenter_release_test"


def migration_body(source: str) -> str:
    # Strip transaction controls; the harness owns commit/rollback.
    lines = source.strip().splitlines()
    if lines[0].strip().lower() != "begin;" or lines[-1].strip().lower() != "commit;":
        raise ValueError("Migration must be wrapped in begin/commit")
    body = "\n".join(lines[1:-1])
    if re.search(r"(?im)^\s*(?:commit|rollback|begin)\s*;", body):
        raise ValueError("Nested transaction control is forbidden")
    return body


def check_target(database_name: str) -> None:
    if database_name != SAFE_DATABASE:
        raise ValueError(f"Refusing migration check on {database_name!r}")


def check_migration(dsn: str) -> None:
    # Never trust the DSN alone; check current_database() on the connection.
    with connect(dsn, autocommit=False) as conn:
        try:
            with conn.cursor() as cur:
                cur.execute("select current_database()")
                check_target(cur.fetchone()[0])
                cur.execute(migration_body(MIGRATION.read_text()))
                cur.execute("""
                    select evolution_track, count(*)
                      from public.closed_learning_evolution_runs
                     group by evolution_track
                """)
                cur.fetchall()
                cur.execute("""
                    select attname
                      from pg_attribute
                     where attrelid = 'public.closed_learning_evolution_runs'::regclass
                       and attname in ('evolution_track', 'source_candidate_id')
                       and not attisdropped
                """)
                assert {row[0] for row in cur.fetchall()} == {
                    "evolution_track", "source_candidate_id"
                }
                print("MIGRATION_076_SANDBOX_OK_ROLLING_BACK")
        finally:
            conn.rollback()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--dsn",
        default="dbname=tradingcenter_release_test",
        help="Isolated PostgreSQL DSN, never production",
    )
    args = parser.parse_args()
    check_migration(args.dsn)


if __name__ == "__main__":
    main()
