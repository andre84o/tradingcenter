"""Fail-closed, rollback-only migration-076 preflight guards."""
import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "check_autonomous_evolution_migration.py"
SPEC = importlib.util.spec_from_file_location("migration_076_preflight", SCRIPT)
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


def test_does_not_allow_prod_database():
    for name in ("tradingcenter", "postgres", "tradingcenter_test", ""):
        with pytest.raises(ValueError, match="Refusing"):
            module.check_target(name)


def test_allows_only_isolated_schema_copy():
    module.check_target("tradingcenter_release_test")


def test_requires_transaction_wrapper():
    with pytest.raises(ValueError, match="wrapped"):
        module.migration_body("alter table t add column x int;")


def test_rejects_nested_commit():
    with pytest.raises(ValueError, match="Nested"):
        module.migration_body(
            "begin;\nselect 1;\ncommit;\nselect 2;\ncommit;"
        )


def test_migration_076_has_no_inner_commit():
    source = module.MIGRATION.read_text()
    body = module.migration_body(source)
    assert "closed_learning_evolution_runs" in body
    assert "Refusing to narrow" in body
