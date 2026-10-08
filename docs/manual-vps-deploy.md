# Manual VPS deployment from GitHub Mobile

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
- `deploy-api`: verify those conditions, fast-forward pull main, run `deploy/bootstrap-vps.sh --verify-only`, then restart **only** `tradingcenter-api.service` and check `/health`.

The job fails closed when the working tree has tracked modifications or when main has changed since the workflow was dispatched. Concurrent manual VPS jobs are serialized.

**Limits:** This workflow never runs DB migrations, pip installation, systemd unit installation, or restarts the colony, quant, intelligence, learning, realtime execution or other services. Changes requiring those operations still need a separate explicitly approved release procedure. If checks fail after the Git pull, the workflow does **not** automatically roll back the VPS. Monitor Actions job logs before declaring a release successful. LIVE execution remains locked.

## First run checklist

1. Configure GitHub secrets, the deployment environment and the VPS SSH public key.
2. Run `verify` from GitHub Actions.
3. Only after a successful verify, select `deploy-api` for an API-only change that needs no DB migration, Python dependency update or other service restart.
