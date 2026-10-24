# Transactional PAPER entry pause (migration 087)

This protection belongs to PostgreSQL, not a worker's process-local settings.
Once migration 087 is installed, **every INSERT of a positive PAPER position or
UPDATE that increases quantity** must acquire a shared lock on the singleton
`public.paper_entry_control` row. It therefore covers still-running older
workers that use the same PostgreSQL `paper_positions` table, regardless of
execution role. Decreases and closes continue. Backtests and stateless
`/paper/execute` calculations do not write this table.

## Activation (operator only, after migration 087)

Use the existing DATABASE_URL in a privileged local VPS terminal. Never paste
credentials in Actions logs. Verify the migration ledger first.

```sql
BEGIN;
SET LOCAL lock_timeout = '10s';
UPDATE public.paper_entry_control
   SET entries_paused = true, updated_at = now()
 WHERE singleton = true;
COMMIT;
SELECT entries_paused, updated_at
  FROM public.paper_entry_control WHERE singleton = true;
```

A confirmed COMMIT is the *barrier*: earlier in-flight transactions that had
already acquired the shared lock must finish before it commits. Later positive
position writes fail, including those initiated by old code. If activation
times out, do not assume the pause is active; inspect current status and retry
after diagnosing blockers. This only guards database position increases. It
does not pause calculations, signal generation, external venues, or any
unverified write path bypassing `paper_positions`.

An entry refused by the pause is not retried. The colony cycle that
tried to write it fails (`agent_cycles.status = 'failed'`,
`ColonyRepositoryError: … PAPER_ENTRY_PAUSED`), and no `execution_orders`
or `trades` row is written even though Risk Guard approved it; the signal
is gone when the pause is lifted. Observed 2026-10-22 16:06 and 16:08 CEST
for `balanced-day` (two approved ETH/USD entries during the release pause,
lifted 16:30:45). Keep the pause as short as the release allows.

To resume, only after the release is healthy:

```sql
BEGIN;
UPDATE public.paper_entry_control
   SET entries_paused = false, updated_at = now()
 WHERE singleton = true;
COMMIT;
```

## Futures PAPER positions (phase C)

The pause covers futures PAPER adds the same way (futures engine, branch in
review, `docs/okx-futures-long-short.md`): an OPEN inserts and an INCREASE
raises `paper_positions.quantity` on a FUTURES row, so the
`enforce_paper_entry_pause_trigger` refuses it (the engine maps
`PAPER_ENTRY_PAUSED` to `paper_entries_paused`). The futures Risk Guard also
reads `paper_entry_control` before planning an add and treats a missing row
as paused. REDUCE, CLOSE, funding and liquidation of existing futures
positions continue during a pause.

## Rollout prerequisites

1. Review code paths and make sure all production PAPER entry writes reach
   `paper_positions`. Verify database user permissions and migration 087
   against a disposable PostgreSQL 17 database first.
2. Use the legacy-ledger-safe `--apply-explicit` with the reviewed acknowledgement
   to apply only migration 087. **Do not** run `--apply` on the legacy VPS.
3. Activate the barrier and observe zero new position increases. Recheck open
   positions and unsettled orders. Keep protective exits operating.
4. Perform a separately approved coordinated release for code and migration
   086. Do not assume the existing planning scripts perform deployment.
5. Resume only after API/workers/learning/risk-health checks and rollback
   readiness pass.

This feature deliberately has no automatic pause/resume endpoint or workflow:
GitHub CI must not gain mutation authority over production trading state.
The pause remains active across worker restarts and does not alter LIVE flags.
