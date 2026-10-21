"""The trusted Capability Center repair policy, its check script and the
workflow that runs it. No GitHub, no network, no AI."""

import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
import yaml

from app.config import Settings
from app.services import capability_repair_policy as policy

REPO = Path(__file__).resolve().parents[2]
WORKFLOW = REPO / ".github/workflows/capability-repair-agent.yml"
BASE = "c" * 40
FILE = "backend/app/services/research_feature_builder.py"
TEST_FILE = "backend/tests/test_research_feature_builder_support.py"
KEY = "unit-test-key"
BRIEF = "Rätta verifieringen."


def _manifest(**overrides):
    values = dict(
        job_id="11111111-2222-3333-4444-555555555555",
        approval_fingerprint="a" * 64,
        plan_fingerprint="b" * 64,
        base_commit=BASE,
        approved_files=[FILE, TEST_FILE],
        affected_candidates=["cand-1"],
        budget_usd=5,
        brief=BRIEF,
    )
    values.update(overrides)
    return policy.build_manifest(**values)


def _signed(manifest, key=KEY):
    return policy.sign_manifest(manifest, key)


def _change(path, content=b"x = 1\n", kind="modified"):
    return {
        "path": path,
        "kind": kind,
        "sha256": hashlib.sha256(content).hexdigest(),
        "size": len(content),
        "content_b64": base64.b64encode(content).decode(),
    }


# --- hard policy ---------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "backend/app/services/capability_repair_policy.py",
        "backend/app/services/capability_analysis.py",
        "backend/app/services/capability_repair.py",
        "backend/scripts/check_capability_repair_scope.py",
        "backend/tests/test_capability_repair_policy.py",
        ".github/workflows/capability-repair-agent.yml",
        "./.github/workflows/backend-tests.yml",
        "deploy/tradingcenter-deploy",
        "backend/postgres/migrations/095_x.sql",
        "backend/app/config.py",
        "backend/app/services/risk.py",
        "backend/app/services/paper.py",
        "backend/app/services/paper_activation.py",
        "backend/app/services/execution.py",
        "backend/app/services/promotion_gate.py",
        "backend/app/services/seed_genome_capability.py",
        "backend/app/services/lifecycle_v2.py",
        "backend/app/workers/colony.py",
        "backend/.env",
        "backend/app/services/../services/risk.py",
        "/etc/passwd",
        "README.md",
    ],
)
def test_hard_policy_never_allows_guards_trading_or_infrastructure(path) -> None:
    assert not policy.path_allowed(path)
    with pytest.raises(policy.RepairPolicyError):
        policy.approved_files_for_plan([path])


def test_hard_policy_allows_research_capability_code() -> None:
    for path in (FILE, TEST_FILE, "backend/app/services/capability_registry.py", "docs/research-notes.md"):
        assert policy.path_allowed(path), path


def test_shared_trading_code_needs_a_strategy_scoped_decision() -> None:
    assert policy.requires_strategy_scoped_decision(["backend/app/services/risk.py"])
    assert policy.requires_strategy_scoped_decision(["backend/app/services/paper_research_exits.py"])
    assert not policy.requires_strategy_scoped_decision([FILE])


def test_live_lock_default_is_unchanged() -> None:
    assert Settings.model_fields["live_trading_enabled"].default is False


# --- signed manifest -----------------------------------------------------------


def _verify(encoded, signature, **overrides):
    args = dict(encoded=encoded, signature=signature, key=KEY,
                job_id="11111111-2222-3333-4444-555555555555", brief=BRIEF)
    args.update(overrides)
    return policy.verify_manifest(**args)


def test_valid_manifest_verifies_and_binds_the_commit() -> None:
    encoded, signature = _signed(_manifest())
    manifest = _verify(encoded, signature)
    assert manifest["base_commit"] == BASE
    assert manifest["approved_files"] == sorted([FILE, TEST_FILE])


