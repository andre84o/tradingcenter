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
        "tradingcenter-knowledge-daily.service",
        "tradingcenter-knowledge-daily.timer",
        "tradingcenter-knowledge-weekly.service",
        "tradingcenter-knowledge-weekly.timer",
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
