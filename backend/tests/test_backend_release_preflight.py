from pathlib import Path
import importlib.util

SCRIPT = Path(__file__).resolve().parents[2] / "deploy/backend_release_preflight.py"
spec = importlib.util.spec_from_file_location("backend_release_preflight", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_migration_and_dependency_changes_block():
    result = module.classify([
        "backend/postgres/migrations/076_test.sql",
        "backend/pyproject.toml",
        "backend/app/main.py",
    ])
    assert result["status"] == "BLOCKED"
    assert {b["reason"] for b in result["blockers"]} == {
        "database_migration", "dependency_change"
    }
    assert not result["migration_apply_authorized"]


def test_backend_only_requires_review():
    result = module.classify(["backend/app/main.py"])
    assert result["status"] == "REVIEW_REQUIRED"
    assert not result["auto_service_restart_authorized"]


def test_docs_only_is_no_backend_change():
    assert module.classify(["README.md"])["status"] == "NO_BACKEND_CHANGE"


def test_service_and_workflow_changes_block():
    result = module.classify([
        "deploy/systemd/tradingcenter-colony.service",
        ".github/workflows/deploy-vps.yml",
    ])
    assert result["status"] == "BLOCKED"
    assert len(result["blockers"]) == 2