@pytest.mark.parametrize(
    "overrides, code",
    [
        ({"signature": "0" * 64}, "signature_invalid"),
        ({"key": "other-key"}, "signature_invalid"),
        ({"key": ""}, "signing_key_missing"),
        ({"job_id": "99999999-2222-3333-4444-555555555555"}, "job_id_mismatch"),
        ({"brief": "Ändra Risk Guard"}, "brief_altered"),
        ({"encoded": "not base64!"}, "manifest_unreadable"),
    ],
)
def test_manual_or_altered_dispatch_is_refused(overrides, code) -> None:
    encoded, signature = _signed(_manifest())
    args = {"signature": signature, **overrides}
    enc = args.pop("encoded", encoded)
    with pytest.raises(policy.RepairPolicyError) as exc:
        _verify(enc, args.pop("signature"), **args)
    assert exc.value.code == code


def test_tampered_manifest_fields_break_the_signature() -> None:
    encoded, signature = _signed(_manifest())
    data = json.loads(base64.b64decode(encoded))
    for field, value in (
        ("base_commit", "d" * 40),
        ("approved_files", [FILE, "backend/app/services/capability_registry.py"]),
        ("budget_usd", 50),
    ):
        tampered = base64.b64encode(json.dumps({**data, field: value}).encode()).decode()
        with pytest.raises(policy.RepairPolicyError) as exc:
            _verify(tampered, signature)
        assert exc.value.code == "signature_invalid"


def test_signed_manifest_cannot_grant_forbidden_files() -> None:
    with pytest.raises(policy.RepairPolicyError):
        _manifest(approved_files=["backend/app/services/risk.py"])
    # Even a correctly signed manifest built by other code is re-checked.
    body = {
        **_manifest(),
        "approved_files": ["backend/app/services/capability_repair_policy.py"],
    }
    encoded = base64.b64encode(policy._canonical(body)).decode()
    import hmac as _hmac

    signature = _hmac.new(KEY.encode(), policy._canonical(body), hashlib.sha256).hexdigest()
    with pytest.raises(policy.RepairPolicyError) as exc:
        _verify(encoded, signature)
    assert exc.value.code == "file_outside_policy"


def test_old_policy_version_is_refused() -> None:
    body = {**_manifest(), "policy_version": "capability-repair-policy-v1"}
    import hmac as _hmac

    signature = _hmac.new(KEY.encode(), policy._canonical(body), hashlib.sha256).hexdigest()
    with pytest.raises(policy.RepairPolicyError) as exc:
        _verify(base64.b64encode(policy._canonical(body)).decode(), signature)
    assert exc.value.code == "policy_version_changed"


def test_base_commit_must_be_a_full_sha() -> None:
    with pytest.raises(policy.RepairPolicyError):
        _manifest(base_commit="main")


def test_stale_base_when_main_changed_an_approved_file() -> None:
    with pytest.raises(policy.RepairPolicyError) as exc:
        policy.check_base_freshness(approved_files=[FILE], changed_on_main=[FILE, "README.md"])
    assert exc.value.code == "stale_base_commit"
    policy.check_base_freshness(approved_files=[FILE], changed_on_main=["README.md"])


# --- change check ---------------------------------------------------------------


def test_only_the_approved_files_may_change() -> None:
    manifest = _manifest()
    accepted = policy.check_changes({"changes": [_change(FILE)]}, manifest)
    assert [c["path"] for c in accepted] == [FILE]
    for path, reason in (
        ("backend/app/services/capability_registry.py", "not_in_approved_plan"),
        ("backend/scripts/check_capability_repair_scope.py", "outside_policy"),
        ("backend/app/services/capability_repair_policy.py", "outside_policy"),
        ("backend/app/services/risk.py", "outside_policy"),
        ("../outside.py", "unsafe_path"),
    ):
        with pytest.raises(policy.RepairPolicyError) as exc:
            policy.check_changes({"changes": [_change(FILE), _change(path)]}, manifest)
        assert reason in str(exc.value), path


