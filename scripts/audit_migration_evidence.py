#!/usr/bin/env python3
"""Conservative, read-only PostgreSQL migration evidence audit.

Reports observable schema objects and ledger entries. Neither an object match nor
an empty warning list establishes that historical data migrations were applied.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "backend/postgres/migrations"
IDENT = r'(?:"[^"]+"|[a-zA-Z_][a-zA-Z_0-9]*)'
QUAL = rf'({IDENT}(?:\.{IDENT})?)'
DDL = re.compile(
    rf'\bcreate\s+(?:unique\s+)?(?:or\s+replace\s+)?'
    rf'(table|index|view|materialized\s+view|function|trigger)\s+'
    rf'(?:if\s+not\s+exists\s+)?{QUAL}',
    re.IGNORECASE,
)
ADD_COLUMN = re.compile(
    rf'\balter\s+table\s+(?:if\s+exists\s+)?{QUAL}\s+'
    rf'add\s+column\s+(?:if\s+not\s+exists\s+)?({IDENT})\b',
    re.IGNORECASE,
)
DATA_DML = re.compile(r'\b(insert\s+into|update\s+|delete\s+from|copy\s+)\b', re.I)
UNSAFE_UNKNOWN = re.compile(r'\b(do\s+\$|alter\s+|drop\s+|grant\s+|revoke\s+|comment\s+on)\b', re.I)


def manifest_entries(directory: Path) -> list[str]:
    manifest = [
        line.strip()
        for line in (directory / "manifest.txt").read_text().splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    actual = sorted(p.name for p in directory.glob("[0-9][0-9][0-9]_*.sql"))
    if manifest != actual or len(manifest) != len(set(manifest)):
        raise ValueError("Manifest does not match migration files exactly")
    return manifest


def unquote(name: str) -> str:
    return name.replace('"', '')


def schema_and_name(name: str) -> tuple[str, str]:
    pieces = unquote(name).split(".")
    return (pieces[0], pieces[1]) if len(pieces) == 2 else ("public", pieces[0])


def extract_evidence(sql: str) -> tuple[list[dict], list[str]]:
    # Conservative: regex extraction is advisory, not a SQL parser.
    # Remove comments and dollar-quoted function bodies before matching DDL.
    cleaned = re.sub(r'--[^\n]*', '', sql)
    cleaned = re.sub(r'\$([a-zA-Z_0-9]*)\$.*?\$\1\$', '', cleaned, flags=re.S)
    objects = []
    for m in DDL.finditer(cleaned):
        kind = m.group(1).lower().replace(" ", "_")
        name = m.group(2)
        if kind == "trigger":
            continue  # requires table-qualified resolution; manual review
        schema, obj = schema_and_name(name)
        objects.append({"kind": kind, "schema": schema, "name": obj})
    for m in ADD_COLUMN.finditer(cleaned):
        schema, table = schema_and_name(m.group(1))
        objects.append({"kind": "column", "schema": schema, "name": table, "column": unquote(m.group(2))})
    flags = []
    if DATA_DML.search(cleaned):
        flags.append("DATA_DML_REQUIRES_MANUAL_REVIEW")
    if UNSAFE_UNKNOWN.search(cleaned) or re.search(r'\bcreate\s+trigger\b', cleaned, re.I):
        flags.append("OTHER_SQL_REQUIRES_MANUAL_REVIEW")
    if not objects:
        flags.append("NO_AUTOMATIC_OBJECT_EVIDENCE")
    return objects, flags


def object_exists(cur, obj: dict) -> bool:
    schema, name, kind = obj["schema"], obj["name"], obj["kind"]
    if kind == "column":
        cur.execute(
            "select exists(select 1 from information_schema.columns where "
            "table_schema=%s and table_name=%s and column_name=%s)",
            (schema, name, obj["column"]),
        )
    elif kind in ("table", "view", "materialized_view", "index"):
        relkind = {"table": ("r", "p"), "view": ("v",), "materialized_view": ("m",), "index": ("i", "I")}[kind]
        cur.execute(
            "select exists(select 1 from pg_class c join pg_namespace n on n.oid=c.relnamespace "
            "where n.nspname=%s and c.relname=%s and c.relkind=any(%s))",
            (schema, name, list(relkind)),
        )
    elif kind == "function":
        cur.execute(
            "select exists(select 1 from pg_proc p join pg_namespace n on n.oid=p.pronamespace "
            "where n.nspname=%s and p.proname=%s)",
            (schema, name),
        )
    else:
        return False
    return bool(cur.fetchone()[0])


def audit(directory: Path, connection) -> dict:
    entries = manifest_entries(directory)
    with connection.cursor() as cur:
        cur.execute("BEGIN TRANSACTION READ ONLY")
        cur.execute("select to_regclass('public.tradingcenter_schema_migrations') is not null")
        ledger_exists = bool(cur.fetchone()[0])
        ledger = {}
        if ledger_exists:
            cur.execute("select filename, checksum_sha256, status from public.tradingcenter_schema_migrations")
            ledger = {row[0]: (row[1], row[2]) for row in cur.fetchall()}
        rows = []
        for filename in entries:
            raw = (directory / filename).read_bytes()
            objects, flags = extract_evidence(raw.decode("utf-8"))
            checks = [{**obj, "exists": object_exists(cur, obj)} for obj in objects]
            if any(not obj["exists"] for obj in checks):
                flags.append("MISSING_OBSERVED_OBJECT")
            checksum = hashlib.sha256(raw).hexdigest()
            ledger_row = ledger.get(filename)
            state = "unregistered" if not ledger_row else ledger_row[1]
            if ledger_row and ledger_row[0] != checksum:
                flags.append("LEDGER_CHECKSUM_MISMATCH")
            if state != "applied":
                flags.append("NOT_PROVEN_APPLIED")
            rows.append({"filename": filename, "ledger_status": state, "objects": checks, "flags": sorted(set(flags))})
        cur.execute("ROLLBACK")
    return {
        "result": "ADVISORY_ONLY_NOT_A_BASELINE",
        "migration_count": len(entries),
        "ledger_count": len(ledger),
        "unknown_ledger_filenames": sorted(set(ledger) - set(entries)),
        "migrations": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest-only", action="store_true", help="No database connection")
    args = parser.parse_args()
    if args.manifest_only:
        names = manifest_entries(MIGRATIONS)
        print(json.dumps({"manifest_ok": True, "count": len(names)}))
        return
    import psycopg
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        parser.error("DATABASE_URL required (do not print or commit it)")
    # Connect using existing credentials, but enforce read-only at transaction level.
    with psycopg.connect(database_url, autocommit=True) as connection:
        print(json.dumps(audit(MIGRATIONS, connection), indent=2))


if __name__ == "__main__":
    main()
