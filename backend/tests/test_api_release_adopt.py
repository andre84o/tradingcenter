"""`api_release_switch.py adopt`: re-pin api-verified to the running API.

Isolated: systemd, process identity and HTTP are faked; nothing restarts.
The default harness mirrors the 2026-10-22 VPS state: the API runs B
(b1bca989) through its drop-in while api-verified says A (dd6b6f13) and
api-rollback-sha says C (e7c6c6e7).
"""
import importlib.util
import json
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

PATH = Path(__file__).resolve().parents[2] / "deploy" / "api_release_switch.py"
SPEC = importlib.util.spec_from_file_location("api_release_switch_adopt", PATH)
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)
A = "a" * 40  # last verified (dd6b6f13)
B = "b" * 40  # actually running (b1bca989)
C = "c" * 40  # stale rollback pointer (e7c6c6e7)
D = "d" * 40  # another complete release


def make_release(root, sha):
    backend = root / "releases" / sha / "backend"
    (backend / "app").mkdir(parents=True)
    (backend / "app" / "main.py").write_text("", encoding="utf-8")
    (backend / ".venv" / "bin").mkdir(parents=True)
    (backend / ".venv" / "pyvenv.cfg").write_text("home = /usr/bin", encoding="utf-8")
    for name in ("python", "uvicorn"):
        launcher = backend / ".venv" / "bin" / name
        launcher.write_text("#!/bin/sh\n", encoding="utf-8")
        launcher.chmod(0o755)
    return backend


def snapshot(directory: Path) -> dict:
    return {p.relative_to(directory).as_posix(): p.read_bytes()
            for p in sorted(directory.rglob("*")) if p.is_file()}


@pytest.fixture
def h(tmp_path, monkeypatch):
    root = tmp_path / "opt"
    backends = {sha: make_release(root, sha) for sha in (A, B, C, D)}
    unit_dir = tmp_path / "units"
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "api-cutover.lock").write_text("", encoding="utf-8")
    dropin = module.dropin_path(unit_dir)
    dropin.parent.mkdir(parents=True)
    dropin.write_text(module.override(backends[B]), encoding="utf-8")
    (state_dir / "api-verified").write_text(A + "\n", encoding="utf-8")
    (state_dir / "api-rollback-sha").write_text(C + "\n", encoding="utf-8")
    engine = SimpleNamespace(running=backends[B], http={"/health": 200, "/v1/advisor/report": 401},
                             calls=[])
    monkeypatch.setattr(module.os, "geteuid", lambda: 0)
    monkeypatch.setattr(module.time, "sleep", lambda _: None)

    def fake_run(*args, check=True):
        engine.calls.append(args)
        if args[:3] == ("systemctl", "is-active", "--quiet"):
            return SimpleNamespace(returncode=0, stdout="")
        if args[:2] == ("systemctl", "show"):
            return SimpleNamespace(returncode=0, stdout="777\n")
        raise AssertionError(f"adopt must not run {args}")

    def fake_running():
        if engine.running is None:
            raise module.ReleaseError("API has no running MainPID")
        return engine.running

    monkeypatch.setattr(module, "run", fake_run)
    monkeypatch.setattr(module, "running_backend", fake_running)
    monkeypatch.setattr(module, "http_status", lambda path: engine.http[path])
    return SimpleNamespace(root=root, unit_dir=unit_dir, state_dir=state_dir, dropin=dropin,
                           backends=backends, engine=engine, tmp=tmp_path)


def adopt(h, sha=B, rollback_sha=None):
    return module.adopt(sha=sha, rollback_sha=rollback_sha, root=h.root,
                        unit_dir=h.unit_dir, state_dir=h.state_dir)


def plan(h, sha=B, rollback_sha=None):
    return module.adopt_plan(sha=sha, rollback_sha=rollback_sha, root=h.root,
                             unit_dir=h.unit_dir, state_dir=h.state_dir)


def assert_untouched(h, before):
    assert snapshot(h.tmp) == before
    assert not any(c[:2] in {("systemctl", "restart"), ("systemctl", "daemon-reload")}
                   for c in h.engine.calls)


def test_success_pins_running_release_and_previous_verified_as_rollback(h, capsys):
    dropin_before = h.dropin.read_bytes()
    before = snapshot(h.tmp)
    adopt(h)
    assert capsys.readouterr().out.strip() == f"API_RELEASE_ADOPTED {B} rollback={A}"
    after = snapshot(h.tmp)
    changed = {k for k in after if after[k] != before.get(k)} | (set(before) - set(after))
    assert changed == {"state/api-verified", "state/api-rollback-sha"}
    assert module.sha_from_file(h.state_dir / "api-verified") == B
    assert module.sha_from_file(h.state_dir / "api-rollback-sha") == A
    assert h.dropin.read_bytes() == dropin_before
    assert not (h.state_dir / "api-cutover-pending").exists()
    assert not (h.state_dir / "api-cutover-previous").exists()
    for call in h.engine.calls:
        assert call[:2] in {("systemctl", "is-active"), ("systemctl", "show")}, call


