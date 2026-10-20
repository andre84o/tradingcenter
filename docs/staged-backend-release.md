# Staged backend release architecture

Status (2026-10-20): **in use for every service.** All eleven TradingCenter
systemd services run from immutable per-commit release directories under
`/opt/tradingcenter/releases/<40-hex-sha>/backend`, each with its own
`.venv`. Nothing runs from `/opt/tradingcenter/app` any more; that checkout
is the staging source and the place `git pull` lands, not the running code.

Verified on the VPS on 2026-10-20 (after PRs #343–#349: risk-adjusted
Promotion Gate paths, PAPER research exits, research history, daily Shadow,
operator path for manual candidates): every service runs release `d09157f`.

| Service | Release |
| --- | --- |
| api, colony, quant, intelligence, learning, research, research-runner, paper-shadow, realtime-execution, market-data, market-intel | `d09157f` |

Later on 2026-10-20 (after PR #358, human agent names) migration
`089_agent_human_names.sql` was applied with `--apply-explicit` and its
columns verified first; then the API was switched to `b4e7a8c`
(`API_RELEASE_VERIFIED b4e7a8c37b63…`) and colony was moved by hand from
`7e30217` to `b4e7a8c` (`active`, `NRestarts=0`, no journal errors). Colony
was therefore on `7e30217`, not `d09157f`, before this move. No other worker
was moved; they were not re-checked in this rollout. Backfill ran from the
release with `PYTHONPATH=$PWD`: `scripts/<name>.py` puts `scripts/`, not
`backend/`, on `sys.path`, so without it `app` resolved to a copy without the
new module. Services are unaffected: colony runs `python -m
app.workers.colony` and the API `uvicorn app.main:app` from the release's
`backend/` working directory, which imports the release source.

Order and evidence (`d09157f` rollout):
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
- Services may legitimately sit on different SHAs for a while (Intelligence is
  one commit ahead today), but a full rollout should move every service.

## Tooling

- `deploy/api_release_switch.py` — the only apply tool. API-only: stages
  nothing, switches the API drop-in, verifies health and 401, pins
  `api-verified` and keeps a rollback pointer. See
  `docs/api-release-operations.md`.
- `deploy/tradingcenter-deploy` — the VPS entrypoint for the GitHub
  "Deploy VPS" workflow. `deploy-api` stages the release directory for the
  SHA if needed and then calls the switch tool. It must be installed to
  `/usr/local/sbin` by hand; see `docs/manual-vps-deploy.md`.
- `deploy/backend_release_plan.py` and `deploy/backend_release_cutover.py` —
  read-only planners. They print the intended per-service layout and never
  create directories or write drop-ins.
- Worker drop-ins are written by hand today. There is no repository tool that
  stages a release and switches a worker; the manual procedure and its
  rollback are documented in `docs/worker-release-operations.md`.

## Still open

1. A locked dependency set with hashes for the release venvs. Today each
   release venv is built with `pip install <release>/backend`, which resolves
   dependencies at build time.
2. A reviewed apply tool for worker cutover with the same guarantees the API
   tool has: locking, pinned rollback, health gates beyond "unit is active".
3. In-flight PAPER order handling across worker restarts remains untested as a
   release step; restarts have so far been done between cycles.
4. Database migrations are not part of any release tool and stay on the
   `--apply-explicit` ledger procedure in `docs/migration-ledger-legacy.md`.
