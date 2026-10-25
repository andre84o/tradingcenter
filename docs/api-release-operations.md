# API-only release operations (pinned release manager)

This document describes the API release manager,
`deploy/api_release_switch.py`. Its isolated unit tests and read-only checks
were first verified against the VPS API release `7518f22` before integration
(historical). Since then it has been the production path for every API
cutover, directly or through the Deploy VPS `deploy-api` mode; on 2026-10-25
01:46 UTC the API moved from `445395f7` to `abcd9806` (PR #459) and at
10:13 UTC from `abcd9806` to `d4113848` (PR #462, run #92), and at
11:13:13Z from `d4113848` to `4ed60348` (PR #466, P10, run #93), and at
12:48:15Z from `4ed60348` to `5a8598bc` (PR #468, run #96), and at
13:01:15Z from `5a8598bc` to `f75a2cc7` (PR #469, run #97), and at
13:13:41Z from `f75a2cc7` to `7b9b9924` (PR #471, run #98), all through
Deploy VPS `deploy-api` (`API_RELEASE_VERIFIED`, `DEPLOY_API_OK`, rollback the
previous release; `activate` also pins `api-verified`). `deploy-api` stages
the release but does not lock it; lock it afterwards with `tc-release-lock`
(done for `4ed60348`, `5a8598bc` and `f75a2cc7`; `7b9b9924`: see
`docs/multi-venue-inventory.md`). Do not run an apply action against
production without separately reviewing and explicitly approving the target
release.

## Preconditions

- Only tradingcenter-api.service is modified. PAPER/LIVE, Risk Guard, database
  migrations and trading workers remain unchanged.
- Stage a complete detached release at
  /opt/tradingcenter/releases/<40-character-sha>/backend, including its own
  executable Python and Uvicorn launchers and venv metadata, and lock it
  (root-owned, `tc-release-lock`; `docs/worker-release-operations.md`
  section 1) before activation. The switch tool itself checks completeness,
  not ownership.
- The current API must already run from the detached version recorded by
  /var/lib/tradingcenter-release/api-verified; its systemd override must match
  that exact version. Mismatches fail closed rather than adopting unknown state;
  only the explicit `adopt` action below re-pins a verified running release.
- Review auth, database compatibility and the isolated API smoke test first.

## Commands after review and merge

~~~bash
# Read-only preview; never deploys anything.
python3 deploy/api_release_switch.py plan --sha <40-character-sha>

# Requires root; switches only the API, verifies and pins the new SHA.
python3 deploy/api_release_switch.py activate --sha <40-character-sha> --apply

# Explicitly return to the previously verified detached release.
python3 deploy/api_release_switch.py rollback --apply

# Restore the pinned starting release after an interrupted cutover.
python3 deploy/api_release_switch.py recover --apply

# Re-pin api-verified to the release the API already runs (no restart);
# read-only plan first, see "Adopting a release switched outside the manager".
python3 deploy/api_release_switch.py adopt --sha <40-character-sha>
python3 deploy/api_release_switch.py adopt --sha <40-character-sha> --apply [--rollback-sha <sha>]
~~~

Activation uses a nonblocking lock and records the starting SHA, original
rollback SHA (or an explicit NONE sentinel), and proposed SHA before swapping
the API-only managed systemd drop-in. It checks active service
state, actual MainPID working directory, two consecutive checks with an
unchanged PID, HTTP 200 from /health, and HTTP 401 from an unauthenticated
/v1/advisor/report request. The 401 verifies the authentication boundary,
**not** the authenticated report contents.

On success, api-verified becomes the new full SHA; api-rollback-sha is set
to the former full SHA, and the pending markers are cleared. On failure the
original detached release is restored and checked. If recovery itself fails,
the pre-cutover snapshot and pending marker are deliberately preserved.
Recovery restores the original rollback pointer too, including when the
cutover was interrupted between marking the new version and clearing pending. The explicit
recover command handles interruptions, including one between state writes.

## Adopting a release switched outside the manager (`adopt`)

`activate` and `rollback` trust `api-verified`: the existing drop-in must equal
the override of that SHA, and `rollback` goes to `api-rollback-sha`. When the
API was switched by hand (drop-in edited and restarted outside this tool),
`api-verified` no longer describes the running API. Then the next `deploy-api`
fails closed in the switch ("Existing drop-in does not match pinned verified
API") and `rollback` would target a stale pointer. Inventory shows this as
`state.api_verified_matches_running=NO` (`docs/manual-vps-deploy.md`).

`adopt --sha <sha>` repairs only the two state files, and only after proving
that `<sha>` is what actually runs. It never changes the drop-in, never runs
`systemctl daemon-reload` or `restart`, never touches workers, migrations or
`.env`.

- Without `--apply` it prints a read-only JSON plan: `api-verified`,
  `api-rollback-sha`, the drop-in content against `override(target(sha))`,
  the MainPID cwd, `/health` and `/v1/advisor/report` status, completeness of
  each involved release, the cutover markers, `blockers`, a `verdict`
  (`READY`, `BLOCKED` or `ALREADY_VERIFIED`) and the exact `would_write`.
  Run it with `sudo` so `/proc/<pid>/cwd` is readable; it still writes
  nothing.
- With `--apply` (root, the same `api-cutover.lock`) it refuses if
  `api-cutover-pending` or `api-cutover-previous` exists, then fails closed
  unless all of these hold: the adopted release is complete (`target(sha)`:
  `app/main.py`, venv metadata, executable `python` and `uvicorn`); the
  drop-in equals `override(target(sha))` byte for byte; the running MainPID's
  cwd is that backend; one `/health` 200 and one unauthenticated 401 sample
  (`healthy(…, attempts=1)`).
- Rollback pointer: the new `api-rollback-sha` is the **previous**
  `api-verified` (the last release the manager verified), but only if that
  release still passes `target()`. Otherwise it refuses unless
  `--rollback-sha <sha>` names a different complete release, which then
  becomes the pointer. The old `api-rollback-sha` is never kept by default,
  because it was the rollback for a release that is no longer running.
- If `<sha>` already equals `api-verified` it prints `API_ALREADY_VERIFIED
  <sha>` and changes nothing. On success it prints `API_RELEASE_ADOPTED <sha>
  rollback=<sha>`.

**Write order and crash safety.** `api-rollback-sha` is written first, then
`api-verified`, each with the same atomic write (temp file, fsync, rename) as
`activate`. A crash between the two leaves `api-verified` on the old SHA and
the rollback pointer on that same old SHA (or the explicit one): `deploy-api`
still refuses on the drop-in mismatch, `rollback` refuses as "already the
verified API release", and rerunning the same `adopt` command completes. The
reverse order could leave the new `api-verified` paired with the stale pointer,
which `rollback` would follow; that is why it is not used.

**The 2026-10-22 case (historical).** This deviation is resolved: PR #428
added `adopt`, and every API switch since has gone through `activate`, which
succeeds only when the drop-in matches `api-verified` and then re-pins it.
The steps below are kept as the worked example of an `adopt`; do not rerun
them with these SHAs. Inventory run 39838169618 showed the API running
`b1bca989c04a40d380396437804fd5c6af38072d` (drop-in and MainPID cwd) while
`api-verified=dd6b6f13569ce6f61eb5730ba3f57ce15e73d52b` (last verified by
`deploy-api` run 39761493599) and `api-rollback-sha=e7c6c6e74e2f00ac0231e7b81c6c5be1a9f68839`.
The procedure written for it then (as root on the VPS from the app checkout,
on `main`):

~~~bash
cd /opt/tradingcenter/app
# 1. Re-check with Deploy VPS mode=inventory (or the installed entrypoint):
#    state.api_verified_matches_running=NO and
#    UNIT tradingcenter-api.service ... release=b1bca989... cwd_match=yes
# 2. Read-only plan; expect "verdict": "READY", would_write
#    api-rollback-sha e7c6c6e7… -> dd6b6f13… and api-verified dd6b6f13… -> b1bca989….
sudo python3 deploy/api_release_switch.py adopt --sha b1bca989c04a40d380396437804fd5c6af38072d
# 3. Only if the plan is READY:
sudo python3 deploy/api_release_switch.py adopt --sha b1bca989c04a40d380396437804fd5c6af38072d --apply
#    -> API_RELEASE_ADOPTED b1bca989c04a40d380396437804fd5c6af38072d rollback=dd6b6f13569ce6f61eb5730ba3f57ce15e73d52b
# 4. Confirm with inventory: state.api_verified_matches_running=yes
~~~

If the plan reports that the drop-in does not equal the override (for example
because the hand-made drop-in has other lines), stop: do not edit the drop-in
to make `adopt` pass; that is a separate, explicitly approved change. If the
`dd6b6f13` release is incomplete, decide on a rollback target explicitly and
pass it with `--rollback-sha`. `adopt` is deliberately not a Deploy VPS mode
(that would need another sudoers entry); it is a one-off operator command.

## Testing and operations

- Focused isolated tests live in backend/tests/test_api_release_switch.py and
  backend/tests/test_api_release_adopt.py.
  They mock systemd, HTTP and process identity; they do not restart a server.
- For validation, use a separate working tree or local environment. Do not
  touch the active VPS API or run expensive historical trading workloads.
- Keep merges operator-approved and avoid repeated pushes, Actions or Vercel
  deployments. No unattended production cutover is authorized.
- A **live** forced-failure rollback drill remains unverified and requires a
  separate safe change review.
- This API deployment rollback is distinct from strategy Champion rollback.
