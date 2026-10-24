# Backend tests: parallel run, CI shards and heavy replay tests

Status: in force on `main` since andre84o/tradingcenter#439 and #441
(2026-10-24). The Backend tests workflow went from 15–30 minutes to about
4 minutes (3:48 on the first sharded run).

## How the suite runs

| Where | Command | What it does |
| --- | --- | --- |
| Locally, simple | `cd backend && pytest -q` | Serial, against `TEST_DATABASE_URL` as is. |
| Locally, as CI | `cd backend && pytest -q -n auto --dist loadgroup` | One pytest-xdist worker per CPU, each on its own database clone. |
| CI (`.github/workflows/backend-tests.yml`) | 4 `pytest (shard i/4)` jobs, each `PYTEST_SHARD=<i>/4 pytest -q -n auto --dist loadgroup --durations=10` | Each test runs in exactly one shard. The final `pytest` job is green only when all shards passed; it is the check name branch protection sees. |

All of this lives in `backend/tests/conftest.py`:

- **Per-worker database** (`pytest_configure`): under xdist each worker
  clones the migrated `TEST_DATABASE_URL` database as `<db>_gw0`,
  `<db>_gw1`, … (`create database … template …`, so the user needs
  CREATEDB rights) and points `TEST_DATABASE_URL` at the clone before the
  test modules read it. Without `-n` or without a test database nothing
  changes.
- **Shards** (`pytest_collection_modifyitems`): with `PYTEST_SHARD=i/n`
  the collected tests are grouped into units (one `xdist_group`, else one
  module) and assigned greedily, heaviest first, to the least loaded shard.
  Weights come from `_SHARD_UNIT_SECONDS`; any other unit weighs 5 ms per
  test. The split is deterministic, so every shard and worker computes the
  same one. Weights only affect balance; a wrong weight never skips or
  duplicates a test.

## Rules for new or changed tests

1. **No dependence on other modules' database state.** Each worker has its
   own clone and modules run in a different order and shard than serially.
   Create what a test needs; a module that leaves rows that colony-wide
   readers count must clean them up (see `_flatten_futures_test_positions`).
   Modules on one xdist worker share its database clone, so a DB test that
   opens a position removes it again (e9c2568f, 2026-10-24).
   Clean up what you create in process state too: a module that uses a
   shared helper which sets `app.dependency_overrides` (for example
   `_client` from `test_agent_advisor_issue_api`) also imports that
   module's autouse fixture that clears them (`_clear_overrides`), or the
   override leaks into later tests on the same worker (c1569e0a). Both leaks
   showed up as order-dependent CI failures after a shard reshuffle.
2. **Shared session caches need one `xdist_group`.** Modules that share a
   session-cached fixture (for example `tests/robustness_fixtures.walk_forward`)
   carry `pytestmark = pytest.mark.xdist_group("<name>")`, so the fixture is
   built once per run and the modules stay in one shard.
3. **Replaying the same synthetic series several times:** pass
   `prepared=prepared_series(candles, interval=…)` from
   `backend/tests/prepared_backtests.py`. Preparation (one Quant snapshot
   per evaluation point) is ~95 % of a replay and does not depend on the
   genome, exit policy or entry risk plan; the helper prepares once per
   worker, keyed by the candle data, and returns a deep copy.
   `run_multitimeframe_backtest` still checks symbol, timeframe, cadence and
   history. Modules sharing one series carry `pytestmark = REPLAY_GROUP`.
   The result must be identical to a run without `prepared=`; check that
   once when you introduce it.
4. **Never share a prepared series between runs whose candles differ**,
   for example look-ahead tests that compare a cut series with the full
   one (`test_strategy_lab_spec.py::test_signals_never_use_future_candles`).
5. **A test that only checks a refusal** (a `ValueError`, a fail-closed
   reason) uses a short series (about 200 candles), not the 1200-candle
   replay, when the refusal does not depend on length.
6. **A new heavy module or group** (more than ~10 s of CPU in total) gets
   an entry in `_SHARD_UNIT_SECONDS`, with the value from the CI log
   (`--durations=10` per shard), so the shards stay balanced. If a shard
   grows past ~3 minutes of tests, rebalance the weights or raise the
   shard count (the matrix in the workflow and `PYTEST_SHARD` together).
7. Never skip, quarantine or shorten a test's real evidence to make CI
   faster. Shortening is only allowed where the assertion provably does
   not depend on the length (rule 5), and caching only where the result is
   identical (rule 3).

## VPS

Nothing to do on the VPS for this. The parallel run, the shards and the
test helpers change only CI and test code. Releases install the backend
without the dev extras (`pip install "$BACKEND"` in
`deploy/tradingcenter-deploy`, `pip install -e "$BACKEND_DIR"` in
`deploy/bootstrap-vps.sh`), so `pytest-xdist` never reaches a release.
`deploy/setup-research-learning.sh` installs `.[dev]` and would add it to
that venv on a rerun, which is harmless.

## Other workflows

The Capability Center repair workflow (`capability-repair-agent.yml`,
`docs/capability-center.md`) still runs its own serial `pytest -q -rs`; it
is outside this change and its policy is not widened by it.
