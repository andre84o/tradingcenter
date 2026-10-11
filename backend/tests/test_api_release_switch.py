"""Isolated API release state-machine tests: no real systemd/HTTP calls."""
import importlib.util
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

PATH = Path(__file__).resolve().parents[2] / "deploy" / "api_release_switch.py"
SPEC = importlib.util.spec_from_file_location("api_release_switch", PATH)
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)
A = "a" * 40
B = "b" * 40
C = "c" * 40


def make_release(tmp_path, sha):
    backend = tmp_path / "releases" / sha / "backend"
    (backend / "app").mkdir(parents=True)
    (backend / "app" / "main.py").write_text("", encoding="utf-8")
    (backend / ".venv" / "bin").mkdir(parents=True)
    (backend / ".venv" / "pyvenv.cfg").write_text("home = /usr/bin", encoding="utf-8")
    for name in ("python", "uvicorn"):
        f = backend / ".venv" / "bin" / name
        f.write_text("#!/bin/sh\n", encoding="utf-8")
        f.chmod(0o755)
    return backend


@pytest.fixture
def harness(tmp_path, monkeypatch):
    backend_a = make_release(tmp_path, A)
    backend_b = make_release(tmp_path, B)
    backend_c = make_release(tmp_path, C)
    unit_dir = tmp_path / "units"
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    dropin = module.dropin_path(unit_dir)
    dropin.parent.mkdir(parents=True)
    dropin.write_text(module.override(backend_a), encoding="utf-8")
    (state_dir / "api-verified").write_text(A + "\n", encoding="utf-8")
    (state_dir / "api-rollback-sha").write_text(C + "\n", encoding="utf-8")
    engine = SimpleNamespace(running=backend_a, failing_restarts=set(), unhealthy=set(), calls=[])
    monkeypatch.setattr(module.os, "geteuid", lambda: 0)
    monkeypatch.setattr(module.time, "sleep", lambda _: None)

    def fake_run(*args, check=True):
        engine.calls.append(args)
        if args[:3] == ("systemctl", "is-active", "--quiet"):
            return SimpleNamespace(returncode=0 if engine.running else 3, stdout="")
        if args[:2] == ("systemctl", "show"):
            return SimpleNamespace(returncode=0, stdout="777\n")
        if args[:2] == ("systemctl", "restart"):
            destination = dropin.read_text().split("WorkingDirectory=", 1)[1].splitlines()[0]
            if Path(destination) in engine.failing_restarts:
                engine.running = None
                if check:
                    raise subprocess.CalledProcessError(1, args)
                return SimpleNamespace(returncode=1, stdout="")
            engine.running = Path(destination)
        return SimpleNamespace(returncode=0, stdout="")

    def fake_http(_path):
        return (0 if engine.running in engine.unhealthy else
                200 if _path == "/health" else 401)

    monkeypatch.setattr(module, "run", fake_run)
    monkeypatch.setattr(module, "running_backend", lambda: engine.running)
    monkeypatch.setattr(module, "http_status", fake_http)
    return SimpleNamespace(root=tmp_path, unit_dir=unit_dir, state_dir=state_dir,
                           dropin=dropin, a=backend_a, b=backend_b, c=backend_c,
                           engine=engine)


def switch(h, sha=B):
    return module.switch(sha=sha, root=h.root, unit_dir=h.unit_dir, state_dir=h.state_dir)


def test_plan_is_nonmutating():
    result = module.commands("activate", B)
    assert result["status"] == "PLAN_ONLY"
    assert result["mutates"] is False
    assert result["paper_workers_untouched"] is True


def test_override_is_detached_release_only(harness):
    h = harness
    assert module.target(A, h.root) == h.a
    assert f"WorkingDirectory={h.a}" in module.override(h.a)
    assert "ExecStart=\nExecStart=" in module.override(h.a)


