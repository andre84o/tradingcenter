"""Restoring overwritten Challenger validation: pure planning (no database)."""
from datetime import datetime, timezone
from uuid import uuid4

from app.services.candidate_validation_restore import (
    RESTORE_VERSION,
    plan_restore,
    restored_summary,
)

FROZEN = {"final_status": "validated", "per_symbol": {"BTC/USD": {"windows": 24}}}


def _row(**changes):
    row = {
        "id": uuid4(), "full_name": "Isak Jonsson", "lineage": "trend-following-1d",
        "strategy_version_id": uuid4(), "status": "rejected",
        "validation_summary": {"final_status": "rejected", "per_symbol": {"BTC/USD": {"windows": 3}}},
        "frozen_summary": FROZEN, "has_challenger": True,
    }
    row.update(changes)
    return row


def test_an_overwritten_challenger_is_restored_from_its_frozen_summary():
    (plan,) = plan_restore([_row()])
    assert plan["action"] == "restore" and plan["target_status"] == "challenger"
    assert plan["current_final_status"] == "rejected"
    assert plan["frozen_final_status"] == "validated"


def test_only_challengers_with_a_frozen_summary_are_restored():
    plans = plan_restore([
        _row(has_challenger=False),
        _row(frozen_summary=None),
        _row(frozen_summary={}),
        _row(status="challenger", validation_summary=dict(FROZEN)),
        _row(status="challenger",
             validation_summary={**FROZEN, "restored": {"version": RESTORE_VERSION}}),
    ])
    assert [(p["action"], p.get("reason")) for p in plans] == [
        ("skip", "no_challenger"),
        ("skip", "no_frozen_validation_summary"),
        ("skip", "no_frozen_validation_summary"),
        ("skip", "already_intact"),
        ("skip", "already_intact"),
    ]


def test_the_restored_summary_is_the_frozen_one_plus_an_audit_of_what_it_replaced():
    row = _row()
    now = datetime(2026, 10, 24, 20, 0, tzinfo=timezone.utc)
    summary = restored_summary(frozen=FROZEN, row=row, operator="andre",
                               reason="overwritten by #58", now=now)
    assert {k: v for k, v in summary.items() if k != "restored"} == FROZEN
    audit = summary["restored"]
    assert audit["replaced_status"] == "rejected"
    assert audit["replaced_validation_summary"] == row["validation_summary"]
    assert audit["strategy_version_id"] == str(row["strategy_version_id"])
    assert audit["operator"] == "andre" and audit["restored_at"] == now.isoformat()
    # A restored row counts as intact afterwards (idempotent).
    (plan,) = plan_restore([_row(status="challenger", validation_summary=summary)])
    assert plan["action"] == "skip" and plan["reason"] == "already_intact"
