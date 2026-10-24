"""Isolated worker release switch tests: no real systemd calls."""
import importlib.util
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

PATH = Path(__file__).resolve().parents[2] / "deploy" / "worker_release_switch.py"
SPEC = importlib.util.spec_from_file_location("worker_release_switch", PATH)
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)
A = "a" * 40
B = "b" * 40
UNIT = "tradingcenter-intelligence.service"


def make_release(tmp_path, sha):
    backend = tmp_path / "releases" / sha / "backend"
    (backend / "app").mkdir(parents=True)
    (backend / "app" / "__init__.py").write_text("", encoding="utf-8")
    (backend / ".venv" / "bin").mkdir(parents=True)
    (backend / ".venv" / "pyvenv.cfg").write_text("home = /usr/bin", encoding="utf-8")
    python = backend / ".venv" / "bin" / "python"
    python.write_text("#!/bin/sh\n", encoding="utf-8")
    python.chmod(0o755)
    return backend


def dropin_text(backend):
    return (
        "[Service]\n"
        f"WorkingDirectory={backend}\n"
        "ExecStart=\n"
        f"ExecStart={backend}/.venv/bin/python -m app.workers.intelligence\n"
    )


@pytest.fixture
def harness(tmp_path, monkeypatch):
    backend_a = make_release(tmp_path, A)
    backend_b = make_release(tmp_path, B)
    unit_dir = tmp_path / "units"
    state_dir = tmp_path / "state"
    dropin = module.dropin_path(UNIT, unit_dir)
    dropin.parent.mkdir(parents=True)
    dropin.write_text(dropin_text(backend_a), encoding="utf-8")
    # crash_loop: the new process restarts with a new PID on every check.
    engine = SimpleNamespace(running=backend_a, pid=100, failing=set(), crash_loop=set(), calls=[])
    monkeypatch.setattr(module.os, "geteuid", lambda: 0)
    monkeypatch.setattr(module.time, "sleep", lambda _: None)

    def fake_run(*args, check=True):
        engine.calls.append(args)
        if args[:3] == ("systemctl", "is-active", "--quiet"):
            return SimpleNamespace(returncode=0 if engine.running else 3, stdout="")
        if args[:2] == ("systemctl", "show"):
            if engine.running in engine.crash_loop:
                engine.pid += 1
            return SimpleNamespace(returncode=0, stdout=f"{engine.pid}\n")
        if args[:2] == ("systemctl", "restart"):
            destination = Path(dropin.read_text().split("WorkingDirectory=", 1)[1].splitlines()[0])
            engine.pid += 1
            if destination in engine.failing:
                engine.running = None
                raise subprocess.CalledProcessError(1, args)
            engine.running = destination
        return SimpleNamespace(returncode=0, stdout="")

    monkeypatch.setattr(module, "run", fake_run)
    monkeypatch.setattr(module, "running_backend", lambda _unit: engine.running)
    return SimpleNamespace(root=tmp_path, unit_dir=unit_dir, state_dir=state_dir, dropin=dropin,
                           a=backend_a, b=backend_b, engine=engine)


def switch(h, sha=B, worker="intelligence"):
    return module.switch(worker=worker, sha=sha, root=h.root, unit_dir=h.unit_dir, state_dir=h.state_dir)


def test_plan_is_read_only_and_shows_the_rollback(harness):
    before = harness.dropin.read_text()
    result = module.plan(worker="intelligence", sha=B, root=harness.root, unit_dir=harness.unit_dir)
    assert result["verdict"] == "READY" and result["mutates"] is False
    assert result["from_sha"] == A and B in result["would_write"] and A not in result["would_write"]
    assert result["rollback"] == f"activate --worker tradingcenter-intelligence --sha {A} --apply"
    assert harness.dropin.read_text() == before
    assert not any(c[:2] == ("systemctl", "restart") for c in harness.engine.calls)


def test_switch_moves_only_the_sha_and_keeps_a_backup(harness):
    switch(harness)
    assert harness.dropin.read_text() == dropin_text(harness.b)
    assert (harness.dropin.parent / f"{module.DROPIN}.bak-{A}").read_text() == dropin_text(harness.a)
    assert harness.engine.running == harness.b
    assert ("systemctl", "restart", UNIT) in harness.engine.calls


def test_switching_back_is_the_rollback(harness):
    switch(harness)
    switch(harness, sha=A)
    assert harness.dropin.read_text() == dropin_text(harness.a)
    assert harness.engine.running == harness.a


def test_failed_restart_restores_the_previous_release(harness):
    harness.engine.failing.add(harness.b)
    with pytest.raises(module.ReleaseError, match="SWITCH_FAILED_ROLLED_BACK"):
        switch(harness)
    assert harness.dropin.read_text() == dropin_text(harness.a)
    assert harness.engine.running == harness.a


def test_crash_loop_on_the_new_release_is_rolled_back(harness):
    harness.engine.crash_loop.add(harness.b)
    with pytest.raises(module.ReleaseError, match="SWITCH_FAILED_ROLLED_BACK"):
        switch(harness)
    assert harness.dropin.read_text() == dropin_text(harness.a)
    assert harness.engine.running == harness.a


def test_failed_rollback_is_reported_with_the_backup(harness):
    harness.engine.failing.update({harness.a, harness.b})
    with pytest.raises(module.ReleaseError, match="SWITCH_AND_ROLLBACK_FAILED"):
        switch(harness)
    assert (harness.dropin.parent / f"{module.DROPIN}.bak-{A}").is_file()


@pytest.mark.parametrize("worker", ["api", "tradingcenter-api", "research-orchestrator", "nginx", "../colony"])
def test_only_allow_listed_workers(harness, worker):
    with pytest.raises(module.ReleaseError, match="allow-listed"):
        switch(harness, worker=worker)


def test_refuses_an_incomplete_release(harness):
    (harness.b / ".venv" / "pyvenv.cfg").unlink()
    with pytest.raises(module.ReleaseError, match="incomplete"):
        switch(harness)
    assert harness.dropin.read_text() == dropin_text(harness.a)


def test_refuses_when_the_unit_does_not_run_its_pinned_release(harness):
    harness.engine.running = harness.b
    with pytest.raises(module.ReleaseError):
        switch(harness)
    assert harness.dropin.read_text() == dropin_text(harness.a)
    assert not any(c[:2] == ("systemctl", "restart") for c in harness.engine.calls)


def test_refuses_a_dropin_with_several_or_no_releases(harness):
    harness.dropin.write_text(dropin_text(harness.a) + f"Environment=X={harness.b}\n")
    with pytest.raises(module.ReleaseError, match="exactly one release"):
        switch(harness)
    harness.dropin.write_text("[Service]\nWorkingDirectory=/opt/tradingcenter/app/backend\n")
    with pytest.raises(module.ReleaseError, match="exactly one release"):
        switch(harness)


def test_refuses_the_same_release_and_requires_root(harness, monkeypatch):
    with pytest.raises(module.ReleaseError, match="already pinned"):
        switch(harness, sha=A)
    monkeypatch.setattr(module.os, "geteuid", lambda: 1000)
    with pytest.raises(module.ReleaseError, match="Root required"):
        switch(harness)
