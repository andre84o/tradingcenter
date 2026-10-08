"""Unit tests for API-only release switch; no systemctl commands run."""
import importlib.util
from pathlib import Path

import pytest

PATH = Path(__file__).resolve().parents[2] / "deploy" / "api_release_switch.py"
SPEC = importlib.util.spec_from_file_location("api_release_switch", PATH)
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)
SHA = "a" * 40


def make_release(tmp_path):
    backend = tmp_path / "releases" / SHA / "backend"
    (backend / "app").mkdir(parents=True)
    (backend / "app" / "main.py").write_text("")
    (backend / ".venv" / "bin").mkdir(parents=True)
    (backend / ".venv" / "bin" / "uvicorn").write_text("")
    return backend


def test_plan_is_nonmutating():
    result = module.commands("activate", SHA)
    assert result["status"] == "PLAN_ONLY"
    assert result["mutates"] is False
    assert result["paper_workers_untouched"] is True
    assert result["service"] == "tradingcenter-api.service"


def test_target_and_override_use_detached_release(tmp_path):
    backend = make_release(tmp_path)
    assert module.target(SHA, tmp_path) == backend
    text = module.override(backend)
    assert f"WorkingDirectory={backend}" in text
    assert "ExecStart=\\nExecStart=" in text.replace("\n", "\\n")
    assert "app.main:app --host 127.0.0.1 --port 8100" in text


@pytest.mark.parametrize("sha", ["main", "../" + SHA, "A" * 40])
def test_untrusted_ref_rejected(tmp_path, sha):
    with pytest.raises(ValueError):
        module.target(sha, tmp_path)


def test_incomplete_release_rejected(tmp_path):
    with pytest.raises(ValueError):
        module.target(SHA, tmp_path)


def test_apply_requires_root(tmp_path, monkeypatch):
    make_release(tmp_path)
    monkeypatch.setattr(module.os, "geteuid", lambda: 1000)
    with pytest.raises(RuntimeError, match="Root required"):
        module.switch(sha=SHA, root=tmp_path, unit_dir=tmp_path, state_dir=tmp_path)
