"""Trusted policy of the Capability Center AI code repair.

This module is the single source of the rules that decide what an AI repair
may change, and it is the code the ``capability-repair-agent`` workflow runs
as its independent check. It is deliberately standard-library only and
imports nothing from ``app``: the workflow loads it by file path with
``python -I`` from a fresh checkout of the approved commit, on a runner the
agent never ran on, so nothing the agent wrote can change the check.

Two layers:

- **Hard policy** (this file, never part of a plan): the paths an AI repair
  may ever touch (``REPAIR_ALLOWED_PATHS``) and the paths it never touches
  (``REPAIR_FORBIDDEN_PATHS``, deny wins). The forbidden list covers the
  repair machinery itself, CI, deploy, migrations, configuration, the AI
  roles, workers and every shared trading/risk/PAPER/LIVE module, so an
  approval can never widen the agent's own permissions or weaken a global
  guard.
- **Per-job grant** (the approved plan): the exact files one repair may
  change, chosen from the hard policy at approval time, bound together with
  the base commit, the affected strategy candidates, the budget and the
  operator into the approval fingerprint and signed (HMAC) before dispatch.
  The workflow refuses an unsigned or altered manifest, a manifest for
  another commit, a commit that is not on main, a stale base (approved files
  changed on main since approval) and any change outside the granted files.
- **One run per dispatch** (policy v3): every dispatch signs a fresh
  ``dispatch_nonce`` and ``issued_at``; the backend stores the manifest's
  SHA-256 and authorizes exactly one workflow run for it (GitHub OIDC,
  ``capability_repair_oidc.py``), and only while the job is still active. A
  signature alone, however valid, never starts a repair: an old manifest
  from the run inputs cannot be replayed (``decide_run_authorization`` in
  ``capability_repair.py``).

Strategy-specific behaviour (a strategy's own risk profile, stops, exits,
entry rules or a new indicator for one candidate) lives in data that is
already per strategy: the candidate's ``research_rule_spec_v1`` and feature
specs, the agent genome (``max_position_pct``, ``risk_per_trade_pct``,
exit policy) and strategy versions. Those are changed through the existing
Research → Challenger → Promotion Gate flow with its own approval, never by
this code agent; a plan that needs a shared trading module is refused here
and handed to a person (``requires_strategy_scoped_decision``).
"""

from __future__ import annotations

import base64
from fnmatch import fnmatchcase
import hashlib
import hmac
import json
import os
import time
from pathlib import Path, PurePosixPath
from typing import Any


POLICY_VERSION = "capability-repair-policy-v3"

# Paths an AI repair may ever change. A job may change only the subset its
# approved plan names.
REPAIR_ALLOWED_PATHS = (
    "backend/app/services/capability_registry.py",
    "backend/app/services/capability_requirements.py",
    "backend/app/services/capability_operationalization.py",
    "backend/app/services/capability_feature_generator.py",
    "backend/app/services/research_feature_builder.py",
    "backend/app/services/research_schema_reextraction.py",
    "backend/tests/test_capability_registry.py",
    "backend/tests/test_capability_requirements.py",
    "backend/tests/test_capability_operationalization.py",
    "backend/tests/test_capability_feature_generator.py",
    "backend/tests/test_research_feature_builder*.py",
    "docs/*.md",
)

# Shared modules whose change would alter the trading, risk, PAPER or LIVE
# behaviour, or the evaluation and validation, of every strategy at once. A
# plan that needs one is refused for the agent and handed to a person
# (``requires_strategy_scoped_decision``); a change for one strategy belongs
# in that strategy's own rule spec, feature specs or genome.
SHARED_TRADING_PATHS = (
    "backend/app/services/*risk*",
    "backend/app/services/*paper*",
    "backend/app/services/*live*",
    "backend/app/services/*execution*",
    "backend/app/services/*champion*",
    "backend/app/services/*challenger*",
    "backend/app/services/*promotion*",
    "backend/app/services/*activation*",
    "backend/app/services/*colony*",
    "backend/app/services/*genome*",
    "backend/app/services/*lifecycle*",
    "backend/app/services/*venue*",
    "backend/app/services/*order*",
    "backend/app/services/okx*",
    "backend/app/services/strategy_registry.py",
    "backend/app/services/agent_strategy.py",
    "backend/app/services/*backtest*",
    "backend/app/services/walk_forward*",
    "backend/app/services/research_validation*",
    "backend/app/services/research_timeframe_synthesis.py",
    "backend/app/domain/*",
)

