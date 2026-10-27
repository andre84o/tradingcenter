# Manual VPS deployment from GitHub Mobile

Status (2026-10-20): the VPS entrypoint is now versioned in the repository as
`deploy/tradingcenter-deploy` and built on the pinned-release model. Every
service, including the API, runs from `/opt/tradingcenter/releases/<sha>/backend`
via a systemd drop-in (`docs/staged-backend-release.md`), so the previous
hand-written entrypoint, which did `git pull` plus `systemctl restart`,
relaunched the old pinned release and printed `DEPLOY_API_OK` without
deploying anything. The repository version instead stages the release
directory for the SHA (idempotent) and switches the API through
`deploy/api_release_switch.py`, which verifies `/health` 200 and an
unauthenticated 401, pins `api-verified` and keeps a rollback pointer.

**Install or update the entrypoint on the VPS** (root, after the commit that
contains it is on main and pulled into `/opt/tradingcenter/app`):

```bash
sudo install -o root -g root -m 0755 /opt/tradingcenter/app/deploy/tradingcenter-deploy /usr/local/sbin/tradingcenter-deploy
sudo /usr/local/sbin/tradingcenter-deploy verify "$(git -C /opt/tradingcenter/app rev-parse HEAD)"
```

**Verified 2026-10-20:** the repository entrypoint was installed on the VPS
at main `9eff0e9`. The GitHub workflow then ran `verify` (green, 4 s,
`VERIFY_OK 9eff0e9…`, `api-verified=7def6fc…`) and `deploy-api` (green:
staged `/opt/tradingcenter/releases/6cd3c22…`, switched the API from
`7def6fc` to `6cd3c22`, rollback pointer `7def6fc`). SSH, the pinned host
key and the `sudo -n` rule for `/usr/local/sbin/tradingcenter-deploy` are
therefore confirmed working end to end. Workers are never touched by this
workflow; see `docs/worker-release-operations.md`.

Known pitfall: other sessions have left `/opt/tradingcenter/app` on a
`claude/*` branch. Both the old and the new entrypoint refuse unless the
checkout is on `main` with no tracked changes, so a red `verify` with "not on
main" means `git -C /opt/tradingcenter/app switch main` first, which affects
no running service.

Workflow: `.github/workflows/deploy-vps.yml`. It is started manually on **main** through GitHub Actions, never on push or PR merge.

## One-time GitHub setup

Configure these **GitHub Actions secrets** (repository secrets or secrets scoped to the `vps-paper` environment):

- `VPS_DEPLOY_HOST`: VPS DNS name or IP address
- `VPS_DEPLOY_USER`: SSH username with repository access, preferably a dedicated deploy account
- `VPS_DEPLOY_PORT`: SSH port (optional; defaults to 22)
- `VPS_DEPLOY_SSH_KEY`: dedicated private Ed25519 SSH key for CI
- `VPS_SSH_KNOWN_HOSTS`: **verified**, pinned SSH host-key line for this host (and port if nonstandard). Do not blindly trust `ssh-keyscan` output without verifying its fingerprint independently.

Create the `vps-paper` environment in **Settings → Environments**. Restrict the deployment branch to `main`. Configure required reviewers if supported by the repository's GitHub plan. Environment reviewers are an optional *additional* GitHub approval, not a substitute for manually selecting `Run workflow`.

On the VPS, install the *public* half of the dedicated deploy SSH key in the intended account's `~/.ssh/authorized_keys`. Keep private keys out of Git and chat logs. Ensure that account can read/update `/opt/tradingcenter/app`, has read access to GitHub for `git fetch`, and can execute `sudo -n systemctl restart tradingcenter-api.service` if `deploy-api` is chosen. Restrict sudo rights to only the required command rather than granting unrestricted root.

## Running from a phone

Open `andre84o/tradingcenter` → **Actions** → **Deploy VPS** → **Run workflow**, choose `main` and one of:

