"""Research Hub "Testa på <symbol>": an approved variant on another
standard symbol (operator decision 2026-10-25).

The variant's frozen version (profile, spec, cumulative overrides) is queued
on the other symbol as a child of that symbol's original test, with the
source batch's generation, on the development blocks only, so the same
derived candidate can pass on BTC/USD and ETH/USD and reach "Kör full
validering". Nothing runs here; the Test-Robot runs the queued blocks.
"""

from __future__ import annotations

import pytest

from app.services.full_candidate_validation import candidate_batches, full_validation_refusals
from app.services.research_hub_queue import (
    VARIANT_SYMBOL_ADDED_BY,
    HubQueueConflict,
    add_profile_tests,
    add_variant_symbol_test,
    append_generation,
    queue_batches,
)
from app.services.research_queue import validate_entry
from tests.test_research_validation_v2 import (
    PROFILE,
    SETTINGS,
    _finish_dev_and_propose,
    batch,
    finish,
    new_queue,
    result_for,
)


def finish_on_own_symbol(queue, entry):
    """``finish`` with the result keyed by the entry's own symbol (the
    shared fixture always reports BTC/USD)."""
    symbol = entry["symbols"][0]
    result = result_for(entry)
    for key in ("per_symbol", "windows"):
        result[key] = {symbol: value for value in result[key].values()}
    result["experiments"] = [{**x, "symbol": symbol} for x in result["experiments"]]
    queue.update_entry(entry["id"], {
        "status": "completed", "finished_at": "2026-10-22T03:00:00+00:00",
        "data_check": {"exchange": "kraken", "version": "v1", "ok": True},
        "result": result,
    })


def _variant_on_btc(queue):
    """Both originals tested; an approved BTC/USD variant (generation 1)."""
    tests = add_profile_tests(queue, profile=PROFILE)
    btc_root, eth_root = (e["batch_id"] for e in tests["entries"])
    for root in (btc_root, eth_root):
        for entry in batch(queue, root):
            finish_on_own_symbol(queue, entry)
    proposal = _finish_dev_and_propose(queue, btc_root, value="4")
    first = queue.update(lambda p: append_generation(p, proposal, added_by="test"))
    variant = next(e for e in queue.load()["entries"] if e["id"] == first)
    return btc_root, eth_root, variant


def test_a_variant_is_queued_on_the_other_symbol_under_its_original(tmp_path):
    queue = new_queue(tmp_path)
    _, eth_root, variant = _variant_on_btc(queue)

    added = add_variant_symbol_test(queue, batch_id=variant["batch_id"], symbol="ETH/USD")

    eth_variant = [e for e in queue.load()["entries"] if e["batch_id"] == added["batch_id"]]
    # The same frozen version: profile, spec, overrides and generation.
    assert {e["symbols"][0] for e in eth_variant} == {"ETH/USD"}
    assert {e["profile"] for e in eth_variant} == {variant["profile"]}
    assert {e["spec_version"] for e in eth_variant} == {variant["spec_version"]}
    assert all(e["parameter_overrides"] == variant["parameter_overrides"] for e in eth_variant)
    assert {e["generation"] for e in eth_variant} == {variant["generation"]}
    # A child of the ETH/USD original, on the development blocks only.
    assert {e["parent_batch_id"] for e in eth_variant} == {eth_root}
    assert {e["lineage_root"] for e in eth_variant} == {eth_root}
    assert [e["block"] for e in eth_variant] == [1, 2, 3, 4]
    # Provenance, without claiming an approval of its own.
    assert {e["added_by"] for e in eth_variant} == {VARIANT_SYMBOL_ADDED_BY}
    assert {e["variant_of_batch_id"] for e in eth_variant} == {variant["batch_id"]}
    assert all("proposal_id" not in e for e in eth_variant)
    for entry in eth_variant:
        validate_entry(entry)


