# Worker release operations (per service)

Every TradingCenter service runs from a pinned release directory via a
systemd drop-in (see `docs/staged-backend-release.md`). The API has a
reviewed tool, `deploy/api_release_switch.py`; workers have
`deploy/worker_release_switch.py` (section 2, added 2026-10-24). The manual
`sed` procedure below it stays as the fallback. Neither changes PAPER/LIVE
authority, a Risk Guard setting or a database row.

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

Then lock it, before any service runs it (every service only reads its
release; the watchdog runs as root, so its code must not be writable by
`andre`):

```bash
sudo chown -R root:root /opt/tradingcenter/releases/$SHA && sudo chmod -R go-w /opt/tradingcenter/releases/$SHA && ! sudo -u andre test -w /opt/tradingcenter/releases/$SHA/backend/app/__init__.py && echo LOCKED
```

On the VPS the operator runs this as the `tc-release-lock` helper (not in
the repository); every release since 2026-10-24 was locked with it before
activation. The git worktree metadata stays in
`/opt/tradingcenter/app/.git/worktrees` (owned by `andre`); leave the
checkout's ownership alone, and leave `/opt/tradingcenter/app` on `main` with
a clean tree. Every release in use or kept for rollback was locked this way
on 2026-10-24. The watchdog
(`tradingcenter-worker-watchdog`, a root oneshot started by its timer) is not
in the tool's list: move it with section 2b while
`systemctl is-active tradingcenter-worker-watchdog.service` is inactive; no
restart is needed, the timer starts the next run.

The same staged directory serves the API (`api_release_switch.py activate
--sha $SHA --apply`) and any worker.

## 2. Switch one worker (tool)

`deploy/worker_release_switch.py` moves one allow-listed worker (market-data,
market-intel, quant, intelligence, colony, realtime-execution, learning,
paper-shadow, research-review, research, research-runner, okx-venue-observer;
not the API and not the Research Test-Robot units) from the release it runs
to another staged release:

```bash
# Read-only plan: from/to SHA, the new drop-in, blockers and the rollback command.
python3 deploy/worker_release_switch.py plan --worker intelligence --sha <40-hex-sha>
# Root; switches only this unit.
sudo python3 deploy/worker_release_switch.py activate --worker intelligence --sha <40-hex-sha> --apply
```

It fails closed unless the target release is complete (`app/__init__.py`,
venv metadata, executable `python`), the drop-in pins exactly one release
and the running MainPID's cwd is that release. It then writes
`90-tradingcenter-release.conf.bak-<old sha>`, replaces only the SHA in the
drop-in, runs `daemon-reload` and `restart`, and requires the unit to be
active on the new release with the same MainPID for 10 one-second checks (a
crash loop changes the PID). If that fails it restores the old drop-in,
restarts and verifies the old release (`SWITCH_FAILED_ROLLED_BACK`); if even
that fails it stops with `SWITCH_AND_ROLLBACK_FAILED` and the backup path.
Success prints `WORKER_RELEASE_VERIFIED <unit> <sha> from=<old sha>`.
Rollback is the same command with the old SHA. One switch runs at a time
(`/var/lib/tradingcenter-release/worker-switch.lock`). Tests:
`backend/tests/test_worker_release_switch.py` (systemd mocked).

Without a password prompt (so a session on the VPS can run it) the operator
installs a root-owned copy and one sudoers rule, once per change of the tool:

```bash
sudo install -o root -g root -m 0755 deploy/worker_release_switch.py /usr/local/sbin/tradingcenter-worker-switch
echo 'andre ALL=(root) NOPASSWD: /usr/local/sbin/tradingcenter-worker-switch' | sudo tee /root/tradingcenter-worker-switch.sudoers.new >/dev/null
sudo visudo -cf /root/tradingcenter-worker-switch.sudoers.new && sudo install -o root -g root -m 0440 /root/tradingcenter-worker-switch.sudoers.new /etc/sudoers.d/tradingcenter-worker-switch
```

The rule points at the root-owned copy, never at the checkout (which `andre`
can edit). Every worker runs as `User=andre`, so the rule lets `andre`
restart an allow-listed worker on a staged release, nothing more. Until the
operator has installed this copy, run the tool with `sudo python3
deploy/worker_release_switch.py …` from the checkout as shown above.

