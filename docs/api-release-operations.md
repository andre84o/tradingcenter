# API-only release operations (proposed hardening)

This document describes the **feature-branch implementation** of the existing
API release manager. It has been unit-tested without systemd and is **not yet
merged into main or used for a new production cutover**. Do not run the branch
implementation against the production API until reviewed and approved.

## Preconditions

- Only tradingcenter-api.service is modified. PAPER/LIVE, Risk Guard, database
  migrations and trading workers remain unchanged.
- Stage a complete detached release at
  /opt/tradingcenter/releases/<40-character-sha>/backend, including its own
  executable Python and Uvicorn launchers and venv metadata.
- The current API must already run from the detached version recorded by
  /var/lib/tradingcenter-release/api-verified; its systemd override must match
  that exact version. Mismatches fail closed rather than adopting unknown state.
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
~~~

Activation uses a nonblocking lock and records the starting and proposed SHA
before swapping the API-only managed systemd drop-in. It checks active service
state, actual MainPID working directory, two consecutive checks with an
unchanged PID, HTTP 200 from /health, and HTTP 401 from an unauthenticated
/v1/advisor/report request. The 401 verifies the authentication boundary,
**not** the authenticated report contents.

On success, api-verified becomes the new full SHA; api-rollback-sha is set
to the former full SHA, and the pending markers are cleared. On failure the
original detached release is restored and checked. If recovery itself fails,
the previous and pending markers are deliberately preserved. The explicit
recover command handles interruptions, including one between state writes.

## Testing and operations

- Focused isolated tests live in backend/tests/test_api_release_switch.py.
  They mock systemd, HTTP and process identity; they do not restart a server.
- For validation, use a separate working tree or local environment. Do not
  touch the active VPS API or run expensive historical trading workloads.
- Keep merges operator-approved and avoid repeated pushes, Actions or Vercel
  deployments. No unattended production cutover is authorized.
- A **live** forced-failure rollback drill remains unverified and requires a
  separate safe change review.
- This API deployment rollback is distinct from strategy Champion rollback.