def test_after_adopt_the_normal_rollback_targets_the_last_verified_release(h, monkeypatch):
    adopt(h)
    # The real activate path now accepts the drop-in (no "does not match").
    restarts = []

    def fake_run(*args, check=True):
        if args[:2] == ("systemctl", "restart"):
            text = h.dropin.read_text()
            h.engine.running = Path(text.split("WorkingDirectory=", 1)[1].splitlines()[0])
            restarts.append(args)
        return SimpleNamespace(returncode=0, stdout="777\n" if args[:2] == ("systemctl", "show") else "")

    monkeypatch.setattr(module, "run", fake_run)
    module.rollback(root=h.root, unit_dir=h.unit_dir, state_dir=h.state_dir)
    assert restarts and h.engine.running == h.backends[A]
    assert module.sha_from_file(h.state_dir / "api-verified") == A
    assert module.sha_from_file(h.state_dir / "api-rollback-sha") == B


def test_writes_rollback_pointer_before_api_verified(h, monkeypatch):
    order = []
    real = module.atomic_write
    monkeypatch.setattr(module, "atomic_write",
                        lambda path, content: (order.append(path.name), real(path, content)))
    adopt(h)
    assert order == ["api-rollback-sha", "api-verified"]


def test_crash_between_writes_is_fail_closed_and_rerun_completes(h, monkeypatch, capsys):
    real = module.atomic_write

    def crash_on_verified(path, content):
        if path.name == "api-verified":
            raise OSError("power loss")
        real(path, content)

    monkeypatch.setattr(module, "atomic_write", crash_on_verified)
    with pytest.raises(OSError):
        adopt(h)
    # Intermediate state: verified still A, rollback now A. A rollback is then
    # refused as "already verified"; nothing points at the stale C any more.
    assert module.sha_from_file(h.state_dir / "api-verified") == A
    assert module.sha_from_file(h.state_dir / "api-rollback-sha") == A
    with pytest.raises(module.ReleaseError, match="already the verified"):
        module.rollback(root=h.root, unit_dir=h.unit_dir, state_dir=h.state_dir)
    monkeypatch.setattr(module, "atomic_write", real)
    adopt(h)
    assert module.sha_from_file(h.state_dir / "api-verified") == B
    assert module.sha_from_file(h.state_dir / "api-rollback-sha") == A
    assert capsys.readouterr().out.strip().endswith(f"API_RELEASE_ADOPTED {B} rollback={A}")


def test_mismatched_dropin_refuses(h):
    h.dropin.write_text(module.override(h.backends[D]), encoding="utf-8")
    before = snapshot(h.tmp)
    with pytest.raises(module.ReleaseError, match="Drop-in does not equal"):
        adopt(h)
    assert_untouched(h, before)


def test_missing_dropin_refuses(h):
    h.dropin.unlink()
    before = snapshot(h.tmp)
    with pytest.raises(module.ReleaseError, match="Drop-in does not equal"):
        adopt(h)
    assert_untouched(h, before)


def test_cwd_mismatch_refuses(h):
    h.engine.running = h.backends[A]
    before = snapshot(h.tmp)
    with pytest.raises(module.ReleaseError, match="MainPID cwd"):
        adopt(h)
    assert_untouched(h, before)


@pytest.mark.parametrize("http", [
    {"/health": 503, "/v1/advisor/report": 401},
    {"/health": 200, "/v1/advisor/report": 200},
    {"/health": 0, "/v1/advisor/report": 0},
])
def test_health_or_auth_failure_refuses(h, http):
    h.engine.http = http
    before = snapshot(h.tmp)
    with pytest.raises(module.ReleaseError, match="health/path/auth"):
        adopt(h)
    assert_untouched(h, before)


def test_incomplete_adopted_release_refuses(h):
    (h.backends[B] / ".venv" / "bin" / "uvicorn").chmod(0o644)
    before = snapshot(h.tmp)
    with pytest.raises(module.ReleaseError, match="launchers"):
        adopt(h)
    assert_untouched(h, before)