`tradingcenter-futures-paper` (P10) is on the allow-list, but the switch
needs a running unit pinned to a release, so its first pin comes from
`sudo bash deploy/setup-futures-paper-worker.sh <sha>`, which installs the
unit and drop-in without enabling or starting it
(`docs/okx-futures-long-short.md`, "Worker service (P10)"). After this
change the root-owned copy in `/usr/local/sbin` must be reinstalled with the
command above before it knows the new unit.

## 2b. Switch one worker (manual fallback)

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
tradingcenter-research-orchestrator-now.service`). History: both were
first pinned to `1f6eb8f` with the setup script on 2026-10-21 (path unit
`active`); on 2026-10-25 all three Test-Robot units moved from `445395f7`
to `4ed60348` (P10) and then to `f75a2cc7` (PR #469).
The Knowledge Bank maintenance services (`tradingcenter-knowledge-daily`
and `-weekly`, oneshot, started by their timers) get their release drop-in
from `sudo bash deploy/setup-knowledge-maintenance.sh <sha>` (refuses an
unstaged release or a run in progress; timers unchanged). Before that
script they ran unpinned from the app checkout; first pinned 2026-10-25
to `f75a2cc7`.
The OKX candle archive (`tradingcenter-okx-candle-archive`, oneshot,
started every 15 minutes by its timer; S0b) gets its unit files and release
drop-in from `sudo bash /opt/tradingcenter/releases/<sha>/deploy/setup-okx-candle-archive.sh <sha>`
(the units come from the release, not the app checkout; refuses an unstaged
release or a run in progress; enables the timer). Rerun it with the new SHA
to move it. Installed 2026-10-27 on `75337b2b` (timer enabled; API and
workers stayed on `aed331d4`).
The equity snapshots (`tradingcenter-equity-snapshot`, oneshot, started at
:05 every hour by its timer; S1-lite) are installed the same way with
`sudo bash /opt/tradingcenter/releases/<sha>/deploy/setup-equity-snapshot.sh <sha>`,
after migration 116. Installed 2026-10-27 on `f2e0e2cd` (timer enabled; API
and workers stayed on `aed331d4`).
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

With the tool: `activate --worker <name> --sha <old sha> --apply`. By hand:

```bash
sudo cp "$DROPIN.bak-$OLD" "$DROPIN" && sudo systemctl daemon-reload && sudo systemctl restart $UNIT.service
```

The previous release directory is never deleted, so rollback needs no
staging.

## 4. Full rollout

Repeat step 2 for each unit. Keep every service on the same SHA unless a
difference is deliberate and noted (as Intelligence was on 2026-10-20 for the
Macro model switch; on 2026-10-25, until P10, the workers and the watchdog
ran `c5e6802f` while the API and the Test-Robot units ran `445395f7`; since
P10 the whole fleet ran `4ed60348`; since PR #469 the workers, the
watchdog (13:20Z) and the Test-Robot units run `f75a2cc7` and, since PR
#471 at 13:13Z, the API `7b9b9924`; on 2026-10-26 until 16:23Z the workers
and the watchdog ran `2f0aa406` while the API and the Test-Robot units ran
`04fd76ed`, deliberately: PRs #490, #492 and #495 changed only research code;
since PR #497 at about 16:26Z the whole fleet runs `aed331d4` except the
watchdog, still on `2f0aa406` until the owner moves its root-owned drop-in,
see `docs/multi-venue-inventory.md`, section 1). Check the
whole fleet (the 13 active services, the Test-Robot units and the watchdog)
with:

```bash
for u in api colony quant intelligence learning research research-review research-runner paper-shadow realtime-execution market-data market-intel okx-venue-observer research-orchestrator research-orchestrator-now strategy-lab-discovery worker-watchdog; do
  printf "%-26s " "$u"; systemctl show tradingcenter-$u.service -p WorkingDirectory --value; done
```

## What this procedure does not do

- No database migration. Those go through `bash
  deploy/apply-postgres-migrations.sh --apply-explicit … --acknowledge-legacy-ledger`
  (or the Deploy VPS `migrate` mode) first, separately, and are verified
  before any worker that reads them moves.
- No `.env` change. All services read `/etc/tradingcenter/.env`.
- No GitHub Actions involvement. The Deploy VPS workflow's `deploy-api` mode
  stages a release and switches only the API (through
  `api_release_switch.py`); it never moves a worker. See
  `docs/manual-vps-deploy.md`.
- No cleanup of old release directories. Prune by hand after the rollback
  target is no longer needed.
