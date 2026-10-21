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
- `deploy-api`: verify those conditions, fast-forward pull main, run `deploy/bootstrap-vps.sh --verify-only`, stage `/opt/tradingcenter/releases/<sha>` with its own venv if it is not already complete, then run `deploy/api_release_switch.py activate --sha <sha> --apply`, which switches **only** `tradingcenter-api.service` to that release, verifies it and pins `api-verified`. On activation failure the switch tool restores the previous pinned release itself. If `api-verified` already equals the SHA (a rerun, or another session deployed it first), the switch is skipped, `API_ALREADY_ON_SHA <sha>` is printed and only the service and `/health` checks run, so the run ends green with `DEPLOY_API_OK`. Before 2026-10-21 this case failed with `ReleaseError: Target is already the verified API release`; that red run changed nothing. The installed `/usr/local/sbin/tradingcenter-deploy` must be updated once to get this behaviour.

The job fails closed when the working tree has tracked modifications or when main has changed since the workflow was dispatched. Concurrent manual VPS jobs are serialized.

**Limits:** Apart from `migrate`, which applies only the one named migration through the explicit ledger path, this workflow never runs DB migrations, never installs into the shared or any running venv (the only pip install is into the new release's own venv while staging), never installs systemd units, and never restarts the colony, quant, intelligence, learning, realtime execution or other services. Changes requiring those operations still need a separate explicitly approved release procedure. If API activation fails its health or 401 checks, `api_release_switch.py` restores the previous pinned API release; a failure before activation (pull, bootstrap verify, staging) leaves the running API untouched. Monitor Actions job logs before declaring a release successful. LIVE execution remains locked.

## First run checklist

1. Configure GitHub secrets, the deployment environment and the VPS SSH public key.
2. Run `verify` from GitHub Actions.
3. Only after a successful verify, select `deploy-api` for an API-only change that needs no DB migration, Python dependency update or other service restart.
