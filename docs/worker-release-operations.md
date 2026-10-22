# Worker release operations (manual, per service)

Every TradingCenter service runs from a pinned release directory via a
systemd drop-in (see `docs/staged-backend-release.md`). The API has a
reviewed tool, `deploy/api_release_switch.py`. Workers do not: this is the
manual procedure used on the VPS, written down so it is repeatable and so
rollback is one command. It changes no PAPER/LIVE authority, no Risk Guard
setting and no database row.

Run as `andre` with `sudo` where shown. Hardcode the SHA rather than relying
on a shell variable; variables set in another shell have twice produced a
venv in the wrong place.

## 1. Stage the release once per commit

```bash
cd /opt/tradingcenter/app && git pull --ff-only && git rev-parse HEAD   # must equal the SHA below
SHA=<40-hex-sha>
cd /opt/tradingcenter/app && git worktree prune && \
git worktree add --detach /opt/tradingcenter/releases/$SHA $SHA && \
python3 -m venv /opt/tradingcenter/releases/$SHA/backend/.venv && \
/opt/tradingcenter/releases/$SHA/backend/.venv/bin/python -m pip install --upgrade pip && \
/opt/tradingcenter/releases/$SHA/backend/.venv/bin/python -m pip install /opt/tradingcenter/releases/$SHA/backend && \
/opt/tradingcenter/releases/$SHA/backend/.venv/bin/python -m compileall -q /opt/tradingcenter/releases/$SHA/backend/app && \
test -x /opt/tradingcenter/releases/$SHA/backend/.venv/bin/python && echo STAGED
```

The same staged directory serves the API (`api_release_switch.py activate
--sha $SHA --apply`) and any worker.

## 2. Switch one worker

```bash
UNIT=tradingcenter-intelligence            # the service to move
OLD=$(systemctl show $UNIT.service -p WorkingDirectory --value | sed -E 's#.*/releases/([0-9a-f]{40})/backend#\1#')
DROPIN=/etc/systemd/system/$UNIT.service.d/90-tradingcenter-release.conf
echo "from=$OLD to=$SHA"
sudo cp "$DROPIN" "$DROPIN.bak-$OLD" && \
sudo sed -i "s#$OLD#$SHA#g" "$DROPIN" && \
grep -c "$SHA" "$DROPIN" && \
sudo systemctl daemon-reload && \
sudo systemctl restart $UNIT.service && \
sleep 5 && systemctl show $UNIT.service -p WorkingDirectory -p ActiveState -p NRestarts
```

Expected: `WorkingDirectory` on the new SHA, `ActiveState=active`,
`NRestarts=0`. Then watch the unit's journal through one full cycle:

```bash
sudo journalctl -u $UNIT.service --since "20 minutes ago" --no-pager | grep -iE "error|traceback" || echo NO_RECENT_ERRORS
```

The nightly Research Test-Robot (`tradingcenter-research-orchestrator`, a
oneshot service started by its timer) gets its first drop-in from
`sudo bash deploy/setup-research-orchestrator.sh <sha>`; its drop-in also
sets `Environment=PYTHONPATH=<release>/backend`, so move it with the same
`sed` (every occurrence of the SHA). The "Kör nu" service
(`tradingcenter-research-orchestrator-now.service`, started by its `.path`
unit) has its own drop-in with the same pin; rerunning the setup script
with the new SHA moves both. Switch them while no run is active
(`systemctl is-active tradingcenter-research-orchestrator.service
tradingcenter-research-orchestrator-now.service`). Both were pinned to
`1f6eb8f` with the setup script on 2026-10-21 (path unit `active`).
The Strategy Lab discovery timer (`tradingcenter-strategy-lab-discovery`,
00/06/12/18; the test timer runs at 03/09/15/21) is installed and pinned by
the same setup script, so rerunning it with the new SHA moves all three
services and enables the new timer. Also check
`systemctl is-active tradingcenter-strategy-lab-discovery.service` before
switching.

Restart between cycles where possible. Workers that hold leases or run long
jobs (`research`, `research-runner`) release orphaned leases on startup, but
an in-progress walk-forward window is redone; restart them when their queue
is idle.

## 3. Rollback one worker

```bash
sudo cp "$DROPIN.bak-$OLD" "$DROPIN" && sudo systemctl daemon-reload && sudo systemctl restart $UNIT.service
```

The previous release directory is never deleted, so rollback needs no
staging.

## 4. Full rollout

Repeat step 2 for each unit. Keep every service on the same SHA unless a
difference is deliberate and noted (as Intelligence was on 2026-10-20 for the
Macro model switch). Check the whole fleet with:

```bash
for u in api colony quant intelligence learning research research-runner paper-shadow realtime-execution market-data market-intel; do
  printf "%-22s " "$u"; systemctl show tradingcenter-$u.service -p WorkingDirectory --value; done
```

## What this procedure does not do

- No database migration. Those go through `deploy/apply-postgres-migrations.sh
  --apply-explicit … --acknowledge-legacy-ledger` first, separately.
- No `.env` change. All services read `/etc/tradingcenter/.env`.
- No GitHub Actions involvement. The `deploy-api` workflow restarts the API
  from its pinned release and therefore cannot deploy new code; see
  `docs/manual-vps-deploy.md`.
- No cleanup of old release directories. Prune by hand after the rollback
  target is no longer needed.
