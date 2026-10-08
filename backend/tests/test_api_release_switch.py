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


def test_failed_start_restores_original_unit(tmp_path, monkeypatch):
    make_release(tmp_path)
    units = tmp_path / "units"
    state = tmp_path / "state"
    monkeypatch.setattr(module.os, "geteuid", lambda: 0)
    calls = []

    def fake_run(*args, check=True):
        calls.append(args)
        if args[:3] == ("systemctl", "is-active", "--quiet"):
            # Initial check active, after stop inactive, after new start inactive.
            count = sum(c[:3] == args[:3] for c in calls)
            status = 0 if count == 1 else 3
        else:
            status = 0
        return type("Result", (), {"returncode": status})()

    monkeypatch.setattr(module, "run", fake_run)
    with pytest.raises(RuntimeError, match="failed to start"):
        module.switch(sha=SHA, root=tmp_path, unit_dir=units, state_dir=state)

    dropin = units / (module.SERVICE + ".d") / module.DROPIN
    assert not dropin.exists()
    assert calls[-2:] == [
        ("systemctl", "daemon-reload"),
        ("systemctl", "start", module.SERVICE),
    ]


def test_failed_stop_prevents_installing_override(tmp_path, monkeypatch):
    make_release(tmp_path)
    units = tmp_path / "units"
    state = tmp_path / "state"
    monkeypatch.setattr(module.os, "geteuid", lambda: 0)

    def fake_run(*args, check=True):
        if args[:3] == ("systemctl", "is-active", "--quiet"):
            return type("Result", (), {"returncode": 0})()
        return type("Result", (), {"returncode": 0})()

    monkeypatch.setattr(module, "run", fake_run)
    with pytest.raises(RuntimeError, match="failed to stop"):
        module.switch(sha=SHA, root=tmp_path, unit_dir=units, state_dir=state)
    assert not (units / (module.SERVICE + ".d") / module.DROPIN).exists()


def test_rollback_restores_original_start_target(tmp_path, monkeypatch):
    units = tmp_path / "units"
    state = tmp_path / "state"
    units.mkdir()
    state.mkdir()
    dropin = units / (module.SERVICE + ".d") / module.DROPIN
    dropin.parent.mkdir()
    dropin.write_text("temporary override")
    (state / "api-cutover-pending").write_text(SHA)
    monkeypatch.setattr(module.os, "geteuid", lambda: 0)
    calls = []

    def fake_run(*args, check=True):
        calls.append(args)
        return type("Result", (), {"returncode": 3 if args[:3] == ("systemctl", "is-active", "--quiet") and len(calls) == 2 else 0})()

    monkeypatch.setattr(module, "run", fake_run)
    module.rollback(unit_dir=units, state_dir=state)
    assert not dropin.exists()
    assert not (state / "api-cutover-pending").exists()
    assert ("systemctl", "daemon-reload") in calls
