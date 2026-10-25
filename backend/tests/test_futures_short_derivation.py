"""B1: derived SHORT futures candidates from parked research ideas.

docs/multi-venue-inventory.md, "SHORT-kandidater ur parkerade idéer (B1)".
"""
import asyncio
import os
import sys
from argparse import Namespace
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest

from app.domain.trading import PositionSide
from app.services.futures_research_validation import (
    futures_strategy_plan,
    load_futures_history,
    validate_futures_candidate,
)
from app.services.futures_short_derivation import (
    ShortDerivationRefused,
    derive_short_futures_candidate,
    parked_short_refusal,
)
from tests import test_futures_research_validation as p8c2
from tests.test_futures_backtest import SPEC, TIERS

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import derive_futures_short_candidates as script  # noqa: E402

DATABASE_URL = os.getenv("TEST_DATABASE_URL")


def parked(**genome_changes):
    row = p8c2.candidate("short")
    genome = deepcopy(row["genome"])
    genome.pop("research_entry_risk")
    for key, value in genome_changes.items():
        if key == "rule_spec":
            genome["rule_spec"].update(value)
        else:
            genome[key] = value
    return {
        **row, "id": "11111111-1111-4111-8111-111111111111", "title": "Video idea",
        "status": "needs_feature", "genome": genome, "research_source_id": None,
        "hypothesis": {"summary": "fade the rally"},
        "validation_summary": {"final_status": "needs_feature",
                               "feature_gap": {"feature": "short_side_execution"}},
    }


def test_an_eligible_idea_gets_only_a_stop_loss():
    base = parked()
    fields = derive_short_futures_candidate(base)
    assert fields["plan_side"] == PositionSide.SHORT.value
    risk = fields["genome"].pop("research_entry_risk")
    assert risk == {"policy_version": "atr-entry-risk-v1", "atr_timeframe_minutes": 240,
                    "atr_multiple": "2", "take_profit_rr": "2"}
    assert fields["genome"] == base["genome"]  # rules and side untouched
    assert fields["evidence"]["manual_design_fingerprint"] == fields["design_fingerprint"]
    provenance = fields["evidence"]["provenance"]["futures_short_derivation"]
    assert provenance["base_candidate_id"] == base["id"]
    assert provenance["authority"] == {"paper": False, "promotion": False, "live": False}
    assert "SHORT futures" in fields["title"]
    # Deterministic: the same idea and stop give the same candidate.
    again = derive_short_futures_candidate(parked())
    assert again["candidate_id"] == fields["candidate_id"]
    other = derive_short_futures_candidate(parked(), atr_multiple="3")
    assert other["candidate_id"] != fields["candidate_id"]
    assert derive_short_futures_candidate(parked(), take_profit_rr=None)["genome"][
        "research_entry_risk"]["take_profit_rr"] is None


@pytest.mark.parametrize(
    "row, code",
    [
        ({**parked(), "status": "draft"}, "not_parked_for_short_side"),
        ({**parked(), "validation_summary": {}}, "not_parked_for_short_side"),
        (parked(rule_spec={"direction": "both"}), "direction_not_short"),
        (parked(rule_spec={"direction": "long"}), "direction_not_short"),
        (parked(rule_spec={"required_features": ["orderflow_delta"]}),
         "required_features_missing"),
        (parked(rule_spec={"exit_rules": []}), "exit_rules_missing"),
        (parked(rule_spec={"entry_rules": []}), "entry_rules_missing"),
        (parked(research_exit_policy={"policy_version": "research-exit-policy-v2"}),
         "futures_exit_policy_not_supported"),
        (parked(research_entry_risk=p8c2.ENTRY_RISK), "entry_risk_present"),
    ],
)
def test_ineligible_ideas_are_refused_with_a_reason(row, code):
    assert parked_short_refusal(row) == code
    with pytest.raises(ShortDerivationRefused) as error:
        derive_short_futures_candidate(row)
    assert error.value.reason_code == code


@pytest.mark.parametrize(
    "kwargs, code",
    [
        ({"atr_multiple": "0.1"}, "atr_multiple_out_of_bounds"),
        ({"atr_multiple": "7"}, "atr_multiple_out_of_bounds"),
        ({"atr_multiple": "x"}, "atr_multiple_invalid"),
        ({"take_profit_rr": "20"}, "take_profit_rr_out_of_bounds"),
        ({"atr_timeframe_minutes": 15}, "atr_timeframe_not_in_strategy"),
    ],
)
def test_stop_parameters_are_bounded(kwargs, code):
    with pytest.raises(ShortDerivationRefused) as error:
        derive_short_futures_candidate(parked(), **kwargs)
    assert error.value.reason_code == code


