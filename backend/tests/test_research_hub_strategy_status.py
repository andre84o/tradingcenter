"""The Research Hub learns each test's strategy status (validated,
challenger, …) from the same lookup as its name, so it can drop the
full-validation button and move validated strategies to their own view."""

from __future__ import annotations

from app.services.research_hub_queue import add_profile_test, queue_jobs
from tests.test_research_validation_v2 import PROFILE, batch, finish, new_queue


def test_queue_jobs_carry_the_candidate_status(tmp_path):
    queue = new_queue(tmp_path)
    root = add_profile_test(queue, profile=PROFILE, symbol="BTC/USD")
    for entry in batch(queue, root["batch_id"]):
        finish(queue, entry)  # the fixture's results carry candidate "cand-1"
    names = {"cand-1": {"full_name": "Kerstin Nyström", "strategy_number": 280, "status": "validated"}}

    jobs = queue_jobs(queue.load(), names=names)

    assert {j["strategy_status"] for j in jobs} == {"validated"}
    assert {j["strategy_full_name"] for j in jobs} == {"Kerstin Nyström"}
    # Unknown candidate (or no database): no status, nothing hidden.
    assert {j["strategy_status"] for j in queue_jobs(queue.load())} == {None}