- `verify` (default): verify SSH access and that the VPS repo is clean, on main and that `origin/main` matches the selected GitHub commit. No code checkout or systemd restart occurs. Git fetch updates remote metadata.
- `migrate` (with the input `migration`, one manifest filename such as `093_research_ai_proposals.sql`): verify those conditions, fast-forward pull main, check that the file is in `backend/postgres/migrations/manifest.txt` at that SHA, then run `deploy/apply-postgres-migrations.sh --apply-explicit <file> --acknowledge-legacy-ledger` as the deploy user (`docs/migration-ledger-legacy.md`). An already applied file is skipped; checksum drift or an unresolved ledger row fails closed. Nothing is staged or restarted, so run `deploy-api` (or move workers) afterwards when the code needs it. Added 2026-10-20 (#366); the installed `/usr/local/sbin/tradingcenter-deploy` must be updated once (see "Install or update the entrypoint" above) before the mode works, and the `sudo -n` rule must allow the command with three arguments. **Verified on the VPS on 2026-10-21 on `702a653e`:** the installed entrypoint already matched the repository (5507 bytes); the first `migrate` run failed with `sudo: a password is required` because `/etc/sudoers.d/tradingcenter-deploy` only allowed `verify` and `deploy-api`. The rule was extended (validated with `visudo -cf`, backup in `/root/tradingcenter-deploy.sudoers.bak`) to

```text
tc-deploy ALL=(root) NOPASSWD: /usr/local/sbin/tradingcenter-deploy verify [0-9a-f]*, /usr/local/sbin/tradingcenter-deploy deploy-api [0-9a-f]*, /usr/local/sbin/tradingcenter-deploy migrate [0-9a-f]* [0-9][0-9][0-9]_*.sql
```

and the next run (`migrate 093_research_ai_proposals.sql`) ended green with `skip applied` and `MIGRATE_OK 702a653e…`. The entrypoint validates the argument count, the SHA and the filename itself, so the sudo wildcards are not the only guard.
- `inventory`: verify those conditions exactly like `verify` (including its `git fetch`), then print a **read-only** report of what actually runs on the VPS: the release each `tradingcenter-*` unit runs, the release directories, the migration ledger, schema facts, open PAPER positions and unsettled orders, allow-listed non-secret flags, public OKX USDC facts, public Kraken USDC/USD facts against the PAPER FX guards, and whether `api-verified` matches the release the API runs. Nothing is pulled, staged, switched, restarted, migrated or written. See "Inventory mode" below; it needs the one-time owner steps there before it works.
- `deploy-api`: verify those conditions, fast-forward pull main, run `deploy/bootstrap-vps.sh --verify-only`, stage `/opt/tradingcenter/releases/<sha>` with its own venv if it is not already complete, then run `deploy/api_release_switch.py activate --sha <sha> --apply`, which switches **only** `tradingcenter-api.service` to that release, verifies it and pins `api-verified`. On activation failure the switch tool restores the previous pinned release itself. If `api-verified` already equals the SHA (a rerun, or another session deployed it first), the switch is skipped, `API_ALREADY_ON_SHA <sha>` is printed and only the service and `/health` checks run, so the run ends green with `DEPLOY_API_OK`. Before 2026-10-21 this case failed with `ReleaseError: Target is already the verified API release`; that red run changed nothing. The installed `/usr/local/sbin/tradingcenter-deploy` must be updated once to get this behaviour.

The job fails closed when the working tree has tracked modifications or when main has changed since the workflow was dispatched. Concurrent manual VPS jobs are serialized.

**Limits:** `verify` and `inventory` change nothing on the VPS apart from verify's `git fetch` of remote metadata. Apart from `migrate`, which applies only the one named migration through the explicit ledger path, this workflow never runs DB migrations, never installs into the shared or any running venv (the only pip install is into the new release's own venv while staging), never installs systemd units, and never restarts the colony, quant, intelligence, learning, realtime execution or other services. Changes requiring those operations still need a separate explicitly approved release procedure. If API activation fails its health or 401 checks, `api_release_switch.py` restores the previous pinned API release; a failure before activation (pull, bootstrap verify, staging) leaves the running API untouched. Monitor Actions job logs before declaring a release successful. LIVE execution remains locked.

## Inventory mode (read-only)