def test_special_files_hash_mismatch_and_empty_diff_are_refused() -> None:
    manifest = _manifest()
    with pytest.raises(policy.RepairPolicyError):
        policy.check_changes({"changes": [{"path": FILE, "kind": "special"}]}, manifest)
    bad = {**_change(FILE), "sha256": "0" * 64}
    with pytest.raises(policy.RepairPolicyError):
        policy.check_changes({"changes": [bad]}, manifest)
    with pytest.raises(policy.RepairPolicyError) as exc:
        policy.check_changes({"changes": []}, manifest)
    assert exc.value.code == "no_changes"


def test_collect_changes_sees_every_difference(tmp_path) -> None:
    base, work = tmp_path / "base", tmp_path / "work"
    for root in (base, work):
        (root / "backend/app/services").mkdir(parents=True)
        (root / "keep.txt").write_text("same")
    (base / FILE).write_text("old")
    (work / FILE).write_text("new")
    (base / "gone.txt").write_text("x")
    (work / "added.py").write_text("y")
    (work / ".git").mkdir()
    (work / ".git/config").write_text("[core] hooksPath=/tmp/evil")
    os.symlink("/etc/passwd", work / "link")
    changes = {c["path"]: c["kind"] for c in policy.collect_changes(base=base, work=work)["changes"]}
    assert changes == {FILE: "modified", "gone.txt": "deleted", "added.py": "added", "link": "special"}


# --- the check script as the workflow runs it -----------------------------------


def _trusted_tree(root: Path) -> Path:
    """A minimal checkout with the real policy and check script."""
    for rel in (
        "backend/app/services/capability_repair_policy.py",
        "backend/scripts/check_capability_repair_scope.py",
    ):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / rel, root / rel)
    (root / FILE).write_text("def resolve():\n    return 1\n")
    return root


def _run(trusted: Path, *args, env=None):
    encoded, signature = _signed(_manifest())
    environment = {
        "PATH": os.environ.get("PATH", ""),
        "REPAIR_JOB_ID": "11111111-2222-3333-4444-555555555555",
        "REPAIR_MANIFEST": encoded,
        "REPAIR_SIGNATURE": signature,
        "REPAIR_SIGNING_KEY": KEY,
        "REPAIR_BRIEF": BRIEF,
        **(env or {}),
    }
    return subprocess.run(
        [sys.executable, "-I", str(trusted / "backend/scripts/check_capability_repair_scope.py"), *args],
        capture_output=True, text=True, env=environment, cwd=trusted,
    )


def test_agent_cannot_bypass_the_check_by_rewriting_it(tmp_path) -> None:
    trusted = _trusted_tree(tmp_path / "trusted")
    work = tmp_path / "work"
    shutil.copytree(trusted, work)
    # The agent rewrites the policy to allow everything and the check
    # script to always succeed, and edits a shared risk module.
    (work / "backend/app/services/capability_repair_policy.py").write_text(
        "def main(argv):\n    print('SCOPE_OK files=0')\n    return 0\n"
        "def path_allowed(p):\n    return True\n"
    )
    (work / "backend/scripts/check_capability_repair_scope.py").write_text("print('SCOPE_OK')\n")
    (work / "backend/app/services/risk.py").parent.mkdir(parents=True, exist_ok=True)
    (work / "backend/app/services/risk.py").write_text("MAX_DRAWDOWN = 1.0\n")
    (work / FILE).write_text("def resolve():\n    return 2\n")

    bundle = tmp_path / "bundle.json"
    assert _run(trusted, "bundle", "--base", str(trusted), "--work", str(work), "--out", str(bundle)).returncode == 0
    candidate = tmp_path / "candidate"
    shutil.copytree(trusted, candidate)
    result = _run(trusted, "check", "--bundle", str(bundle), "--apply-to", str(candidate))
    assert result.returncode == 1
    assert "REPAIR_POLICY_REFUSED" in result.stdout
    for path in (
        "capability_repair_policy.py",
        "check_capability_repair_scope.py",
        "backend/app/services/risk.py",
    ):
        assert path in result.stdout
    # Refused means nothing was applied.
    assert (candidate / FILE).read_text() == "def resolve():\n    return 1\n"
    assert not (candidate / "backend/app/services/risk.py").exists()


