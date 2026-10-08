from pathlib import Path
import importlib.util

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/audit_migration_evidence.py"
spec = importlib.util.spec_from_file_location("audit_migration_evidence", SCRIPT)
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


def test_manifest_matches_all_migrations():
    entries = audit.manifest_entries(audit.MIGRATIONS)
    assert len(entries) >= 66
    assert "074_agent_decision_runtime_context.sql" in entries


def test_extracts_recent_migration_objects():
    migration = (audit.MIGRATIONS / "075_auto_paper_learning_analysis.sql").read_text()
    objects, flags = audit.extract_evidence(migration)
    assert {
        "kind": "column",
        "schema": "public",
        "name": "learning_analysis_runs",
        "column": "dataset_fingerprint",
    } in objects
    assert any(o["name"] == "learning_analysis_runs_auto_paper_dataset_uq" for o in objects)
    assert "NO_AUTOMATIC_OBJECT_EVIDENCE" not in flags


def test_detects_data_backfill_as_manual_review():
    migration = (audit.MIGRATIONS / "072_execution_order_lifecycle.sql").read_text()
    objects, flags = audit.extract_evidence(migration)
    assert any(o["name"] == "execution_order_events" for o in objects)
    assert "DATA_DML_REQUIRES_MANUAL_REVIEW" in flags
    assert "OTHER_SQL_REQUIRES_MANUAL_REVIEW" in flags


def test_index_replacement_requires_manual_review():
    migration = (audit.MIGRATIONS / "074_agent_decision_runtime_context.sql").read_text()
    objects, flags = audit.extract_evidence(migration)
    assert any(o["name"] == "agent_decisions_run_symbol_context_unique" for o in objects)
    assert "OTHER_SQL_REQUIRES_MANUAL_REVIEW" in flags


def test_manifest_mismatch_fails_closed(tmp_path):
    (tmp_path / "manifest.txt").write_text("001_example.sql\n")
    (tmp_path / "001_example.sql").write_text("select 1;")
    (tmp_path / "002_extra.sql").write_text("select 2;")
    try:
        audit.manifest_entries(tmp_path)
    except ValueError as exc:
        assert "does not match" in str(exc)
    else:
        raise AssertionError("manifest drift should be rejected")