def test_both_symbols_then_count_for_full_validation(tmp_path):
    # The derived candidate id comes from the base candidate and the
    # overrides, never the symbol, so the robot reports the same candidate
    # for both batches (the fixture's results all carry "cand-1").
    queue = new_queue(tmp_path)
    _, _, variant = _variant_on_btc(queue)
    added = add_variant_symbol_test(queue, batch_id=variant["batch_id"], symbol="ETH/USD")
    for entry in batch(queue, variant["batch_id"]) + batch(queue, added["batch_id"]):
        if entry["status"] == "pending":
            finish_on_own_symbol(queue, entry)

    summaries = queue_batches(queue.load(), settings=SETTINGS)
    newest = candidate_batches(summaries, "cand-1")
    assert {b["symbol"] for b in newest} == {"BTC/USD", "ETH/USD"}
    assert {b["generation"] for b in newest} == {variant["generation"]}
    refusals = full_validation_refusals(
        candidate={"id": "cand-1", "status": "draft", "origin_type": "manual",
                   "strategy_type": "research_rule_spec_v1"},
        batches=newest,
        entries=queue.load()["entries"],
        paper_compatibility=(True, []),
    )
    assert not [r for r in refusals if r.startswith(("btc_usd", "eth_usd"))]


def test_the_hub_lists_the_other_symbol_and_why_it_is_refused(tmp_path):
    queue = new_queue(tmp_path)
    _, _, variant = _variant_on_btc(queue)

    def offer():
        rows = queue_batches(queue.load(), settings=SETTINGS)
        return next(b for b in rows if b["batch_id"] == variant["batch_id"])["variant_symbols"]

    assert offer() == [{"symbol": "ETH/USD", "refusal": None}]
    add_variant_symbol_test(queue, batch_id=variant["batch_id"], symbol="ETH/USD")
    assert offer() == [{"symbol": "ETH/USD", "refusal": "already_tested"}]
    # Originals (generation 0) offer nothing: "Starta test" covers them.
    rows = queue_batches(queue.load(), settings=SETTINGS)
    assert all(b["variant_symbols"] == [] for b in rows if b["generation"] == 0)


@pytest.mark.parametrize(
    "case, expected",
    [
        ("original", "only an approved variant"),
        ("same_symbol", "already runs on BTC/USD"),
        ("twice", "already tested on ETH/USD"),
        ("unknown", "is not in the queue"),
        ("not_standard", "not a standard test symbol"),
    ],
)
def test_refusals(tmp_path, case, expected):
    queue = new_queue(tmp_path)
    btc_root, _, variant = _variant_on_btc(queue)
    batch_id, symbol = variant["batch_id"], "ETH/USD"
    if case == "original":
        batch_id = btc_root
    elif case == "same_symbol":
        symbol = "BTC/USD"
    elif case == "twice":
        add_variant_symbol_test(queue, batch_id=batch_id, symbol=symbol)
    elif case == "unknown":
        batch_id = "no-such-batch"
    elif case == "not_standard":
        symbol = "XRP/USD"
    before = len(queue.load()["entries"])
    with pytest.raises(HubQueueConflict, match=expected):
        add_variant_symbol_test(queue, batch_id=batch_id, symbol=symbol)
    assert len(queue.load()["entries"]) == before


def test_the_original_must_be_tested_on_the_symbol_first(tmp_path):
    from app.services.research_hub_queue import add_profile_test

    queue = new_queue(tmp_path)
    root = add_profile_test(queue, profile=PROFILE, symbol="BTC/USD")
    for entry in batch(queue, root["batch_id"]):
        finish(queue, entry)
    proposal = _finish_dev_and_propose(queue, root["batch_id"], value="4")
    first = queue.update(lambda p: append_generation(p, proposal, added_by="test"))
    variant = next(e for e in queue.load()["entries"] if e["id"] == first)
    with pytest.raises(HubQueueConflict, match="test the original strategy on ETH/USD first"):
        add_variant_symbol_test(queue, batch_id=variant["batch_id"], symbol="ETH/USD")


