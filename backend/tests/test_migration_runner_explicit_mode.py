import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNNER = ROOT / "deploy" / "apply-postgres-migrations.sh"
DOC = ROOT / "docs" / "migration-ledger-legacy.md"


def test_runner_has_explicit_mode_gap_guard_and_acknowledgement() -> None:
    script = RUNNER.read_text(encoding="utf-8")
    assert "--apply-explicit" in script
    assert "--acknowledge-legacy-ledger" in script
    assert "refusing ledger gap" in script
    assert "is not a manifest entry" in script
    assert "no historical migration was recorded or re-run by this mode" in script
    # The legacy refusal must still exist for full apply.
    assert "refusing legacy non-empty database without migration ledger" in script
    # Explicit mode may never widen into a full apply.
    assert 'selected_entries=("${manifest_entries[@]}")' in script
    assert 'if [[ "$MODE" == "explicit" ]]; then\n  selected_entries=()' in script


def test_runner_parses_and_rejects_empty_explicit_list() -> None:
    assert subprocess.run(["bash", "-n", str(RUNNER)], check=False).returncode == 0
    result = subprocess.run(
        ["bash", str(RUNNER), "--apply-explicit", "--database-url", "postgresql://invalid"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert "requires at least one manifest filename" in result.stderr


def test_runner_refuses_unknown_explicit_file_before_connecting() -> None:
    result = subprocess.run(
        [
            "bash",
            str(RUNNER),
            "--apply-explicit",
            "999_not_a_migration.sql",
            "--database-url",
            "postgresql://invalid",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "is not a manifest entry" in result.stderr


def test_legacy_procedure_is_documented() -> None:
    doc = DOC.read_text(encoding="utf-8")
    assert "--apply-explicit" in doc
    assert "--acknowledge-legacy-ledger" in doc
    assert "pg_dump" in doc
    assert "never filled by inference" in doc
    assert "079_agent_advisor_autonomous_learning.sql" in doc