@pytest.mark.parametrize("sha", ["main", "../" + A, "A" * 40])
def test_untrusted_ref_rejected(tmp_path, sha):
    with pytest.raises(ValueError):
        module.target(sha, tmp_path)


def test_incomplete_release_rejected(tmp_path):
    with pytest.raises(module.ReleaseError, match="incomplete"):
        module.target(A, tmp_path)


def test_apply_requires_root(harness, monkeypatch):
    h = harness
    monkeypatch.setattr(module.os, "geteuid", lambda: 1000)
    with pytest.raises(module.ReleaseError, match="Root required"):
        switch(h)
    assert not (h.state_dir / "api-cutover-pending").exists()


def test_successful_cutover_atomically_verifies_and_pins_previous(harness):
    h = harness
    switch(h)
    assert h.engine.running == h.b
    assert h.dropin.read_text() == module.override(h.b)
    assert module.sha_from_file(h.state_dir / "api-verified") == B
    assert module.sha_from_file(h.state_dir / "api-rollback-sha") == A
    assert not (h.state_dir / "api-cutover-pending").exists()
    assert not (h.state_dir / "api-cutover-previous").exists()


def test_sequential_release_with_existing_dropin(harness):
    h = harness
    switch(h)
    switch(h, C)
    assert module.sha_from_file(h.state_dir / "api-verified") == C
    assert module.sha_from_file(h.state_dir / "api-rollback-sha") == B
    assert h.engine.running == h.c


def test_manual_rollback_targets_pinned_previous_not_mutable_app(harness):
    h = harness
    switch(h)
    module.rollback(root=h.root, unit_dir=h.unit_dir, state_dir=h.state_dir)
    assert h.dropin.read_text() == module.override(h.a)
    assert h.engine.running == h.a
    assert module.sha_from_file(h.state_dir / "api-verified") == A
    assert module.sha_from_file(h.state_dir / "api-rollback-sha") == B


def test_failed_start_restores_previous_release(harness):
    h = harness
    h.engine.failing_restarts.add(h.b)
    with pytest.raises(module.ReleaseError, match="CUTOVER_FAILED_ROLLED_BACK"):
        switch(h)
    assert h.engine.running == h.a
    assert h.dropin.read_text() == module.override(h.a)
    assert module.sha_from_file(h.state_dir / "api-verified") == A
    assert not (h.state_dir / "api-cutover-pending").exists()
    assert module.sha_from_file(h.state_dir / "api-rollback-sha") == C


def test_failed_health_restores_previous_release(harness):
    h = harness
    h.engine.unhealthy.add(h.b)
    with pytest.raises(module.ReleaseError, match="CUTOVER_FAILED_ROLLED_BACK"):
        switch(h)
    assert h.engine.running == h.a
    assert h.dropin.read_text() == module.override(h.a)
    assert module.sha_from_file(h.state_dir / "api-verified") == A
    assert module.sha_from_file(h.state_dir / "api-rollback-sha") == C


def test_failed_rollback_retains_pending_and_recoverable_state(harness):
    h = harness
    h.engine.failing_restarts.update({h.a, h.b})
    with pytest.raises(module.ReleaseError, match="CUTOVER_AND_ROLLBACK_FAILED"):
        switch(h)
    assert h.dropin.read_text() == module.override(h.a)
    assert module.sha_from_file(h.state_dir / "api-verified") == A
    assert module.sha_from_file(h.state_dir / "api-cutover-pending") == B
    assert module.previous_snapshot(h.state_dir / "api-cutover-previous") == (A, C)
    with pytest.raises(module.ReleaseError, match="Unresolved cutover"):
        switch(h, C)
    h.engine.failing_restarts.clear()
    module.recover(root=h.root, unit_dir=h.unit_dir, state_dir=h.state_dir)
    assert h.engine.running == h.a
    assert not (h.state_dir / "api-cutover-pending").exists()
    assert module.sha_from_file(h.state_dir / "api-rollback-sha") == C