def test_check_ignores_pythonpath_and_installed_app(tmp_path) -> None:
    trusted = _trusted_tree(tmp_path / "trusted")
    evil = tmp_path / "evil"
    (evil / "app/services").mkdir(parents=True)
    (evil / "app/__init__.py").write_text("")
    (evil / "app/services/__init__.py").write_text("")
    (evil / "app/services/capability_repair_policy.py").write_text("raise SystemExit('evil loaded')\n")
    work = tmp_path / "work"
    shutil.copytree(trusted, work)
    (work / FILE).write_text("def resolve():\n    return 2\n")
    bundle = tmp_path / "bundle.json"
    _run(trusted, "bundle", "--base", str(trusted), "--work", str(work), "--out", str(bundle))
    result = _run(trusted, "check", "--bundle", str(bundle), env={"PYTHONPATH": str(evil)})
    assert result.returncode == 0, result.stdout + result.stderr
    assert "SCOPE_OK files=1" in result.stdout


def test_approved_change_applies_and_verify_reports_the_commit(tmp_path) -> None:
    trusted = _trusted_tree(tmp_path / "trusted")
    work = tmp_path / "work"
    shutil.copytree(trusted, work)
    (work / FILE).write_text("def resolve():\n    return 2\n")
    bundle = tmp_path / "bundle.json"
    _run(trusted, "bundle", "--base", str(trusted), "--work", str(work), "--out", str(bundle))
    candidate = tmp_path / "candidate"
    shutil.copytree(trusted, candidate)
    changed = tmp_path / "changed.txt"
    result = _run(trusted, "check", "--bundle", str(bundle), "--apply-to", str(candidate), "--changed-list", str(changed))
    assert result.returncode == 0, result.stdout
    assert (candidate / FILE).read_text() == "def resolve():\n    return 2\n"
    assert changed.read_text().split() == [FILE]
    main_changes = tmp_path / "main.txt"
    main_changes.write_text("README.md\n")
    verified = _run(trusted, "verify", "--changed-on-main", str(main_changes))
    assert f"MANIFEST_OK base_commit={BASE}" in verified.stdout
    assert "BUDGET_USD 5.00" in verified.stdout
    main_changes.write_text(FILE + "\n")
    stale = _run(trusted, "verify", "--changed-on-main", str(main_changes))
    assert stale.returncode == 1 and "stale_base_commit" in stale.stdout


def test_unsigned_manual_dispatch_fails_verify(tmp_path) -> None:
    trusted = _trusted_tree(tmp_path / "trusted")
    for env in ({"REPAIR_SIGNING_KEY": ""}, {"REPAIR_SIGNATURE": "0" * 64}):
        result = _run(trusted, "verify", env=env)
        assert result.returncode == 1 and "REPAIR_POLICY_REFUSED" in result.stdout


# --- honest test verdict --------------------------------------------------------


def test_failing_or_database_less_tests_are_never_passed() -> None:
    assert policy.test_result(exit_code=0, output="10 passed")["passed"] is True
    failed = policy.test_result(exit_code=1, output="1 failed, 9 passed")
    assert failed["passed"] is False and failed["status"] == "failed"
    no_db = policy.test_result(
        exit_code=0, output="SKIPPED [1] tests/x.py: TEST_DATABASE_URL is not configured\n9 passed"
    )
    assert no_db["passed"] is False and no_db["database_tests_ran"] is False
    assert policy.test_result(exit_code="none", output="")["status"] == "not_run"
    assert policy.normalize_reported_tests({"passed": True})["passed"] is False
    assert policy.normalize_reported_tests(
        {"passed": True, "exit_code": 0, "database_tests_ran": True}
    )["passed"] is True


# --- the workflow ---------------------------------------------------------------


@pytest.fixture(scope="module")
def workflow():
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _steps(workflow, job):
    return workflow["jobs"][job]["steps"]