def test_the_derived_candidate_runs_through_the_futures_validation_as_short():
    fields = derive_short_futures_candidate(parked())
    candidate = {"id": str(fields["candidate_id"]), "lineage": fields["lineage"],
                 "strategy_type": "research_rule_spec_v1", "genome": fields["genome"]}
    plan = futures_strategy_plan(candidate)
    cfg = p8c2.settings()

    async def go():
        history = await load_futures_history(
            repository=p8c2.History(), symbol=p8c2.SYMBOL, plan=plan,
            start=p8c2.START, end=p8c2.END, min_candles=cfg.quant_min_candles,
        )
        return await validate_futures_candidate(
            candidate=candidate, settings=cfg, symbol=p8c2.SYMBOL, spec=SPEC,
            tiers=TIERS, history=history, plan=plan, start=p8c2.START, end=p8c2.END,
            initial_capital=Decimal("10000"),
        )

    result = asyncio.run(go())
    assert result["direction"] == PositionSide.SHORT.value
    assert result["walk_forward"]["window_count"] >= 2


# Script --------------------------------------------------------------------------

class Repo:
    def __init__(self, rows):
        self.rows = rows
        self.created = []

    async def list_parked_short_side_candidates(self, *, limit):
        return self.rows[:limit]

    async def create_manual_research_candidate(self, **fields):
        self.created.append(fields)
        return {"id": fields["candidate_id"], "full_name": "Test Namn"}, True


def args(**values):
    base = dict(candidate_id=None, all_eligible=False, atr_multiple="2",
                take_profit_rr="2", no_take_profit=False, atr_timeframe_minutes=None,
                limit=500, apply=False, operator_approved=False)
    base.update(values)
    return Namespace(**base)


def rows():
    blocked = parked(rule_spec={"direction": "both"})
    blocked["id"] = "22222222-2222-4222-8222-222222222222"
    return [parked(), blocked]


def test_script_lists_by_default_and_derives_only_on_request():
    repo = Repo(rows())
    report = asyncio.run(script.run(args(), repository=repo))
    assert report["parked"] == 2 and report["eligible"] == 1
    assert {c["refusal"] for c in report["candidates"]} == {None, "direction_not_short"}
    assert "derived" not in report and repo.created == []
    dry = asyncio.run(script.run(args(all_eligible=True), repository=repo))
    [row] = dry["derived"]
    assert row["side"] == "SHORT" and "stored_id" not in row and repo.created == []


def test_script_stores_only_with_the_owners_approval():
    repo = Repo(rows())
    with pytest.raises(SystemExit):
        asyncio.run(script.run(args(all_eligible=True, apply=True), repository=repo))
    report = asyncio.run(script.run(
        args(all_eligible=True, apply=True, operator_approved=True), repository=repo))
    assert report["derived"][0]["created"] is True
    [stored] = repo.created
    assert "plan_side" not in stored and stored["strategy_type"] == "research_rule_spec_v1"
    named = asyncio.run(script.run(
        args(candidate_id=["22222222-2222-4222-8222-222222222222"]), repository=repo))
    assert named["derived"][0]["refused"] == "direction_not_short"
    with pytest.raises(SystemExit):
        asyncio.run(script.run(args(candidate_id=[str(uuid4())]), repository=repo))


# PostgreSQL ------------------------------------------------------------------------

@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_postgres_lists_parked_ideas_and_stores_a_frozen_manual_draft():
    from psycopg import AsyncConnection
    from psycopg.types.json import Jsonb

    from app.services.strategy_candidate_repository import (
        PostgresStrategyCandidateRepository,
    )

    repo = PostgresStrategyCandidateRepository(database_url=DATABASE_URL)
    base = parked()
    base["id"] = str(uuid4())

    async def go():
        async with await AsyncConnection.connect(DATABASE_URL) as conn:
            await conn.execute(
                "insert into public.strategy_candidates (id, origin_type, title, strategy_type, "
                "lineage, genome, validation_summary, status) values (%s, 'research_source', "
                "'CI parked short', 'research_rule_spec_v1', 'futures-p8c2', %s, %s, 'needs_feature')",
                (base["id"], Jsonb(base["genome"]), Jsonb(base["validation_summary"])),
            )
            await conn.commit()
        listed = await repo.list_parked_short_side_candidates(limit=500)
        stored_base = next(c for c in listed if str(c["id"]) == base["id"])
        fields = derive_short_futures_candidate(stored_base)
        fields.pop("plan_side")
        first = await repo.create_manual_research_candidate(**fields)
        second = await repo.create_manual_research_candidate(**fields)
        after = await repo.get_candidate(candidate_id=stored_base["id"])
        return stored_base, first, second, after

    stored_base, (row, created), (again, created_again), after = asyncio.run(go())
    assert created is True and created_again is False and again["id"] == row["id"]
    assert row["origin_type"] == "manual" and row["status"] == "draft"
    assert row["research_source_id"] is None
    assert row["genome"]["research_entry_risk"]["policy_version"] == "atr-entry-risk-v1"
    assert after["status"] == "needs_feature" and after["genome"] == stored_base["genome"]