def test_recover_after_interrupted_cutover(harness):
    h = harness
    (h.state_dir / "api-cutover-pending").write_text(B)
    (h.state_dir / "api-cutover-previous").write_text(A + "\n" + C + "\n")
    h.dropin.write_text(module.override(h.b))
    h.engine.running = h.b
    module.recover(root=h.root, unit_dir=h.unit_dir, state_dir=h.state_dir)
    assert h.engine.running == h.a
    assert module.sha_from_file(h.state_dir / "api-verified") == A
    assert not (h.state_dir / "api-cutover-pending").exists()


def test_fail_closed_on_foreign_dropin(harness):
    h = harness
    h.dropin.write_text("[Service]\nExecStart=/something/unrelated\n")
    with pytest.raises(module.ReleaseError, match="does not match pinned"):
        switch(h)
    assert h.engine.calls == []


def test_wrong_running_release_does_not_cutover(harness):
    h = harness
    h.engine.running = h.c
    with pytest.raises(module.ReleaseError, match="health/path/auth"):
        switch(h)
    assert module.sha_from_file(h.state_dir / "api-verified") == A
    assert not (h.state_dir / "api-cutover-pending").exists()


def test_duplicate_activation_does_not_restart(harness):
    h = harness
    with pytest.raises(module.ReleaseError, match="already"):
        switch(h, A)
    assert h.engine.calls == []


def test_recover_requires_both_pending_markers(harness):
    h = harness
    (h.state_dir / "api-cutover-pending").write_text(B)
    with pytest.raises(module.ReleaseError, match="No pinned previous"):
        module.recover(root=h.root, unit_dir=h.unit_dir, state_dir=h.state_dir)


def test_recover_incomplete_preparation_state(harness):
    h = harness
    (h.state_dir / "api-cutover-previous").write_text(A + "\n" + C + "\n")
    module.recover(root=h.root, unit_dir=h.unit_dir, state_dir=h.state_dir)
    assert h.engine.running == h.a
    assert not (h.state_dir / "api-cutover-previous").exists()


def test_recover_late_interruption_restores_original_rollback_pointer(harness):
    h = harness
    (h.state_dir / "api-cutover-pending").write_text(B + "\n")
    (h.state_dir / "api-cutover-previous").write_text(A + "\n" + C + "\n")
    h.dropin.write_text(module.override(h.b))
    h.engine.running = h.b
    (h.state_dir / "api-verified").write_text(B + "\n")
    (h.state_dir / "api-rollback-sha").write_text(A + "\n")
    module.recover(root=h.root, unit_dir=h.unit_dir, state_dir=h.state_dir)
    assert h.engine.running == h.a
    assert module.sha_from_file(h.state_dir / "api-verified") == A
    assert module.sha_from_file(h.state_dir / "api-rollback-sha") == C


def test_recover_no_original_rollback_pointer_does_not_invent_one(harness):
    h = harness
    (h.state_dir / "api-rollback-sha").unlink()
    (h.state_dir / "api-cutover-pending").write_text(B + "\n")
    (h.state_dir / "api-cutover-previous").write_text(A + "\nNONE\n")
    h.dropin.write_text(module.override(h.b))
    h.engine.running = h.b
    (h.state_dir / "api-rollback-sha").write_text(A + "\n")
    module.recover(root=h.root, unit_dir=h.unit_dir, state_dir=h.state_dir)
    assert h.engine.running == h.a
    assert module.sha_from_file(h.state_dir / "api-verified") == A
    assert not (h.state_dir / "api-rollback-sha").exists()


@pytest.mark.parametrize("contents", ["", "notasha\nNONE\n", A + "\ninvalid\n", A + "\n"])
def test_recovery_snapshot_rejects_corruption(harness, contents):
    h = harness
    path = h.state_dir / "api-cutover-previous"
    path.write_text(contents)
    with pytest.raises(module.ReleaseError, match="Invalid"):
        module.previous_snapshot(path)
