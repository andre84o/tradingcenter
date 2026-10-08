"""Read-only cutover planner checks; never touches production services."""
import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "backend_release_cutover.py"
SPEC = importlib.util.spec_from_file_location("backend_release_cutover", SCRIPT)
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)
SHA = "a" * 40


def _fixture(tmp_path):
    base = tmp_path / "installation"
    units = tmp_path / "units"
    units.mkdir()
    backend = base / "releases" / SHA / "backend"
    (backend / "app").mkdir(parents=True)
    (backend / "app" / "__init__.py").write_text("")
    (backend / ".venv" / "bin").mkdir(parents=True)
    (backend / ".venv" / "pyvenv.cfg").write_text("home = /usr/bin")
    for name in ("python", "uvicorn"):
        (backend / ".venv" / "bin" / name).write_text("")
    for service in module.SERVICES:
        (units / f"{service}.service").write_text(
            f"[Service]\nWorkingDirectory={base}/app/backend\n"
        )
    return base, units


def test_planner_is_read_only_and_reports_targets(tmp_path):
    base, units = _fixture(tmp_path)
    report = module.build_plan(sha=SHA, release_base=base, unit_directory=units)
    assert report["status"] == "PLAN_ONLY"
    assert all(report["checks"].values())
    assert not report["service_restart_authorized"]
    assert not report["systemd_change_authorized"]
    assert not report["database_migration_authorized"]
    assert not report["live_trading_authorized"]
    assert report["services"]["tradingcenter-colony"]["target_exec_start"].endswith(
        "python -m app.workers.colony"
    )


def test_missing_release_fails_closed(tmp_path):
    base, units = _fixture(tmp_path)
    (base / "releases" / SHA / "backend" / ".venv" / "bin" / "python").unlink()
    report = module.build_plan(sha=SHA, release_base=base, unit_directory=units)
    assert report["status"] == "BLOCKED"


def test_changed_unit_fails_closed(tmp_path):
    base, units = _fixture(tmp_path)
    (units / "tradingcenter-colony.service").write_text(
        "[Service]\nWorkingDirectory=/unexpected/path\n"
    )
    report = module.build_plan(sha=SHA, release_base=base, unit_directory=units)
    assert report["status"] == "BLOCKED"


@pytest.mark.parametrize("sha", ["main", "../" + SHA, "A" * 40])
def test_rejects_untrusted_sha(tmp_path, sha):
    with pytest.raises(ValueError):
        module.build_plan(sha=sha, release_base=tmp_path, unit_directory=tmp_path)
