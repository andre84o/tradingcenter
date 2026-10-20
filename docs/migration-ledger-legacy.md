# Applying pending migrations to a legacy VPS database

The VPS PostgreSQL database predates the migration ledger
(`public.tradingcenter_schema_migrations`). Its historical migrations were
applied by hand and by the `deploy/setup-*.sh` helpers, so the ledger is
empty even though the schema is not. The repository rule is unchanged:

- the ledger is never filled by inference, and no historical migration is
  ever re-run to "catch up";
- `deploy/apply-postgres-migrations.sh --apply` refuses a non-empty database
  without ledger rows, and now also refuses a ledger **gap** (an unrecorded
  manifest entry older than a recorded one), because full apply would
  otherwise re-run every unrecorded historical migration;
- pending migrations are applied one by one with `--apply-explicit`, which
  records a ledger row only for the files it actually applied.

## Procedure for one or more pending files

1. **Backup first.** Take a `pg_dump` of the database (or a provider
   snapshot) before any DDL. Keep the dump until the deploy is verified.
2. **Read-only evidence review.** Run the advisory audit and keep the
   output with the change record:

   ```bash
   cd /opt/tradingcenter/app
   set -a; source /etc/tradingcenter/.env; set +a
   backend/.venv/bin/python scripts/audit_migration_evidence.py > /tmp/migration-audit.json
   ```

   For every file you intend to apply, confirm its prerequisites exist
   (for example `077` needs `public.agents`; `079` needs `public.agents`
   and `public.agent_decisions`) and that its effects are not already
   present. Idempotent files (`create … if not exists`, drop-and-re-add
   constraint) are safe to apply once more; non-idempotent files are not
   and must be reviewed by hand.
3. **Check the files you are about to apply are in the manifest** and that
   the checkout is the reviewed commit:

   ```bash
   deploy/apply-postgres-migrations.sh --verify-only
   git rev-parse HEAD
   ```

4. **Apply explicitly.** The acknowledgement flag is required because the
   ledger does not cover the older entries. It records only the named
   files, with the checksum of the file as applied:

   ```bash
   deploy/apply-postgres-migrations.sh \
     --apply-explicit 077_champion_health_halt_reason.sql \
                      078_agent_advisor_ai_syntheses.sql \
                      079_agent_advisor_autonomous_learning.sql \
                      080_agent_advisor_learning_recovery.sql \
                      081_agent_advisor_autonomy_runs.sql \
     --acknowledge-legacy-ledger
   ```

   A file whose ledger row is already `applied` is skipped; a row in
   `applying` or `failed` state stops the run until it has been inspected.

   For one file the same command can run from GitHub: Actions → "Deploy VPS"
   → `mode = migrate`, `migration = <file>` (`docs/manual-vps-deploy.md`).
   It runs exactly `--apply-explicit <file> --acknowledge-legacy-ledger` on
   the VPS checkout at the dispatched main SHA and restarts nothing.
5. **Verify.** Confirm the effects directly, for example:

   ```sql
   select pg_get_constraintdef(oid)
     from pg_constraint where conname = 'agents_execution_halt_reason_check';
   select to_regclass('public.agent_advisor_ai_syntheses');
   select to_regclass('public.agent_advisor_hypothesis_outcomes');
   ```

   The Strategy Advisor report also stops raising
   `halt_reason_constraint_mismatch` once `077` has taken effect.
6. **Restart** `tradingcenter-api.service` (and the learning service if a
   worker change shipped with the release).

## What stays open

The ledger remains partial by design. A historical baseline needs a
separately reviewed migration-by-migration evidence record, including the
data backfills in `068_position_episode_identity`, `071`, `072` and `073`,
before any `--apply` run is allowed on this database. Until then every new
migration goes through `--apply-explicit`.