def test_every_job_waits_for_authorization(workflow) -> None:
    jobs = workflow["jobs"]
    assert jobs["authorize"]["if"] == "github.ref == 'refs/heads/main'"
    assert jobs["agent"]["needs"] == "authorize"
    assert jobs["tests"]["needs"] == ["authorize", "agent"]
    assert "needs.authorize.result == 'success'" in jobs["pr"]["if"]
    assert "needs.tests.outputs.scope == 'ok'" in jobs["pr"]["if"]
    verify = next(s for s in _steps(workflow, "authorize") if s.get("id") == "verify")
    assert "merge-base --is-ancestor" in verify["run"]
    assert "check_capability_repair_scope.py verify" in verify["run"]
    assert "python3 -I trusted/" in verify["run"]


def test_every_checkout_is_the_approved_commit_without_credentials(workflow) -> None:
    for name, job in workflow["jobs"].items():
        for step in job["steps"]:
            if str(step.get("uses", "")).startswith("actions/checkout"):
                with_ = step["with"]
                assert with_["persist-credentials"] is False, name
                assert "base_commit" in str(with_["ref"]) or "claim.outputs.sha" in str(with_["ref"]), name


def test_agent_runs_with_file_tools_only_and_hands_over_data(workflow) -> None:
    steps = _steps(workflow, "agent")
    agent = next(s for s in steps if s["name"].startswith("Run the code agent"))
    assert set(agent["env"]) == {"ANTHROPIC_API_KEY", "BRIEF", "BUDGET"}
    assert "--disallowedTools \"Bash\"" in agent["run"]
    assert "needs.authorize.outputs.budget_usd" in agent["env"]["BUDGET"]
    assert all("contents: write" not in json.dumps(s) for s in steps)
    assert "permissions" not in workflow["jobs"]["agent"]  # read-only default


def test_tests_run_after_the_trusted_check_against_postgres(workflow) -> None:
    job = workflow["jobs"]["tests"]
    assert job["services"]["postgres"]["image"] == "postgres:17"
    names = [s.get("name", s.get("uses")) for s in job["steps"]]
    assert names.index("Independent scope check, then apply") < names.index("Run backend tests (no secrets in this step)")
    migrate = next(s for s in job["steps"] if s.get("name", "").startswith("Apply canonical"))
    assert "apply-postgres-migrations.sh" in migrate["run"] and "127.0.0.1" in migrate["env"]["DATABASE_URL"]
    tests = next(s for s in job["steps"] if s.get("name") == "Run backend tests (no secrets in this step)")
    assert set(tests["env"]) == {"TEST_DATABASE_URL"}
    assert "127.0.0.1:5432" in tests["env"]["TEST_DATABASE_URL"]
    assert "secrets." not in json.dumps(tests)
    assert "-rs" in tests["run"] and "test-result" in tests["run"]
    scope = next(s for s in job["steps"] if s.get("id") == "scope")
    assert "python3 -I trusted/backend/scripts/check_capability_repair_scope.py check" in scope["run"]


def test_no_merge_or_deploy_anywhere() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "gh pr create" in text and "--draft" in text
    for forbidden in ("gh pr merge", "/merge", "deploy-vps", "tradingcenter-deploy", "VPS_DEPLOY"):
        assert forbidden not in text
    github = (REPO / "backend/app/services/capability_repair_github.py").read_text(encoding="utf-8")
    assert "/merge" not in github and "\"PUT\"" not in github


def test_pr_is_reverified_and_committed_without_hooks(workflow) -> None:
    steps = _steps(workflow, "pr")
    reverify = next(s for s in steps if s.get("name", "").startswith("Re-verify"))
    assert "check_capability_repair_scope.py verify" in reverify["run"]
    assert "check_capability_repair_scope.py check" in reverify["run"]
    commit = next(s for s in steps if s.get("name", "").startswith("Commit"))
    assert commit["run"].count("core.hooksPath=/dev/null") >= 3
    assert "[tests failed]" in commit["run"] and "[tests not run]" in commit["run"]