Added 2026-10-22 for P0 of `docs/multi-venue-masterplan.md` (inventory and
documentation only). `tradingcenter-deploy inventory <sha>` answers, from
GitHub, which release each service runs, which migrations are applied and
which non-secret flags are set, without logging in to the VPS. It supersedes
the older `OKX VPS read-only inventory` workflow
(`.github/workflows/okx-vps-readonly-inventory.yml`,
`deploy/okx-vps-readonly-inventory.sh`), which ran as the SSH user and failed
with git "dubious ownership" and an unreadable `/etc/tradingcenter/.env`.
Those files are left unchanged; do not use them for new evidence.

**What it does.** Same preconditions as `verify` (on `main`, no tracked
changes, `origin/main` equals the dispatched SHA; a failure ends red). Then,
as root through the same `sudo -n` entrypoint:

- `app_checkout`: HEAD, branch, clean/DIRTY, `origin/main`, whether HEAD equals
  the SHA, and the contents of `/var/lib/tradingcenter-release/api-verified`
  and `api-rollback-sha`.
- `units`: every `tradingcenter-*` `.service`, `.timer` and `.path` file in
  `deploy/systemd/` of the checkout (no hard-coded subset), read with
  `systemctl show`: load/active/sub state, unit-file state, MainPID, the
  release SHA from `WorkingDirectory` or `ExecStart`
  (`/opt/tradingcenter/releases/<sha>`), whether
  `<unit>.d/90-tradingcenter-release.conf` is among the drop-ins, whether the
  release directory exists, and whether `readlink /proc/<MainPID>/cwd`
  equals `WorkingDirectory`. A service without a release path is
  `release=UNPINNED(app-checkout)`. Installed `tradingcenter-*` units that
  the checkout does not version are listed separately. Then
  `state.api_running_release=<sha>` (the release of
  `tradingcenter-api.service`) and `state.api_verified_matches_running=yes`
  only when `api-verified` is a full SHA equal to that release, the API's
  release drop-in is present and its MainPID cwd equals `WorkingDirectory`;
  anything else is `NO`. `NO` means the API was switched outside
  `deploy-api`: the next `deploy-api` fails closed and `rollback` would use a
  stale pointer. Repair it only with `api_release_switch.py adopt`
  (`docs/api-release-operations.md`, "Adopting a release switched outside the
  manager").
- `releases`: the names of the directories in `/opt/tradingcenter/releases`.
- As the deploy user (`andre`, who already reads the `.env` for `migrate`),
  `python3 -I` from the standard library:
  - `flags`: an explicit allow-list of non-secret flags from
    `/etc/tradingcenter/.env` (venue, PAPER, futures, Agent #1, research
    isolation, Shadow/Champion gates, `DATABASE_BACKEND`); a missing key
    prints `UNSET`. Nothing outside the list is printed, and a key containing
    KEY, SECRET, TOKEN, PASSWORD, PASSPHRASE, URL, DSN, CREDENTIAL, PRIVATE,
    COOKIE or AUTH is never printed even if listed.
  - `database`, `schema_facts`, `migration_ledger`, `paper_state`, `agent1`:
    `psql` with `PGOPTIONS=-c default_transaction_read_only=on -c
    statement_timeout=5000 -c lock_timeout=2000`, each query also prefixed
    with `set transaction read only`. The connection comes from
    `DATABASE_URL`, split into `PG*` variables and never printed. Output:
    every row of `public.tradingcenter_schema_migrations` (filename, status,
    `applied_at`, first 12 characters of the checksum, and whether the
    checksum matches the file in the app checkout), manifest entries without
    a ledger row (`UNRECORDED`), the state of 105 to 108, schema facts that
    prove 106/107/108 independently of the ledger
    (`agent_cycles.intelligence_run_id` nullable, `paper_positions.market_type`
    and `agent_trading_permissions`, `futures_paper_ledger_entries`), open
    `paper_positions` per `market_type` (total if the column is absent),
    `execution_orders` in `submitted`/`partially_filled`,
    `agent_trading_permissions` rows and `futures_enabled` count, the sum of
    `paper_accounts.reserved_margin_usd`, and Agent #1's active generation
    (latest `ACTIVATED`/`ROLLED_BACK` event in
    `autonomous_trader_genome_events`, agent chosen by `agent_number`).
    Missing tables or columns are reported, not queried.
  - `okx_fx`: public GET requests only (no credentials, 10 s timeout, the
    repository's OKX User-Agent `TradingCenter-ConnectivityCheck/1.0`) to
    `OKX_API_URL` when it is an `https://….okx.com` host, otherwise
    `https://eea.okx.com`: every SPOT instrument whose base or quote is USDC
    with its state, whether `USDC-USD`, `USDC-EUR`, `USDT-USDC`, `BTC-USDC`,
    `ETH-USDC` are listed, and the `USDC-USD` ticker (bid, ask, last, ts) if
    it exists. These are facts for the owner's FX decision, not a decision.
  - `kraken_fx` (owner decision 2026-10-22: Kraken is the primary USDC/USD
    source if a reliable pair exists): first the guard constants
    `MIN_USDC_USD`, `MAX_USDC_USD`, `MAX_SPREAD_BPS` and
    `MIN_24H_BASE_VOLUME`, read from
    `backend/app/services/market_data/paper_usdc_fx.py` **in the app
    checkout** (`kraken.guards.source=app_head …`; unreadable is `BLOCKED`,
    never a guessed value). Then public GET requests only (no credentials,
    10 s timeout, the same User-Agent) to
    `https://api.kraken.com/0/public/AssetPairs?pair=USDCUSD`
    (`kraken.usdcusd.listed=yes|no`, then `key`, `altname`, `wsname`,
    `status`) and `…/public/Ticker?pair=USDCUSD`: bid, ask, last, 24h volume
    (`v[1]`, as `paper_usdc_fx` reads it), `spread_bps` =
    (ask − bid) / mid × 10 000, and `band`, `spread`, `volume` =
    `pass|FAIL` with `passes_guards=yes|NO` under the same rules as
    `parse_kraken_usdcusd_ticker` (bid ≤ ask inside the band, spread ≤ cap,
    volume ≥ floor). A single observation is a fact, not a reliability proof.

A section that cannot be read prints `BLOCKED: <reason>` and the run still
ends green; only the preconditions make it red. The whole report passes
through a root-side scrub that replaces the value of `DATABASE_URL`, its
password and every secret-looking `.env` value with `[REDACTED]` and any
`postgres://` string with `[REDACTED_DSN]`.

**Output format** (one fact per line, `KEY=value` or a tag followed by
`key=value` pairs, spaces in values replaced by `_`):

```text
INVENTORY_BEGIN <sha>
inventory_format=1
generated_at_utc=2026-10-22T18:04:55Z
== SECTION app_checkout
app.head=<sha>
app.branch=main
app.tree=clean
app.origin_main=<sha>
app.head_equals_sha=yes
state.api_verified=<sha>
state.api_rollback_sha=<sha>
== SECTION units
UNIT tradingcenter-api.service load=loaded active=active sub=running unit_file=enabled main_pid=1234 release=<sha> pinned_dropin=yes release_dir=present working_directory=/opt/tradingcenter/releases/<sha>/backend main_pid_cwd=/opt/tradingcenter/releases/<sha>/backend cwd_match=yes nrestarts=0 dropins=/etc/systemd/system/tradingcenter-api.service.d/90-tradingcenter-release.conf
UNIT tradingcenter-research-orchestrator.timer load=loaded active=active sub=waiting unit_file=enabled triggers=tradingcenter-research-orchestrator.service dropins=none release=n/a(trigger-unit)
units.manifest_count=26
units.installed_not_in_checkout=none
state.api_running_release=<sha>
state.api_verified_matches_running=NO
== SECTION releases
RELEASE_DIR <sha>
releases.count=4
== SECTION flags
flag.DATABASE_BACKEND=postgres
flag.PAPER_FUTURES_EXECUTION_ENABLED=UNSET
flag.PAPER_FUTURES_WORKER_ENABLED=UNSET
flag_count_allow_listed=34
== SECTION database
db.connected=yes db.transaction_read_only=on db.server_version_num=160015
== SECTION schema_facts
schema.proof_106=present (agent_cycles.intelligence_run_id nullable)
schema.proof_107=present (paper_positions.market_type + agent_trading_permissions)
schema.proof_108=ABSENT (futures_paper_ledger_entries)
== SECTION migration_ledger
manifest.count=99
LEDGER file=105_agent1_autonomous_trader.sql status=applied applied_at=2026-10-21T09:12:03Z checksum12=0123456789ab checksum_vs_app_head=match
ledger.count=…
UNRECORDED file=108_futures_paper_execution.sql
migration.108=UNRECORDED file=108_futures_paper_execution.sql
== SECTION paper_state
open_positions.SPOT=3
open_positions.total=3
unsettled_orders.total=0
agent_trading_permissions.rows=0 agent_trading_permissions.futures_enabled=0
reserved_margin_usd.sum=0 reserved_margin_usd.accounts_nonzero=0
== SECTION agent1
agent1.active_generation=0 agent1.last_activation_event=ACTIVATED …
== SECTION promotion
champion_history.rows=1 champion_history.latest=seeded_none_<lineage>@<version>_<utc>
challengers.rows=1
CHALLENGER id=<uuid> version=<lineage>@<version> source=strategy_candidate last_event=shadow_started_none_<utc> created_at=<utc>
paper_shadow.runs=1 paper_shadow.results=12 paper_shadow.latest_run_challenger=<uuid>_<utc> paper_shadow.latest_result=<utc>_obs_end=<utc>
promotion_gate.decisions=0 promotion_gate.promoted=0 promotion_gate.rejected=0 promotion_gate.latest=none
paper_strategy_activations.listed=0
== SECTION okx_fx
okx.api_host=eea.okx.com okx.api_source=default okx.user_agent=TradingCenter-ConnectivityCheck/1.0
OKX_INSTRUMENT instId=USDC-EUR base=USDC quote=EUR state=live
okx.listed.USDC-USD=no
okx.ticker.USDC-USD=NOT_LISTED
== SECTION kraken_fx
kraken.guards.source=app_head min_usdc_usd=0.985 max_usdc_usd=1.015 max_spread_bps=30 min_24h_volume=1000
kraken.usdcusd.listed=yes
kraken.usdcusd.pair key=USDCUSD altname=USDCUSD wsname=USDC/USD status=online
kraken.ticker.USDCUSD bid=0.99990 ask=0.99991 last=0.99990 volume_24h=1234567.8 spread_bps=0.10
kraken.usdcusd.guards band=pass spread=pass volume=pass passes_guards=yes
INVENTORY_END
INVENTORY_OK <sha>
read-only: nothing pulled, staged, switched, restarted, migrated or written
```

(The values above illustrate the format only; they are not observations.)
`grep '^UNIT '`, `grep '^LEDGER '`, `grep '^UNRECORDED '`,
`grep '^migration\.'`, `grep '^state\.'`, `grep '^kraken\.'` and
`grep 'BLOCKED'` on the job log give the main answers.

**Learning flags and the `promotion` section (2026-10-27,
`docs/self-improving-system-plan.md`, S0).** The flag allow-list also
prints the learning, evolution, advisor, Strategy Lab and runtime flags
(`LEARNING_*`, `RESEARCH_AUTO_*`, `RESEARCH_AI_PROPOSAL_ENABLED`,
`RESEARCH_ROBUSTNESS_REPORTS_ENABLED`, `ADVISOR_*_ENABLED`,
`STRATEGY_LAB_DISCOVERY/AUTOPILOT_ENABLED`,
`PAPER_OPERATOR_STRATEGY_EXECUTION_ENABLED`,
`PAPER_RESEARCH_PARTIAL_EXIT_ENABLED`, `PAPER_AUTOMATIC_ROLLBACK_ENABLED`,
`PAPER_CHAMPION_HEALTH_HALT_ENABLED`, `PAPER_EXPERIMENT_RUNTIME_ENABLED`,
`CAPABILITY_REPAIR_AGENT_ENABLED`, `COLONY_MAX_DAILY_LOSS_PCT`,
`COLONY_MAX_TOTAL_EXPOSURE_PCT`), so a documented learning status can be
checked against the VPS instead of inferred. The `promotion` section reads
`champion_history`, `challengers` + `challenger_events` (newest 10),
`paper_shadow_runs`/`paper_shadow_results` (counts and the latest),
`promotion_gate_decisions` (counts per decision and the latest) and
`paper_strategy_activations` + their latest event status (newest 5), all
bounded, without evidence snapshots. The `okx_archive` section (S0b)
prints one `OKX_CANDLES` line per symbol, price kind and interval in
`venue_historical_candles` (rows, first and last open time, and `missing`:
candles absent between the first and the last, never filled) and one
`OKX_FUNDING` line per contract. The `equity_snapshots` section (S1-lite,
migration 116) prints one `EQUITY_CHAIN` line per agent and benchmark chain
(rows, newest capture, newest hash, broken links); the newest hash in the
GitHub log anchors the chain outside the database. Until the owner reinstalls the
entrypoint ("Install or update the entrypoint" above), an inventory run
still prints the old report: run 40498462599 (#114, 2026-10-27 11:45Z)
did, and it is the last run before this change. **Done 2026-10-27:** the
owner reinstalled the entrypoint from the checkout on `75337b2b` (as root;
`git rev-parse` must then run as `andre`, `sudo -u andre git -C
/opt/tradingcenter/app rev-parse HEAD`, or git refuses the repository with
"dubious ownership" and the entrypoint answers "Expected full lowercase
SHA"); run 40508700638 (#115, 13:03Z) printed both new sections. The
owner reinstalled it again from `3be6ad00` the same day for the
`equity_snapshots` section (verify on `bdc1cdc4`; run 40524177903, #117).
Note: `verify` compares with the current GitHub `main`, so it fails with
"GitHub main SHA mismatch" when `main` moved during the step; pass the
current SHA. GitHub masks any substring of the log equal to a workflow
secret (`***`), also inside a printed hash. The read-only contract is enforced by
`backend/tests/test_deploy_inventory_mode.py`.

**One-time owner steps (done by the owner, never by an agent).** After the
commit with the inventory mode is merged to `main` and `/opt/tradingcenter/app`
is on that commit (a `deploy-api` or `migrate` run, or
`git -C /opt/tradingcenter/app pull --ff-only origin main` as the deploy
user, moves the checkout and changes no running service):

1. Reinstall the entrypoint and check it:

   ```bash
   sudo install -o root -g root -m 0755 /opt/tradingcenter/app/deploy/tradingcenter-deploy /usr/local/sbin/tradingcenter-deploy
   sudo /usr/local/sbin/tradingcenter-deploy verify "$(git -C /opt/tradingcenter/app rev-parse HEAD)"
   ```

2. Extend the sudo rule, following the `migrate` precedent above: back it up,
   edit a copy, validate the copy, then install it.

   ```bash
   sudo cp -p /etc/sudoers.d/tradingcenter-deploy /root/tradingcenter-deploy.sudoers.bak.$(date -u +%Y%m%d)
   sudo cp -p /etc/sudoers.d/tradingcenter-deploy /root/tradingcenter-deploy.sudoers.new
   sudoedit /root/tradingcenter-deploy.sudoers.new   # add the inventory entry below
   sudo visudo -cf /root/tradingcenter-deploy.sudoers.new
   sudo install -o root -g root -m 0440 /root/tradingcenter-deploy.sudoers.new /etc/sudoers.d/tradingcenter-deploy
   sudo visudo -c
   ```

   The rule then reads:

   ```text
   tc-deploy ALL=(root) NOPASSWD: /usr/local/sbin/tradingcenter-deploy verify [0-9a-f]*, /usr/local/sbin/tradingcenter-deploy inventory [0-9a-f]*, /usr/local/sbin/tradingcenter-deploy deploy-api [0-9a-f]*, /usr/local/sbin/tradingcenter-deploy migrate [0-9a-f]* [0-9][0-9][0-9]_*.sql
   ```

3. Run **Deploy VPS** with `mode=inventory` on `main` and keep the job log as
   the evidence. Without step 2 the run fails with
   `sudo: a password is required`, which changes nothing.

A later change to the inventory report (for example the `state.api_*` and
`kraken_fx` lines) reaches the VPS only after step 1 is repeated from the
updated checkout; the sudo rule does not change.

## First run checklist

1. Configure GitHub secrets, the deployment environment and the VPS SSH public key.
2. Run `verify` from GitHub Actions.
3. Only after a successful verify, select `deploy-api` for an API-only change that needs no DB migration, Python dependency update or other service restart.