def test_one_active_test_per_lineage_on_the_target_symbol(tmp_path):
    queue = new_queue(tmp_path)
    tests = add_profile_tests(queue, profile=PROFILE)
    btc_root = tests["entries"][0]["batch_id"]
    for entry in batch(queue, btc_root):
        finish(queue, entry)
    proposal = _finish_dev_and_propose(queue, btc_root, value="4")
    first = queue.update(lambda p: append_generation(p, proposal, added_by="test"))
    variant = next(e for e in queue.load()["entries"] if e["id"] == first)
    # The ETH/USD original is still pending: wait until it has finished.
    with pytest.raises(HubQueueConflict, match="still waiting or running"):
        add_variant_symbol_test(queue, batch_id=variant["batch_id"], symbol="ETH/USD")


def test_an_archived_variant_is_not_repeated(tmp_path):
    queue = new_queue(tmp_path)
    _, _, variant = _variant_on_btc(queue)
    for entry in batch(queue, variant["batch_id"]):
        queue.update_entry(entry["id"], {"archived_at": "2026-10-25T00:00:00+00:00"})
    with pytest.raises(HubQueueConflict, match="archived"):
        add_variant_symbol_test(queue, batch_id=variant["batch_id"], symbol="ETH/USD")


def test_strategy_lab_offers_the_same_button(tmp_path, monkeypatch):
    # Strategy Lab's "Vägen till Challenger" shows "Testa på <symbol>" from
    # the same offer as the Research Hub card (the API re-checks it), so the
    # operator does not have to find the variant's card in the hub.
    import app.main as main_module
    from app.main import app
    from tests.test_strategy_lab_api import FakeQueue, FakeRepository, _client

    queue = new_queue(tmp_path)
    _, _, variant = _variant_on_btc(queue)
    for entry in batch(queue, variant["batch_id"]):
        if entry["status"] == "pending":
            finish_on_own_symbol(queue, entry)  # the result names "cand-1"
    repository = FakeRepository()
    page = repository.get_strategy_lab_page

    async def as_cand_1(**kwargs):
        raw = await page(**kwargs)
        raw["identities"][0]["candidate_id"] = "cand-1"
        raw["candidates"][0]["id"] = "cand-1"
        raw["experiments"] = []
        return raw

    repository.get_strategy_lab_page = as_cand_1
    client = _client(monkeypatch, repository, FakeQueue(queue.load()))
    monkeypatch.setattr(main_module, "_add_futures_validations", lambda _s: _noop())
    try:
        response = client.get("/v1/research/strategies")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    [strategy] = response.json()["strategies"]
    rows = {b["batch_id"]: b for b in strategy["research_hub"]["batches"]}
    assert rows[variant["batch_id"]]["variant_symbols"] == [{"symbol": "ETH/USD", "refusal": None}]
    assert rows[variant["batch_id"]]["original_symbols"] == []
    # Both originals are tested: nothing to repeat there.
    originals = [b for k, b in rows.items() if k != variant["batch_id"]]
    assert originals and all(b["variant_symbols"] == [] for b in originals)
    assert all(o["refusal"] == "already_tested" for b in originals for o in b["original_symbols"])


async def _noop():
    return None


def test_an_original_tested_on_one_symbol_offers_the_other(tmp_path):
    # Strategies tested before BTC/USD and ETH/USD ran together: Strategy
    # Lab offers the missing symbol's original test (add_profile_test).
    from app.services.research_hub_queue import add_profile_test, original_symbols

    queue = new_queue(tmp_path)
    root = add_profile_test(queue, profile=PROFILE, symbol="BTC/USD")
    blocks = batch(queue, root["batch_id"])
    assert original_symbols(queue.load(), blocks[0]) == [{"symbol": "ETH/USD", "refusal": None}]
    add_profile_test(queue, profile=PROFILE, symbol="ETH/USD")
    assert original_symbols(queue.load(), blocks[0]) == [{"symbol": "ETH/USD", "refusal": "already_tested"}]
