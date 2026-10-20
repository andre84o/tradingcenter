# Staged backend release architecture

Status (2026-10-20): **in use for every service.** All eleven TradingCenter
systemd services run from immutable per-commit release directories under
`/opt/tradingcenter/releases/<40-hex-sha>/backend`, each with its own
`.venv`. Nothing runs from `/opt/tradingcenter/app` any more; that checkout
is the staging source and the place `git pull` lands, not the running code.

Verified on the VPS on 2026-10-20 (after PR #339: missing-symbol handling
in challenger eligibility): research and research-runner run release
`1305bc1`; every other service runs `af57b86`.

| Service | Release |
| --- | --- |
| research, research-runner | `1305bc1` |
| api, colony, quant, intelligence, learning, paper-shadow, realtime-execution, market-data, market-intel | `af57b86` |

The split is deliberate. Between `af57b86` and `1305bc1` the only runtime
change is `research_validation.py` (a requested symbol without history now
fails challenger eligibility), and only the research workers validate
candidates; the other backend changes are scripts and the
`knowledge_operator_verdict` module, which only
`scripts/register_operator_verdict.py` imports. Both units were switched with
`docs/worker-release-operations.md`, came up `active` on the new directory
with `NRestarts=0`, and their journals showed no errors afterwards.

Earlier the same day (after PRs #334–#337: research exit fields, research max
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