# Never changed by an AI repair, whatever a plan says. Deny wins.
REPAIR_FORBIDDEN_PATHS = (
    # the repair machinery, its rules, its check and their tests
    "backend/app/services/capability_repair*",
    "backend/app/services/capability_analysis.py",
    "backend/app/services/capability_diagnosis.py",
    "backend/app/services/capability_dashboard.py",
    "backend/app/services/capability_prompt.py",
    "backend/scripts/check_capability_repair_scope.py",
    "backend/scripts/capability_repair_*",
    "backend/tests/test_capability_repair*",
    "backend/tests/test_capability_analysis.py",
    "backend/tests/test_capability_center*",
    "backend/tests/conftest.py",
    "docs/capability-center.md",
    "AGENTS.md",
    # CI, deploy, schema, configuration, AI roles, entry points
    ".github/*",
    "deploy/*",
    "backend/postgres/*",
    "backend/pyproject.toml",
    "backend/app/config.py",
    "backend/app/ai/*",
    "backend/app/main.py",
    "backend/app/dependencies/*",
    "backend/app/workers/*",
    # shared trading, risk, PAPER and LIVE behaviour of every strategy
    *SHARED_TRADING_PATHS,
    # secrets
    "*.env",
    "*.env.*",
    "*secret*",
    "*.pem",
    "*.key",
)

REPAIR_ALLOWED_TOOLS = ("Read", "Grep", "Glob", "Edit", "Write")
REPAIR_MAX_CHANGED_FILES = 6
REPAIR_MAX_FILE_BYTES = 200_000

# Directories never compared (not part of the repository content).
_SKIP_DIRS = {".git", "node_modules", ".next", "__pycache__", ".venv", ".pytest_cache"}


