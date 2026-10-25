"""Stored futures research validations (migration 113).

docs/multi-venue-inventory.md, "Futures-valideringsresultat". A futures
result lives in ``futures_research_validations``, never in
``research_experiments`` (which Kraken SPOT readers use), is written only by
``validate_futures_candidate.py`` and read only by Strategy Lab.
"""
import asyncio
import json
import os
import re
import sys
from argparse import Namespace
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.services.futures_research_validation import (
    MARKET,
    FuturesValidationRefused,
    futures_validation_record,
)
from tests import test_futures_research_validation as p8c2
from tests.test_futures_research_validation import (
    Checkpoints,
    args,
    candidate,
    run_script,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import validate_futures_candidate as script  # noqa: E402

APP = Path("app")
SCRIPTS = Path("scripts")
TABLE = "futures_research_validations"
DATABASE_URL = os.getenv("TEST_DATABASE_URL")


def result(**overrides):
    base = {
        "validation_version": "futures-validation-v2",
        "engine_version": "futures-backtest-v1",
        "candidate_id": candidate()["id"],
        "market": MARKET,
        "symbol": "BTC/USD:XPERP",
        "direction": "SHORT",
        "leverage": "1",
        "initial_capital": "10000",
        "accounting_currency": "USD",
        "period": {"start": "2026-07-21T00:00:00+00:00", "end": "2026-10-24T21:00:00+00:00"},
        "walk_forward_settings": {"test_days": 16, "anchor": "test_start"},
        "walk_forward": {
            "window_count": 4,
            "strategy": {"trade_count": 73, "mean_return_pct": "-3.48",
                         "profit_factor": "0.33", "total_execution_cost_usd": "13.87"},
            "buy_and_hold": {"mean_return_pct": "5.08"},
            "sma_trend": {"mean_return_pct": "2.96"},
        },
        "challenger_eligibility": {"eligible": False, "reason": "gate"},
        "checkpoint_fingerprint": "fp-1",
    }
    base.update(overrides)
    return base


# Readers and writers stay explicit ----------------------------------------------

def _python_files(root):
    return [p for p in root.rglob("*.py") if "__pycache__" not in p.parts]


def test_only_the_futures_repository_names_the_table():
    naming = sorted(str(p) for p in _python_files(APP) + _python_files(SCRIPTS)
                    if f"public.{TABLE}" in p.read_text())
    assert naming == ["app/services/postgres_repositories.py"]


def test_only_strategy_lab_and_the_script_use_the_repository():
    users = sorted(str(p) for p in _python_files(APP) + _python_files(SCRIPTS)
                   if "PostgresFuturesResearchRepository" in p.read_text())
    assert users == [
        "app/main.py",
        "app/services/postgres_repositories.py",
        "scripts/validate_futures_candidate.py",
    ]


def test_futures_results_are_never_written_as_research_experiments():
    for path in (APP / "services/futures_research_validation.py",
                 APP / "services/futures_backtest.py",
                 SCRIPTS / "validate_futures_candidate.py"):
        text = path.read_text().lower()
        assert not re.search(r"insert\s+into\s+public\.research_experiments", text), path
        assert "save_research_experiment" not in text, path


# The stored row ---------------------------------------------------------------------

def test_record_keeps_the_full_result_and_the_key_figures():
    row = futures_validation_record(result(), source="validation_run")
    assert row["venue"] == "okx" and row["market_type"] == "FUTURES"
    assert row["direction"] == "short" and row["leverage"] == Decimal("1")
    assert row["window_count"] == 4 and row["trade_count"] == 73
    assert row["mean_return_pct"] == Decimal("-3.48")
    assert row["profit_factor"] == Decimal("0.33")
    assert row["gate_eligible"] is False
    assert row["test_days"] == 16 and row["walk_forward_anchor"] == "test_start"
    assert row["period_start"] == datetime(2026, 7, 21, tzinfo=timezone.utc)
    assert row["result"] == result() and row["source_file"] is None


@pytest.mark.parametrize(
    "overrides, code",
    [
        ({"market": "kraken:SPOT"}, "record_market_invalid"),
        ({"checkpoint_fingerprint": ""}, "record_incomplete"),
        ({"period": {}}, "record_incomplete"),
        ({"challenger_eligibility": {"reason": "x"}}, "record_gate_missing"),
    ],
)
def test_record_refuses_a_half_known_result(overrides, code):
    with pytest.raises(FuturesValidationRefused) as error:
        futures_validation_record(result(**overrides), source="validation_run")
    assert error.value.reason_code == code


def test_record_source_and_file_go_together():
    with pytest.raises(FuturesValidationRefused):
        futures_validation_record(result(), source="json_import")
    with pytest.raises(FuturesValidationRefused):
        futures_validation_record(result(), source="validation_run", source_file="x.json")
    with pytest.raises(FuturesValidationRefused):
        futures_validation_record(result(), source="manual")
    row = futures_validation_record(result(), source="json_import", source_file="v2.json")
    assert row["source_file"] == "v2.json"


def test_unknown_profit_factor_stays_unknown():
    figures = result()["walk_forward"]
    figures["strategy"]["profit_factor"] = None
    assert futures_validation_record(
        result(walk_forward=figures), source="validation_run"
    )["profit_factor"] is None


# The script ----------------------------------------------------------------------

class Records:
    def __init__(self):
        self.rows = []

    async def record_validation(self, row):
        self.rows.append(row)
        return {"id": "r1", "created": True}


def test_apply_stores_the_result_and_dry_run_stores_nothing():
    records = Records()
    report = asyncio.run(script.run(
        args(apply=True), settings=p8c2.settings(), research_repository=p8c2.Research(),
        history_repository=p8c2.History(), client=p8c2.Client(),
        checkpoint_repository=Checkpoints(), record_repository=records,
    ))
    assert report["record"] == {"id": "r1", "created": True}
    [row] = records.rows
    assert row["source"] == "validation_run" and row["direction"] == "long"
    assert row["result"] == report["result"]
    assert "record" not in run_script(args())


class Research:
    def __init__(self, exists=True):
        self.exists = exists

    async def get_strategy_candidate(self, *, candidate_id):
        return candidate() if self.exists else None


def _import(tmp_path, *, apply, payload=None, exists=True):
    path = tmp_path / "v2.json"
    path.write_text(json.dumps(payload if payload is not None else {"result": result()}))
    records = Records()
    report = asyncio.run(script.import_json(
        Namespace(import_json=str(path), apply=apply),
        research_repository=Research(exists), record_repository=records,
    ))
    return report, records


def test_import_json_is_a_dry_run_without_apply(tmp_path):
    report, records = _import(tmp_path, apply=False)
    assert report["apply"] is False and records.rows == []
    assert report["direction"] == "short" and report["gate_eligible"] is False
    report, records = _import(tmp_path, apply=True)
    assert report["record"]["created"] is True
    assert records.rows[0]["source"] == "json_import"
    assert records.rows[0]["source_file"].endswith("v2.json")


def test_import_json_refuses_a_report_without_result_or_candidate(tmp_path):
    with pytest.raises(SystemExit):
        _import(tmp_path, apply=True, payload={"refused": "x"})
    with pytest.raises(SystemExit):
        _import(tmp_path, apply=True, exists=False)
    report, records = _import(tmp_path, apply=True,
                              payload={"result": result(market="kraken:SPOT")})
    assert report["refused"] == "record_market_invalid" and records.rows == []


# The Strategy Lab field -----------------------------------------------------------

def test_strategy_lab_field_is_labelled_and_unknown_when_unreadable(monkeypatch):
    import app.main as main_module
    from app.services import postgres_repositories

    class Repo:
        fail = False

        def __init__(self, *, database_url):
            pass

        async def list_for_candidates(self, ids):
            if Repo.fail:
                raise RuntimeError("down")
            return {"c1": [{"id": "v1", "direction": "short", "gate_eligible": False}]}

    monkeypatch.setattr(postgres_repositories, "PostgresFuturesResearchRepository", Repo)
    monkeypatch.setattr(main_module, "get_settings",
                        lambda: SimpleNamespace(database_url="postgresql://test"))
    strategies = [{"candidate_id": "c1"}, {"candidate_id": "c2"}, {"candidate_id": None}]
    asyncio.run(main_module._add_futures_validations(strategies))
    [entry] = strategies[0]["futures_validations"]
    assert entry["market"] == "okx:FUTURES" and entry["research_only"] is True
    assert strategies[1]["futures_validations"] == []
    assert strategies[2]["futures_validations"] == []
    Repo.fail = True
    strategies = [{"candidate_id": "c1"}]
    asyncio.run(main_module._add_futures_validations(strategies))
    assert strategies[0]["futures_validations"] is None


# PostgreSQL ------------------------------------------------------------------------

@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_postgres_record_is_idempotent_listed_and_cascades():
    from psycopg import AsyncConnection

    from app.services.postgres_repositories import PostgresFuturesResearchRepository

    repo = PostgresFuturesResearchRepository(database_url=DATABASE_URL)
    candidate_id = str(uuid4())

    async def go():
        async with await AsyncConnection.connect(DATABASE_URL) as conn:
            await conn.execute(
                "insert into public.strategy_candidates (id, origin_type, title, status) "
                "values (%s, 'manual', 'CI futures record', 'needs_feature')",
                (candidate_id,),
            )
            await conn.commit()
        first = futures_validation_record(
            result(candidate_id=candidate_id), source="validation_run")
        second = futures_validation_record(
            result(candidate_id=candidate_id, checkpoint_fingerprint="fp-2", direction="long"),
            source="validation_run")
        created = await repo.record_validation(first)
        again = await repo.record_validation(first)
        other = await repo.record_validation(second)
        listed = await repo.list_for_candidates([candidate_id])
        async with await AsyncConnection.connect(DATABASE_URL) as conn:
            with pytest.raises(Exception):
                bad = dict(first, checkpoint_fingerprint="fp-3", market_type="SPOT")
                cols = [c for c in bad if c != "result"]
                await conn.execute(
                    f"insert into public.{TABLE} ({', '.join(cols)}, result) "
                    f"values ({', '.join(['%s'] * len(cols))}, '{{}}'::jsonb)",
                    tuple(bad[c] for c in cols),
                )
            await conn.rollback()
            await conn.execute(
                "delete from public.strategy_candidates where id = %s", (candidate_id,))
            await conn.commit()
        remaining = await repo.list_for_candidates([candidate_id])
        return created, again, other, listed, remaining

    created, again, other, listed, remaining = asyncio.run(go())
    assert created["created"] is True
    assert again == {"id": created["id"], "created": False}
    assert other["created"] is True
    rows = listed[candidate_id]
    assert [str(row["id"]) for row in rows] == [other["id"], created["id"]]
    assert rows[1]["direction"] == "short" and rows[1]["gate_eligible"] is False
    assert Decimal(str(rows[1]["buy_and_hold_mean_return_pct"])) == Decimal("5.08")
    assert "result" not in rows[1]
    assert remaining == {}
