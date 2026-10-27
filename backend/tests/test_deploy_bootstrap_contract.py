from collections import Counter
import subprocess
from pathlib import Path


ROOT = Path(__file__).parents[2]
MIGRATIONS = ROOT / "backend" / "postgres" / "migrations"
SYSTEMD = ROOT / "deploy" / "systemd"


def _manifest_entries() -> list[str]:
    return [
        line.strip()
        for line in (MIGRATIONS / "manifest.txt").read_text(
            encoding="utf-8"
        ).splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def test_migration_manifest_matches_every_sql_file_exactly() -> None:
    actual = sorted(
        path.name
        for path in MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")
    )
    manifest = _manifest_entries()

    assert manifest == actual
    assert len(manifest) == len(set(manifest))


def test_historical_duplicate_numbers_are_explicit_and_filename_scoped() -> None:
    manifest = _manifest_entries()
    prefixes = [name.split("_", 1)[0] for name in manifest]
    counts = Counter(prefixes)

    assert {
        prefix
        for prefix, count in counts.items()
        if count > 1
    } == {"040", "045", "068", "069"}

    runner = (
        ROOT / "deploy" / "apply-postgres-migrations.sh"
    ).read_text(encoding="utf-8")
    assert "identity=full_filename" in runner
    assert "filename text primary key" in runner
    assert "checksum drift" in runner
    assert "refusing legacy non-empty database" in runner


def test_versioned_systemd_manifest_contains_core_and_optional_runtime() -> None:
    expected = {
        "tradingcenter-api.service",
        "tradingcenter-market-data.service",
        "tradingcenter-quant.service",
        "tradingcenter-intelligence.service",
        "tradingcenter-colony.service",
        "tradingcenter-learning.service",
        "tradingcenter-research.service",
        "tradingcenter-research-runner.service",
        "tradingcenter-research-review.service",
        "tradingcenter-paper-shadow.service",
        "tradingcenter-realtime-execution.service",
        "tradingcenter-market-intel.service",
        "tradingcenter-okx-venue-observer.service",
        "tradingcenter-futures-paper.service",
        "tradingcenter-okx-candle-archive.service",
        "tradingcenter-okx-candle-archive.timer",
        "tradingcenter-equity-snapshot.service",
        "tradingcenter-equity-snapshot.timer",
        "tradingcenter-knowledge-daily.service",
        "tradingcenter-knowledge-daily.timer",
        "tradingcenter-knowledge-weekly.service",
        "tradingcenter-knowledge-weekly.timer",
        "tradingcenter-research-orchestrator.service",
        "tradingcenter-research-orchestrator.timer",
        "tradingcenter-research-orchestrator-now.service",
        "tradingcenter-research-orchestrator-now.path",
        "tradingcenter-strategy-lab-discovery.service",
        "tradingcenter-strategy-lab-discovery.timer",
        "tradingcenter-worker-watchdog.service",
        "tradingcenter-worker-watchdog.timer",
    }
    actual = {
        path.name
        for path in SYSTEMD.iterdir()
        if path.is_file()
    }

    assert expected == actual

    api = (SYSTEMD / "tradingcenter-api.service").read_text(
        encoding="utf-8"
    )
    assert "EnvironmentFile=/etc/tradingcenter/.env" in api
    assert "WorkingDirectory=/opt/tradingcenter/app/backend" in api
    assert (
        "ExecStart=/opt/tradingcenter/app/backend/.venv/bin/uvicorn "
        "app.main:app --host 127.0.0.1 --port 8100"
    ) in api


def test_bootstrap_is_env_driven_and_does_not_enable_live_authority() -> None:
    bootstrap = (
        ROOT / "deploy" / "bootstrap-vps.sh"
    ).read_text(encoding="utf-8")

    for flag in (
        "LEARNING_ENABLED",
        "RESEARCH_LEARNING_ENABLED",
        "RESEARCH_ISOLATED_RUNNER_ENABLED",
        "RESEARCH_RULE_REVIEW_ENABLED",
        "PAPER_SHADOW_ENABLED",
        "REALTIME_EXECUTION_ENABLED",
        "MARKET_INTEL_SNAPSHOT_ENABLED",
        "OKX_VENUE_OBSERVER_ENABLED",
    ):
        assert flag in bootstrap

    assert "LIVE_TRADING_ENABLED" not in bootstrap
    assert "PAPER_CHAMPION_EXECUTION_ENABLED" not in bootstrap
    assert "enable --now" in bootstrap
    assert "--apply-migrations" in bootstrap


def test_ci_uses_same_canonical_migration_runner_as_vps() -> None:
    workflow = (
        ROOT / ".github" / "workflows" / "backend-tests.yml"
    ).read_text(encoding="utf-8")

    assert "apply-postgres-migrations.sh" in workflow
    assert "for migration in postgres/migrations/*.sql" not in workflow
    assert '"deploy/**"' in workflow



def test_deploy_shell_scripts_parse_with_bash() -> None:
    for relative in (
        "deploy/apply-postgres-migrations.sh",
        "deploy/bootstrap-vps.sh",
        "deploy/tradingcenter-deploy",
    ):
        subprocess.run(
            ["bash", "-n", str(ROOT / relative)],
            check=True,
            capture_output=True,
            text=True,
        )


def test_research_orchestrator_runs_nightly_from_its_own_checkout() -> None:
    service = (SYSTEMD / "tradingcenter-research-orchestrator.service").read_text(
        encoding="utf-8"
    )
    timer = (SYSTEMD / "tradingcenter-research-orchestrator.timer").read_text(
        encoding="utf-8"
    )
    bootstrap = (ROOT / "deploy" / "bootstrap-vps.sh").read_text(encoding="utf-8")
    setup = (ROOT / "deploy" / "setup-research-orchestrator.sh").read_text(
        encoding="utf-8"
    )
    assert "Type=oneshot" in service
    assert "Environment=PYTHONPATH=/opt/tradingcenter/app/backend" in service
    assert "scripts/run_research_orchestrator.py run" in service
    assert "OnCalendar=*-*-* 03,09,15,21:00:00 Europe/Stockholm" in timer
    assert "SuccessExitStatus=75" in service
    assert "Persistent=true" in timer
    assert "RESEARCH_ORCHESTRATOR_NIGHTLY_ENABLED" in bootstrap
    # The setup pins the timer to a staged release, never to a branch.
    assert "/opt/tradingcenter/releases/$SHA/backend" in setup
    assert "Environment=PYTHONPATH=$RELEASE" in setup


def test_run_now_path_unit_starts_only_requested_jobs_from_the_release() -> None:
    service = (SYSTEMD / "tradingcenter-research-orchestrator-now.service").read_text(
        encoding="utf-8"
    )
    path = (SYSTEMD / "tradingcenter-research-orchestrator-now.path").read_text(
        encoding="utf-8"
    )
    bootstrap = (ROOT / "deploy" / "bootstrap-vps.sh").read_text(encoding="utf-8")
    setup = (ROOT / "deploy" / "setup-research-orchestrator.sh").read_text(
        encoding="utf-8"
    )
    request = "/var/lib/tradingcenter/research-orchestrator/run-now.request"
    assert f"PathExists={request}" in path
    assert "Unit=tradingcenter-research-orchestrator-now.service" in path
    assert "Type=oneshot" in service and "User=andre" in service
    assert f"ExecStartPre=/bin/rm -f {request}" in service
    assert "scripts/run_research_orchestrator.py run --requested" in service
    # Pinned to the same staged release as the nightly run.
    assert "scripts/run_research_orchestrator.py run --requested\nCONF" in setup
    assert 'systemctl enable --now "$NOW_UNIT.path"' in setup
    assert "enabled_services+=(tradingcenter-research-orchestrator-now.path)" in bootstrap


def test_deploy_api_rerun_for_verified_sha_skips_the_switch() -> None:
    entry = (ROOT / "deploy" / "tradingcenter-deploy").read_text(encoding="utf-8")
    guard = 'if [[ "$(cat "$STATE/api-verified" 2>/dev/null)" == "$SHA" ]]; then'
    assert guard in entry
    skipped, switched = entry.split(guard, 1)[1].split("else\n", 1)
    assert "api_release_switch" not in skipped and "SWITCH" not in skipped
    assert 'activate --sha "$SHA" --apply' in switched.split("fi\n", 1)[0]
    # The health checks still run after either branch.
    assert "/health" in switched.split("fi\n", 1)[1]


def test_deploy_workflow_migrate_mode_applies_one_explicit_migration() -> None:
    workflow = (ROOT / ".github" / "workflows" / "deploy-vps.yml").read_text(
        encoding="utf-8"
    )
    entry = (ROOT / "deploy" / "tradingcenter-deploy").read_text(encoding="utf-8")
    assert "          - migrate" in workflow
    assert "MIGRATION: ${{ inputs.migration }}" in workflow
    assert r'[[ "$MIGRATION" =~ ^[0-9]{3}_[a-z0-9_]+\.sql$ ]]' in workflow
    assert "environment: vps-paper" in workflow
    # Only the explicit, acknowledged ledger path; never --apply.
    assert (
        'apply-postgres-migrations.sh" --apply-explicit "$MIGRATION" '
        "--acknowledge-legacy-ledger"
    ) in entry
    assert '--apply"' not in entry and "--apply " not in entry
    assert 'grep -qxF "$MIGRATION" "$MANIFEST"' in entry
    migrate = entry.split('if [[ "$MODE" == migrate ]]; then', 1)[1].split("fi\n", 1)[0]
    assert "systemctl" not in migrate and "api_release_switch" not in migrate


def test_strategy_lab_discovery_runs_between_the_test_runs() -> None:
    timer = (SYSTEMD / "tradingcenter-strategy-lab-discovery.timer").read_text(encoding="utf-8")
    service = (SYSTEMD / "tradingcenter-strategy-lab-discovery.service").read_text(encoding="utf-8")
    tests_timer = (SYSTEMD / "tradingcenter-research-orchestrator.timer").read_text(encoding="utf-8")
    setup = (ROOT / "deploy" / "setup-research-orchestrator.sh").read_text(encoding="utf-8")
    bootstrap = (ROOT / "deploy" / "bootstrap-vps.sh").read_text(encoding="utf-8")
    # Discovery at 00/06/12/18, tests three hours later at 03/09/15/21.
    assert "OnCalendar=*-*-* 00,06,12,18:00:00 Europe/Stockholm" in timer
    assert "OnCalendar=*-*-* 03,09,15,21:00:00 Europe/Stockholm" in tests_timer
    assert "Persistent=true" in timer
    # Discovery only (no backtests), a concurrent one is a skip.
    assert "scripts/run_research_orchestrator.py discover" in service
    assert "run_research_orchestrator.py run" not in service
    assert "SuccessExitStatus=75" in service
    assert "Type=oneshot" in service
    # Installed and pinned like the other orchestrator units.
    assert 'DISCOVERY_UNIT="tradingcenter-strategy-lab-discovery"' in setup
    assert "scripts/run_research_orchestrator.py discover" in setup
    assert 'systemctl enable --now "$DISCOVERY_UNIT.timer"' in setup
    assert "enabled_services+=(tradingcenter-strategy-lab-discovery.timer)" in bootstrap