class RepairPolicyError(RuntimeError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = code
        super().__init__(f"{code}: {detail}" if detail else code)


def normalize_path(path: Any) -> str | None:
    """A repository-relative POSIX path, or None when it is unsafe."""
    text = str(path or "").strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    if not text or text.startswith("/") or "\x00" in text:
        return None
    parts = PurePosixPath(text).parts
    if any(part in {"", ".", ".."} for part in parts):
        return None
    return "/".join(parts)


def path_forbidden(path: str) -> bool:
    return any(fnmatchcase(path, pattern) for pattern in REPAIR_FORBIDDEN_PATHS)


def path_allowed(path: Any) -> bool:
    """True when the hard policy lets an AI repair change this path."""
    normalized = normalize_path(path)
    if normalized is None or path_forbidden(normalized):
        return False
    return any(fnmatchcase(normalized, pattern) for pattern in REPAIR_ALLOWED_PATHS)


def requires_strategy_scoped_decision(files: list[Any]) -> bool:
    """True when a plan touches shared trading/risk/PAPER/LIVE code."""
    for item in files or []:
        path = normalize_path(item)
        if path and any(fnmatchcase(path, pattern) for pattern in SHARED_TRADING_PATHS):
            return True
    return False


def approved_files_for_plan(files: list[Any]) -> list[str]:
    """The per-job grant: the plan's files, all inside the hard policy."""
    normalized: list[str] = []
    for item in files or []:
        path = normalize_path(item)
        if path is None or not path_allowed(path):
            raise RepairPolicyError("file_outside_policy", str(item))
        if path not in normalized:
            normalized.append(path)
    if not normalized:
        raise RepairPolicyError("no_approved_files")
    if len(normalized) > REPAIR_MAX_CHANGED_FILES:
        raise RepairPolicyError("too_many_files", str(len(normalized)))
    return sorted(normalized)


# --- signed manifest ---------------------------------------------------------

MANIFEST_FIELDS = (
    "policy_version",
    "job_id",
    "approval_fingerprint",
    "plan_fingerprint",
    "base_commit",
    "approved_files",
    "affected_candidates",
    "budget_usd",
    "brief_sha256",
    "dispatch_nonce",
    "issued_at",
)
# A manifest is only usable for this long after it was signed (covers the
# whole workflow: authorize, agent, tests, pull request). Defense in depth:
# the backend's one-run authorization is what stops a replay.
MANIFEST_MAX_AGE_SECONDS = 4 * 3600
MANIFEST_CLOCK_SKEW_SECONDS = 300


def _canonical(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")


def brief_digest(brief: str) -> str:
    return hashlib.sha256(str(brief).encode("utf-8")).hexdigest()


def build_manifest(
    *,
    job_id: str,
    approval_fingerprint: str,
    plan_fingerprint: str,
    base_commit: str,
    approved_files: list[str],
    affected_candidates: list[str],
    budget_usd: float,
    brief: str,
    dispatch_nonce: str,
    issued_at: int,
) -> dict[str, Any]:
    if not _is_sha(base_commit):
        raise RepairPolicyError("base_commit_invalid", str(base_commit))
    nonce = str(dispatch_nonce or "")
    if not (16 <= len(nonce) <= 64 and all(ch in "0123456789abcdef-" for ch in nonce)):
        raise RepairPolicyError("dispatch_nonce_invalid")
    if isinstance(issued_at, bool) or not isinstance(issued_at, int) or issued_at <= 0:
        raise RepairPolicyError("issued_at_invalid")
    return {
        "policy_version": POLICY_VERSION,
        "job_id": str(job_id),
        "approval_fingerprint": str(approval_fingerprint),
        "plan_fingerprint": str(plan_fingerprint),
        "base_commit": base_commit,
        "approved_files": approved_files_for_plan(approved_files),
        "affected_candidates": sorted({str(c) for c in affected_candidates if c}),
        "budget_usd": round(float(budget_usd), 2),
        "brief_sha256": brief_digest(brief),
        "dispatch_nonce": nonce,
        "issued_at": issued_at,
    }


def manifest_sha256(encoded: str) -> str:
    """The identity of one dispatch: the backend authorizes a run only for
    the manifest it signed and stored, never for an earlier one."""
    return hashlib.sha256(str(encoded or "").encode("ascii", errors="replace")).hexdigest()


def sign_manifest(manifest: dict[str, Any], key: str) -> tuple[str, str]:
    """(base64 manifest, hex HMAC-SHA256) for the workflow inputs."""
    if not str(key or "").strip():
        raise RepairPolicyError("signing_key_missing")
    body = _canonical({field: manifest[field] for field in MANIFEST_FIELDS})
    signature = hmac.new(key.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return base64.b64encode(body).decode("ascii"), signature


def verify_manifest(
    *,
    encoded: str,
    signature: str,
    key: str,
    job_id: str,
    brief: str,
    now: float | None = None,
) -> dict[str, Any]:
    """The manifest, or RepairPolicyError when it is not a valid approval.

    Valid means signed, for this job and brief, inside the current policy
    and not older than ``MANIFEST_MAX_AGE_SECONDS``. Whether the approval is
    still active is the backend's decision (one authorized run per
    dispatch), never this signature's."""
    if not str(key or "").strip():
        raise RepairPolicyError("signing_key_missing")
    try:
        body = base64.b64decode(str(encoded or ""), validate=True)
        manifest = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise RepairPolicyError("manifest_unreadable") from exc
    if not isinstance(manifest, dict) or set(manifest) != set(MANIFEST_FIELDS):
        raise RepairPolicyError("manifest_fields")
    expected = hmac.new(key.encode("utf-8"), _canonical(manifest), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, str(signature or "")):
        raise RepairPolicyError("signature_invalid")
    if manifest["policy_version"] != POLICY_VERSION:
        raise RepairPolicyError("policy_version_changed", str(manifest["policy_version"]))
    if manifest["job_id"] != str(job_id):
        raise RepairPolicyError("job_id_mismatch")
    if manifest["brief_sha256"] != brief_digest(brief):
        raise RepairPolicyError("brief_altered")
    if not _is_sha(manifest["base_commit"]):
        raise RepairPolicyError("base_commit_invalid")
    issued = manifest["issued_at"]
    moment = time.time() if now is None else float(now)
    if isinstance(issued, bool) or not isinstance(issued, int):
        raise RepairPolicyError("issued_at_invalid")
    if issued > moment + MANIFEST_CLOCK_SKEW_SECONDS:
        raise RepairPolicyError("manifest_from_the_future")
    if moment - issued > MANIFEST_MAX_AGE_SECONDS:
        raise RepairPolicyError("manifest_expired")
    # Re-check the grant against this (trusted) policy, not the signer's.
    approved_files_for_plan(manifest["approved_files"])
    return manifest


def _is_sha(value: Any) -> bool:
    text = str(value or "")
    return len(text) == 40 and all(ch in "0123456789abcdef" for ch in text)


def check_base_freshness(
    *, approved_files: list[str], changed_on_main: list[str]
) -> None:
    """Stale when main changed an approved file after the approval."""
    overlap = sorted(set(approved_files) & {normalize_path(p) for p in changed_on_main})
    if overlap:
        raise RepairPolicyError("stale_base_commit", ", ".join(overlap))


# --- change bundle -------------------------------------------------------------


def _files(root: Path) -> dict[str, Path]:
    out: dict[str, Path] = {}
    for directory, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
        for name in filenames:
            full = Path(directory) / name
            rel = full.relative_to(root).as_posix()
            out[rel] = full
        for name in list(dirnames):
            full = Path(directory) / name
            if full.is_symlink():
                out[full.relative_to(root).as_posix()] = full
    return out


def collect_changes(*, base: Path, work: Path) -> dict[str, Any]:
    """Every difference between the approved commit and the agent's tree.

    Compares file contents, so nothing the agent did to git metadata,
    hooks or filters matters. Symlinks and non-regular files are reported
    as such and always refused by ``check_changes``.
    """
    base_files, work_files = _files(base), _files(work)
    changes: list[dict[str, Any]] = []
    for rel in sorted(set(base_files) | set(work_files)):
        old, new = base_files.get(rel), work_files.get(rel)
        if new is None:
            changes.append({"path": rel, "kind": "deleted"})
            continue
        if new.is_symlink() or not new.is_file():
            changes.append({"path": rel, "kind": "special"})
            continue
        data = new.read_bytes()
        if old is not None and old.is_file() and not old.is_symlink() and old.read_bytes() == data:
            continue
        changes.append(
            {
                "path": rel,
                "kind": "added" if old is None else "modified",
                "sha256": hashlib.sha256(data).hexdigest(),
                "size": len(data),
                "content_b64": base64.b64encode(data).decode("ascii"),
            }
        )
    return {"policy_version": POLICY_VERSION, "changes": changes}


def check_changes(bundle: dict[str, Any], manifest: dict[str, Any]) -> list[dict[str, Any]]:
    """Accepted changes, or RepairPolicyError listing every violation."""
    approved = set(approved_files_for_plan(manifest["approved_files"]))
    changes = bundle.get("changes") if isinstance(bundle, dict) else None
    if not isinstance(changes, list):
        raise RepairPolicyError("bundle_unreadable")
    if not changes:
        raise RepairPolicyError("no_changes")
    violations: list[str] = []
    accepted: list[dict[str, Any]] = []
    for change in changes:
        path = normalize_path(change.get("path"))
        kind = change.get("kind")
        if path is None:
            violations.append(f"unsafe_path:{change.get('path')}")
            continue
        if kind not in {"added", "modified", "deleted"}:
            violations.append(f"special_file:{path}")
            continue
        if not path_allowed(path):
            violations.append(f"outside_policy:{path}")
            continue
        if path not in approved:
            violations.append(f"not_in_approved_plan:{path}")
            continue
        if kind != "deleted":
            try:
                data = base64.b64decode(str(change.get("content_b64") or ""), validate=True)
            except ValueError:
                violations.append(f"content_unreadable:{path}")
                continue
            if hashlib.sha256(data).hexdigest() != change.get("sha256"):
                violations.append(f"content_hash_mismatch:{path}")
                continue
            if len(data) > REPAIR_MAX_FILE_BYTES:
                violations.append(f"file_too_large:{path}")
                continue
        accepted.append({**change, "path": path})
    if len(accepted) > REPAIR_MAX_CHANGED_FILES:
        violations.append(f"too_many_files:{len(accepted)}")
    if violations:
        raise RepairPolicyError("scope_violation", "; ".join(violations))
    return accepted


def apply_changes(accepted: list[dict[str, Any]], *, root: Path) -> None:
    """Write the accepted changes into a fresh checkout of the base commit."""
    for change in accepted:
        target = root / change["path"]
        if change["kind"] == "deleted":
            if target.exists():
                target.unlink()
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(base64.b64decode(change["content_b64"]))


# --- test result -------------------------------------------------------------

DB_SKIP_MARKER = "TEST_DATABASE_URL is not configured"


def test_result(*, exit_code: Any, output: str) -> dict[str, Any]:
    """The test verdict the PR shows. Passed only when pytest exited 0 and
    the PostgreSQL integration tests actually ran."""
    try:
        code = int(exit_code)
    except (TypeError, ValueError):
        code = None
    lines = [line for line in str(output or "").splitlines() if line.strip()]
    summary = lines[-1][:200] if lines else ""
    db_ran = code is not None and DB_SKIP_MARKER not in str(output or "")
    passed = code == 0 and db_ran
    status = "passed" if passed else ("not_run" if code is None else "failed")
    return {
        "command": "python -m pytest -q -rs",
        "exit_code": code,
        "database_tests_ran": db_ran,
        "passed": passed,
        "status": status,
        "summary": summary,
    }


def test_gate(verdict: Any) -> bool:
    """The tests job's own status: green only for a trusted ``passed``
    verdict. A failed, not run, missing or unreadable verdict is red, also
    when a draft pull request still reports it."""
    return normalize_reported_tests(verdict).get("passed") is True


def normalize_reported_tests(tests: Any) -> dict[str, Any]:
    """What the backend believes about a PR's tests: never passed unless
    the trusted verdict says so with exit code 0 and database tests run."""
    data = tests if isinstance(tests, dict) else {}
    passed = (
        data.get("passed") is True
        and data.get("exit_code") == 0
        and data.get("database_tests_ran") is True
    )
    status = "passed" if passed else ("not_run" if data.get("exit_code") is None else "failed")
    return {**data, "passed": passed, "status": status}


# --- command line (used by backend/scripts/check_capability_repair_scope.py) --


def main(argv: list[str]) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="check_capability_repair_scope")
    sub = parser.add_subparsers(dest="command", required=True)
    verify = sub.add_parser("verify")
    verify.add_argument("--changed-on-main", type=Path)
    bundle = sub.add_parser("bundle")
    bundle.add_argument("--base", type=Path, required=True)
    bundle.add_argument("--work", type=Path, required=True)
    bundle.add_argument("--out", type=Path, required=True)
    check = sub.add_parser("check")
    check.add_argument("--bundle", type=Path, required=True)
    check.add_argument("--apply-to", type=Path)
    check.add_argument("--changed-list", type=Path)
    gate = sub.add_parser("test-gate")
    gate.add_argument("--result", type=Path, required=True)
    result = sub.add_parser("test-result")
    result.add_argument("--exit-code", required=True)
    result.add_argument("--output", type=Path, required=True)
    result.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    def manifest() -> dict[str, Any]:
        return verify_manifest(
            encoded=os.environ.get("REPAIR_MANIFEST", ""),
            signature=os.environ.get("REPAIR_SIGNATURE", ""),
            key=os.environ.get("REPAIR_SIGNING_KEY", ""),
            job_id=os.environ.get("REPAIR_JOB_ID", ""),
            brief=os.environ.get("REPAIR_BRIEF", ""),
        )

    try:
        if args.command == "verify":
            verified = manifest()
            if args.changed_on_main is not None:
                changed = args.changed_on_main.read_text(encoding="utf-8").splitlines()
                check_base_freshness(
                    approved_files=verified["approved_files"], changed_on_main=changed
                )
            print(f"MANIFEST_OK base_commit={verified['base_commit']}")
            print("MANIFEST_SHA256 " + manifest_sha256(os.environ.get("REPAIR_MANIFEST", "")))
            print("APPROVED_FILES " + " ".join(verified["approved_files"]))
            print(f"BUDGET_USD {verified['budget_usd']:.2f}")
            return 0
        if args.command == "bundle":
            data = collect_changes(base=args.base, work=args.work)
            args.out.write_text(json.dumps(data), encoding="utf-8")
            print(f"BUNDLE changes={len(data['changes'])}")
            return 0
        if args.command == "check":
            accepted = check_changes(
                json.loads(args.bundle.read_text(encoding="utf-8")), manifest()
            )
            if args.apply_to is not None:
                apply_changes(accepted, root=args.apply_to)
            if args.changed_list is not None:
                args.changed_list.write_text(
                    "\n".join(change["path"] for change in accepted) + "\n",
                    encoding="utf-8",
                )
            print(f"SCOPE_OK files={len(accepted)}")
            return 0
        if args.command == "test-gate":
            try:
                verdict = json.loads(args.result.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                verdict = None
            normalized = normalize_reported_tests(verdict)
            if verdict is None:
                normalized["status"] = "not_run"
            print(f"TESTS_GATE {normalized['status']}")
            return 0 if test_gate(verdict) else 1
        if args.command == "test-result":
            verdict = test_result(
                exit_code=args.exit_code,
                output=args.output.read_text(encoding="utf-8", errors="replace")
                if args.output.exists()
                else "",
            )
            args.out.write_text(json.dumps(verdict), encoding="utf-8")
            print(f"TESTS {verdict['status']}")
            return 0
    except RepairPolicyError as exc:
        print(f"REPAIR_POLICY_REFUSED {exc}")
        return 1
    return 2