def test_incomplete_previous_release_refuses_without_explicit_rollback(h):
    (h.backends[A] / ".venv" / "bin" / "python").unlink()
    before = snapshot(h.tmp)
    with pytest.raises(module.ReleaseError, match="--rollback-sha"):
        adopt(h)
    assert_untouched(h, before)


def test_incomplete_previous_release_accepts_valid_explicit_rollback(h, capsys):
    shutil.rmtree(h.backends[A] / ".venv")
    adopt(h, rollback_sha=D)
    assert capsys.readouterr().out.strip() == f"API_RELEASE_ADOPTED {B} rollback={D}"
    assert module.sha_from_file(h.state_dir / "api-verified") == B
    assert module.sha_from_file(h.state_dir / "api-rollback-sha") == D


@pytest.mark.parametrize("bad", ["e" * 40, B, "main"])
def test_invalid_explicit_rollback_refuses(h, bad):
    shutil.rmtree(h.backends[A] / ".venv")
    before = snapshot(h.tmp)
    with pytest.raises(module.ReleaseError):
        adopt(h, rollback_sha=bad)
    assert_untouched(h, before)


@pytest.mark.parametrize("marker", ["api-cutover-pending", "api-cutover-previous"])
def test_pending_cutover_refuses(h, marker):
    (h.state_dir / marker).write_text(D + "\n", encoding="utf-8")
    before = snapshot(h.tmp)
    with pytest.raises(module.ReleaseError, match="Unresolved cutover"):
        adopt(h)
    assert_untouched(h, before)
    assert h.engine.calls == []


def test_already_verified_is_a_noop(h, capsys):
    (h.state_dir / "api-verified").write_text(B + "\n", encoding="utf-8")
    before = snapshot(h.tmp)
    adopt(h)
    assert capsys.readouterr().out.strip() == f"API_ALREADY_VERIFIED {B}"
    assert_untouched(h, before)
    assert h.engine.calls == []


def test_apply_requires_root(h, monkeypatch):
    monkeypatch.setattr(module.os, "geteuid", lambda: 1000)
    before = snapshot(h.tmp)
    with pytest.raises(module.ReleaseError, match="Root required"):
        adopt(h)
    assert_untouched(h, before)


def test_plan_reports_ready_and_writes_nothing(h, monkeypatch):
    monkeypatch.setattr(module.os, "geteuid", lambda: 1000)  # plan needs no root
    before = snapshot(h.tmp)
    result = plan(h)
    assert_untouched(h, before)
    assert result["status"] == "PLAN_ONLY" and result["mutates"] is False
    assert result["verdict"] == "READY" and result["blockers"] == []
    assert result["api_verified"] == A and result["api_rollback_sha"] == C
    assert result["dropin"]["matches_override_of_sha"] is True
    assert result["cwd_matches_sha"] is True
    assert result["http"] == {"/health": 200, "/v1/advisor/report": 401}
    assert result["cutover_markers"] == {"api-cutover-pending": False,
                                         "api-cutover-previous": False}
    assert result["releases"]["api_verified"]["complete"] is True
    assert [(w["from"], w["to"]) for w in result["would_write"]] == [(C, A), (A, B)]
    json.dumps(result)  # printable as JSON


def test_plan_lists_every_blocker_and_writes_nothing(h):
    h.dropin.write_text("[Service]\nExecStart=/elsewhere\n", encoding="utf-8")
    h.engine.running = h.backends[A]
    h.engine.http = {"/health": 500, "/v1/advisor/report": 500}
    shutil.rmtree(h.backends[A] / ".venv")
    (h.state_dir / "api-cutover-pending").write_text(D + "\n", encoding="utf-8")
    before = snapshot(h.tmp)
    result = plan(h)
    assert_untouched(h, before)
    assert result["verdict"] == "BLOCKED"
    text = " ".join(result["blockers"])
    for needle in ("cutover markers", "drop-in", "MainPID cwd", "health", "rollback target"):
        assert needle in text, needle
    assert result["releases"]["api_verified"]["complete"] is False


def test_plan_already_verified(h):
    (h.state_dir / "api-verified").write_text(B + "\n", encoding="utf-8")
    result = plan(h)
    assert result["verdict"] == "ALREADY_VERIFIED" and result["would_write"] == []


def test_cli_rejects_rollback_sha_outside_adopt(monkeypatch):
    monkeypatch.setattr(sys, "argv",
                        ["api_release_switch.py", "activate", "--sha", B, "--rollback-sha", A])
    with pytest.raises(SystemExit):
        module.main()


def test_cli_adopt_requires_sha(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["api_release_switch.py", "adopt"])
    with pytest.raises(SystemExit):
        module.main()
