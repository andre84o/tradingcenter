# Staged backend release architecture

Status: **in use for every service.** Every TradingCenter systemd service
(13 active `tradingcenter-*` services, plus the Research Test-Robot oneshots
and the root worker watchdog) runs from an immutable per-commit release
directory under `/opt/tradingcenter/releases/<40-hex-sha>/backend`, each
with its own `.venv`. Nothing runs from `/opt/tradingcenter/app` any more;
that checkout stays on `main` with a clean tree and is the staging source
and the place `git pull` lands, not the running code. The futures worker's
unit (P10) gets its first release pin from
`deploy/setup-futures-paper-worker.sh`; it was installed on 2026-10-25,
is pinned to `2f0aa406` (2026-10-26) and is not enabled or started
(`docs/okx-futures-long-short.md`, "Worker service (P10)").

Current state (2026-10-26): the API (`API_RELEASE_VERIFIED` 16:23:53Z), all
active workers (colony 16:26:25Z, realtime-execution 16:26:35Z), the
knowledge maintenance services, the futures worker's unit (pinned, not
started) and the Test-Robot units (16:26:46Z) run `aed331d4` (PR #497, PAPER
partial exit with `PAPER_RESEARCH_PARTIAL_EXIT_ENABLED` off), after migration
115 was applied at 16:23Z. The worker watchdog still runs `2f0aa406`: its
drop-in is root-owned and needs the owner's sudo. Before that the API and the
Test-Robot ran `04fd76ed` (PR #495, 14:42Z) and `12f1f7fb` (PR #492, 10:49Z);
`7d7e459a` (10:14Z) answered 503 on every `/v1/research/queue` request: it
had deleted two profiles that stored tests still used. The current releases and their history
are kept in `docs/multi-venue-inventory.md`, section 1. On 2026-10-25 at
13:13Z the fleet ran `f75a2cc7` and the API `7b9b9924`.
Earlier that day the workers and watchdog ran `c5e6802f`, the Test-Robot
`445395f7` and the API `d4113848`. Each release was staged under `/opt/tradingcenter/releases`
and locked (root-owned, not writable by `andre`, with the operator's
`tc-release-lock` helper, see `docs/worker-release-operations.md` section 1)
before activation; workers were switched with `worker_release_switch.py`
(`WORKER_RELEASE_VERIFIED`), the API with `api_release_switch.py`
(`API_RELEASE_VERIFIED`, which also pins `api-verified`), the Test-Robot
units with `deploy/setup-research-orchestrator.sh`. The latest applied
migration is `112_strategy_venue_identity.sql`
(`docs/migration-ledger-legacy.md`). Verify against the VPS before relying
on this; it is a snapshot.

## History (2026-10-20, eleven services)

Verified on the VPS on 2026-10-20 (after PRs #343–#349: risk-adjusted
Promotion Gate paths, PAPER research exits, research history, daily Shadow,
operator path for manual candidates): every service then running (eleven at
the time) ran release `d09157f`.

| Service | Release |
| --- | --- |
| api, colony, quant, intelligence, learning, research, research-runner, paper-shadow, realtime-execution, market-data, market-intel | `d09157f` |

Order and evidence:
- Workers were first moved to `9cd6aee` (#348) and the API to `9cd6aee`
  (`API_RELEASE_VERIFIED`), but migration 088 had not run: the migration
  script has no execute bit in the checkout, so `deploy/apply-postgres-migrations.sh`
  failed with `Permission denied` and the failure went unnoticed.
- Migration `088_paper_research_atr_trail.sql` was applied at about 17:22
  CEST with `bash deploy/apply-postgres-migrations.sh --apply-explicit
  088_paper_research_atr_trail.sql --acknowledge-legacy-ledger` after a
  scoped `paper_positions` backup; both columns verified.
- Between about 17:16 and 17:23 realtime-execution on `9cd6aee` failed its
  position read (`column p.stop_source does not exist`). There were no open
  positions and no trades in that window; the colony fallback covered
  protective checks. No errors after the restart.
- All ten workers were moved from `9cd6aee` to `d09157f` (active,
  `NRestarts=0`) and the API through `api_release_switch.py`
  (`API_RELEASE_VERIFIED d09157f…`).

Lesson: run the migration first and verify its columns before moving any
worker that reads them; run the script with `bash`.

Earlier the same day (after PR #339) research and research-runner ran
`1305bc1` while every other service ran `af57b86`. Before that (after PRs #334–#337: research exit fields, research max
hold, challenger-eligibility-v2, per-symbol validation results) every service
was moved to `af57b86`:

All moved from `2e42860` the same day, research and research-runner with no
active leases; the API through `deploy/api_release_switch.py`
(`API_RELEASE_VERIFIED`). No unit restarted on its own and the colony,
research, research-runner and learning journals showed no errors. The
release changes research validation and replay only; PAPER behaviour is the
step 5 behaviour from `2e42860`.

Earlier the same day (after step 5, PR #332) every service was moved to
`2e42860`:

Moved the same day from: colony and api `5a02f17`; intelligence `3333d82`
(Macro on DeepSeek Flash, contained in `2e42860`); learning `db7f924`; all
others `7def6fc`. Workers were switched with the manual procedure in
`docs/worker-release-operations.md` (research and research-runner with no
active leases), the API with `deploy/api_release_switch.py`. No unit restarted
on its own and no journal showed an error afterwards.

## Mechanism

Each service has a systemd drop-in,
`/etc/systemd/system/tradingcenter-<service>.service.d/90-tradingcenter-release.conf`,
that overrides `WorkingDirectory` and `ExecStart` to the release directory and
its venv launcher. The base unit files in `deploy/systemd/` still point at
`/opt/tradingcenter/app`; the drop-in wins. `systemctl show <unit> -p
WorkingDirectory` tells you which release a service actually runs.

Consequences:

- `git pull` in `/opt/tradingcenter/app` followed by `systemctl restart` does
  **not** change what runs. The restart relaunches the pinned release.
- A release must be staged (worktree + venv + compileall) before any drop-in
  may point at it. See `docs/worker-release-operations.md`.
- Services may legitimately sit on different SHAs for a while (on
  2026-10-20 Intelligence was one commit ahead; until P10 on 2026-10-25 the
  workers ran `c5e6802f` and the API and Test-Robot `445395f7`), but a full rollout
  should move every service that the change affects.

## Tooling

- `deploy/api_release_switch.py` — the API apply tool. API-only: stages
  nothing, switches the API drop-in, verifies health and 401, pins
  `api-verified` and keeps a rollback pointer. Its `adopt` action only
  re-pins `api-verified` to a release the API already runs after the API
  was switched outside the tool (no drop-in change, no restart). See
  `docs/api-release-operations.md`.
- `deploy/tradingcenter-deploy` — the VPS entrypoint for the GitHub
  "Deploy VPS" workflow. `deploy-api` stages the release directory for the
  SHA if needed and then calls the switch tool; `migrate` applies one named
  manifest migration with `--apply-explicit <file> --acknowledge-legacy-ledger`
  and restarts nothing. It must be installed to `/usr/local/sbin` by hand;
  see `docs/manual-vps-deploy.md`. When `deploy-api` stages a release itself
  it does so as `andre` and does not lock it; stage and lock first
  (`docs/worker-release-operations.md` section 1) and `deploy-api` reports
  `RELEASE_ALREADY_STAGED`.
- `deploy/worker_release_switch.py` (since 2026-10-24) — the worker apply
  tool. One allow-listed worker per call: plan, switch the drop-in's SHA,
  restart, verify active + cwd + stable MainPID, roll back by itself on
  failure (`WORKER_RELEASE_VERIFIED`). It stages nothing and does not cover
  the API, the Test-Robot units (pinned by
  `deploy/setup-research-orchestrator.sh`) or the root worker watchdog
  (manual, section 2b). See `docs/worker-release-operations.md`.
- `deploy/backend_release_plan.py` and `deploy/backend_release_cutover.py` —
  read-only planners. They print the intended per-service layout and never
  create directories or write drop-ins.

## Still open

1. A locked dependency set with hashes for the release venvs. Today each
   release venv is built with `pip install <release>/backend`, which resolves
   dependencies at build time.
2. Worker cutover: `deploy/worker_release_switch.py` now gives a lock, a
   drop-in backup with automatic rollback and an active/cwd/stable-PID gate.
   Still open: a worker health gate beyond the process (for example one
   clean work cycle; today the operator watches the journal), a tool that
   stages and locks a release, and tool coverage for the watchdog.
3. In-flight PAPER order handling across worker restarts remains untested as a
   release step; restarts have so far been done between cycles.
4. Database migrations are not part of any release switch and stay on the
   `--apply-explicit` ledger procedure in `docs/migration-ledger-legacy.md`
   (by hand, or one file at a time through the Deploy VPS `migrate` mode).
   Apply the migration and verify it before moving any service that reads
   it.
