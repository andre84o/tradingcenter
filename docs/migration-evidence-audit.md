# Read-only migration evidence audit

Run on the VPS **without applying migrations**:

```bash
cd /opt/tradingcenter/app
git pull --ff-only origin main  # only after the PR has been approved and merged
set -a
source /etc/tradingcenter/.env
set +a
backend/.venv/bin/python scripts/audit_migration_evidence.py > /tmp/tradingcenter-migration-audit.json
```

The output is an advisory JSON report. It probes a subset of SQL-declared tables,
views, indexes, routines and columns using PostgreSQL catalogs in a **read-only
transaction** and compares recorded migration checksums, when available.
It does not modify the ledger, baseline a legacy database, execute migrations,
run tests against live tables, or change PAPER/LIVE execution settings.

Important limitations:

- This is regex-based evidence extraction, **not a complete PostgreSQL SQL parser**.
- Missing objects can indicate later intentional drops/renames.
- Present objects do not verify full definitions, constraints, permissions, trigger
  semantics, historical row changes or data backfills.
- `DATA_DML_REQUIRES_MANUAL_REVIEW` and `OTHER_SQL_REQUIRES_MANUAL_REVIEW`
  mean the migration requires review beyond the automatic catalog probes.
- `NOT_PROVEN_APPLIED` is expected for TradingCenter's existing empty migration
  ledger. Do **not** fill the ledger automatically or run `--apply` on the legacy
  database because this report looks clean.
- A verified historical baseline needs a separately reviewed migration-by-migration
  evidence record, including stateful/data-changing operations, before writes.
- This audit does **not** authorize GitHub Actions migrations or rollback.
