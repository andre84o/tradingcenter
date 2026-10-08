# Backend release preflight (read-only)

`deploy/backend_release_preflight.py` compares the current checked-out HEAD
with `origin/main` and emits JSON. It does not pull code, modify the Python
environment, execute SQL, restart services or modify the migrations ledger.

On the VPS:

```bash
cd /opt/tradingcenter/app
git fetch origin main
backend/.venv/bin/python deploy/backend_release_preflight.py
```

Exit codes: 0 means no backend change. 2 means blocked or needs an
operator-reviewed release. Nonzero exit is **not** permission to override.

The gate blocks pending changes to migration files, dependency manifests,
service units and deployment control plane. Ordinary backend changes are also
classified `REVIEW_REQUIRED` because all active Python workers import common
modules. An apparently small Python change can affect the colony, execution,
learning, and research workers.

This is an initial prerequisite for a later controlled release workflow.
There is **not yet** a safe full-backend mobile deployment button. Do not
enable a blanket restart of the 13 running TradingCenter services.

Required before implementing that button: a tested immutable dependency lock,
a staged environment/release switch, an explicit service impact map and health
checks, plus independently approved database migration procedures. PAPER/LIVE
flags must remain unchanged. The existing API-only deployment mode remains
separate and does not install dependencies.
