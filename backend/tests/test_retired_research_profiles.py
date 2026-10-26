"""A retired research profile keeps its stored tests readable.

The queue validates every stored entry against its profile, so deleting a
profile that has tests made the whole queue unreadable: every
/v1/research/queue request answered 503 on 7d7e459a (2026-10-26, the
RSI-band versions of Bearish Trend v3 + 1d regime, whose 30-70 version had
eight completed blocks). Retired profiles stay defined, are hidden from the
picker and refuse new tests.
"""
import json

import pytest

import app.services.research_test_profiles as rtp
from app.services.research_hub_queue import add_profile_tests
from app.services.research_queue import QUEUE_VERSION, Queue
from app.services.research_test_profiles import (
    PROFILES,
    ResearchProfileError,
    describe_profiles,
    is_retired_profile,
    validation_batch_entries,
)

RETIRED = ("futures-short-bearish-trend-4h-v3-regime",
           "futures-short-bearish-trend-4h-v3-regime-aggressive")


def _stored_batch(monkeypatch, key, symbol="BTC/USD"):
    # Entries as they were queued before the profile was retired.
    with monkeypatch.context() as m:
        m.setattr(rtp, "_refuse_retired", lambda key: None)
        entries = validation_batch_entries(key, symbol=symbol, existing_ids=set())
    for entry in entries:
        entry.update(status="completed", added_at="2026-10-26T08:34:00+00:00",
                     added_by="research-hub", finished_at="2026-10-26T09:42:00+00:00")
    return entries


def test_the_retired_profiles_are_kept_and_marked():
    for key in RETIRED:
        assert PROFILES[key]["retired"] is True and is_retired_profile(key)
    assert not is_retired_profile("futures-short-bearish-pullback-4h-rsi70")
    assert not is_retired_profile(None) and not is_retired_profile("no-such-profile")


def test_a_queue_with_a_retired_profiles_finished_tests_loads(tmp_path, monkeypatch):
    queue = Queue(tmp_path / "queue.json")
    entries = _stored_batch(monkeypatch, RETIRED[0])
    (tmp_path / "queue.json").write_text(json.dumps({"version": QUEUE_VERSION, "entries": entries}))
    payload = queue.load()
    assert [e["profile"] for e in payload["entries"]] == [RETIRED[0]] * len(entries)
    # And a new test of another profile can still be added to that queue.
    added = add_profile_tests(queue, profile="futures-short-bearish-pullback-4h-rsi70")
    assert added
    assert any(e["profile"] == "futures-short-bearish-pullback-4h-rsi70"
               for e in queue.load()["entries"])


def test_a_retired_profile_is_hidden_and_refuses_new_tests(tmp_path):
    shown = {p["key"] for p in describe_profiles()}
    assert not shown & set(RETIRED)
    assert "futures-short-bearish-pullback-4h-rsi70" in shown
    queue = Queue(tmp_path / "queue.json")
    for key in RETIRED:
        with pytest.raises(ResearchProfileError, match="retired"):
            add_profile_tests(queue, profile=key)
        with pytest.raises(ResearchProfileError, match="retired"):
            validation_batch_entries(key, symbol="BTC/USD", existing_ids=set())
    assert queue.load()["entries"] == []
