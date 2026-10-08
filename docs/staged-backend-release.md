# Staged backend release architecture

Read-only release planning utility: `deploy/backend_release_plan.py`.

```bash
python3 deploy/backend_release_plan.py --sha "$(git rev-parse HEAD)"
```

Today all TradingCenter systemd services use
`/opt/tradingcenter/app/backend` and the shared `.venv`.
The plan reserves immutable per-commit release directories at
`/opt/tradingcenter/releases/<40-hex-sha>`, each with its own backend
virtual environment. **It does not create these directories yet.**

## Prerequisites before activation

1. Generate and commit a fully resolved lock including transitive Python
   dependencies and hashes, for supported Python 3.12 and target architecture.
   No ad hoc `pip install --upgrade` on the active venv.
2. Build releases from exact verified main SHA into an isolated, non-active
   directory, with locked dependencies and offline/sandboxed import tests.
3. Define explicit systemd release paths and per-service cutover with shared
   workers coordinated safely. Do not infer safe restarts from filename alone.
4. Test PAPER in-flight order handling and the workers' restart lifecycle.
   No duplicate orders, no lost execution events.
5. Test rollback for the entire affected service group and define health
   gates beyond an HTTP /health response; database migrations are not rolled
   back automatically.
6. Grant tightly scoped deployment authority only after these controls pass,
   and add a separate manual GitHub workflow (not push-triggered).

## Safety

No database migration, service reload, service restart, live trading enable,
dependency install, source checkout or filesystem mutation is performed by
the initial planner. Existing GitHub Actions are unchanged.
