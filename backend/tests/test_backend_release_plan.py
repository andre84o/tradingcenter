import importlib.util
from pathlib import Path
import pytest

PATH = Path(__file__).resolve().parents[2] / "deploy" / "backend_release_plan.py"
SPEC = importlib.util.spec_from_file_location("backend_release_plan", PATH)
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)

SHA = "a" * 40

def test_planned_release_does_not_authorize_mutation():
    data = module.plan(SHA, {"tradingcenter-api": "WorkingDirectory=/opt/tradingcenter/app/backend"})
    assert data["status"] == "PLAN_ONLY"
    assert data["service_restart_authorized"] is False
    assert data["pip_install_authorized"] is False
    assert data["migration_apply_authorized"] is False
    assert data["release_root"].endswith(SHA)

def test_sha_validation():
    with pytest.raises(ValueError):
        module.plan("main", {})
    with pytest.raises(ValueError):
        module.plan("../" + SHA, {})
