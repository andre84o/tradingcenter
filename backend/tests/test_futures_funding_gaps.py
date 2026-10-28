"""Funding gaps on OKX futures history (owner's decision 2026-10-28, option A).

OKX publishes funding ~3 months back while the perps' candles start
2026-04-01. ``funding_gaps = "not_modelled"`` runs the windows before the
first stored rate without funding, labelled per window; the run is
exploratory, never checkpointed, never stored and never OKX evidence.
"""
import asyncio
from datetime import timedelta
from decimal import Decimal

import pytest

from app.services.futures_backtest import FUNDING_NOT_MODELLED, FUNDING_PUBLISHED
from app.services.futures_research_validation import (
    FUNDING_GAPS_NOT_MODELLED,
    FuturesValidationRefused,
    futures_strategy_plan,
    futures_validation_record,
    load_futures_history,
    validate_futures_candidate,
)
from tests.test_futures_backtest import SPEC, TIERS
from tests.test_futures_research_validation import (
    END,
    START,
    SYMBOL,
    Checkpoints,
    History,
    args,
    candidate,
    run_script,
    settings,
)

FIRST_FUNDING = START + timedelta(days=4)


def late_funding():
    history = History()
    history.funding = [row for row in history.funding if row["funding_time"] >= FIRST_FUNDING]
    return history


def validate(history, *, funding_gaps="refuse", checkpoints=None, direction="short"):
    cfg = settings()
    row = candidate(direction)
    plan = futures_strategy_plan(row)

    async def go():
        loaded = await load_futures_history(
            repository=history, symbol=SYMBOL, plan=plan, start=START, end=END,
            min_candles=cfg.quant_min_candles,
        )
        return await validate_futures_candidate(
            candidate=row, settings=cfg, symbol=SYMBOL, spec=SPEC, tiers=TIERS,
            history=loaded, plan=plan, start=START, end=END, initial_capital=Decimal("10000"),
            checkpoint_repository=checkpoints, funding_gaps=funding_gaps,
        )

    return asyncio.run(go())


def test_a_window_without_published_funding_still_refuses_by_default():
    with pytest.raises(FuturesValidationRefused):
        validate(late_funding())


def test_not_modelled_labels_each_window_and_keeps_real_funding_where_it_exists():
    result = validate(late_funding(), funding_gaps=FUNDING_GAPS_NOT_MODELLED)
    windows = result["walk_forward"]["windows"]
    models = [window["funding_model"] for window in windows]
    starts = [window["window"]["test_start"] for window in windows]
    assert models == [
        FUNDING_NOT_MODELLED if start < FIRST_FUNDING.isoformat() else FUNDING_PUBLISHED
        for start in starts
    ]
    assert FUNDING_NOT_MODELLED in models and FUNDING_PUBLISHED in models
    coverage = result["funding_coverage"]
    assert coverage["first_published_funding"] == FIRST_FUNDING.isoformat()
    assert coverage["not_modelled_windows"] == models.count(FUNDING_NOT_MODELLED)
    assert coverage["published_windows"] == models.count(FUNDING_PUBLISHED)
    assert coverage["evidence"] == "exploratory_never_okx_futures_evidence"
    # A window with published funding is exactly the normal run's window.
    full = {w["window"]["test_start"]: w for w in validate(History())["walk_forward"]["windows"]}
    for window in windows:
        if window["funding_model"] == FUNDING_PUBLISHED:
            assert window["strategy"] == full[window["window"]["test_start"]]["strategy"]


def test_an_exploratory_run_is_never_checkpointed_or_stored():
    with pytest.raises(FuturesValidationRefused) as refused:
        validate(late_funding(), funding_gaps=FUNDING_GAPS_NOT_MODELLED, checkpoints=Checkpoints())
    assert refused.value.reason_code == "funding_gaps_exploratory_only"
    with pytest.raises(FuturesValidationRefused) as refused:
        validate(late_funding(), funding_gaps="carry")
    assert refused.value.reason_code == "funding_gaps_invalid"
    result = validate(late_funding(), funding_gaps=FUNDING_GAPS_NOT_MODELLED)
    with pytest.raises(FuturesValidationRefused) as refused:
        futures_validation_record(result, source="validation_run")
    assert refused.value.reason_code == "record_funding_not_modelled"


def test_the_script_runs_funding_gaps_without_checkpoint_or_record(monkeypatch):
    import tests.test_futures_research_validation as base

    monkeypatch.setattr(base, "History", late_funding)
    checkpoints = Checkpoints()
    report = run_script(args(apply=True, funding_gaps="not-modelled"), checkpoints=checkpoints)
    assert report["stored"] is False and report["funding_gaps"] == FUNDING_GAPS_NOT_MODELLED
    assert report["result"]["funding_coverage"]["not_modelled_windows"] >= 1
    assert checkpoints.rows == [] and "record" not in report
    refused = run_script(args(apply=True), checkpoints=Checkpoints())
    assert "refused" in refused
