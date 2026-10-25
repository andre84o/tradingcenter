"""1m in Strategy Lab: a bounded research profile (short separate steps,
short walk-forward windows), closed candles and EMA200 warm-up, and a data
check that never invents candles."""

import asyncio
import importlib.util
from datetime import date
from pathlib import Path

import pytest

from app.config import Settings
from app.services import research_data_check
from app.services.research_evidence_status import touches_holdout
from app.services.research_test_profiles import (
    VALIDATION_BLOCKS,
    VALIDATION_BLOCKS_1M,
    blocks_for,
    MAX_ONE_MINUTE_STEP_DAYS,
    ONE_MINUTE_WALK_FORWARD,
    TEST_STEPS,
    TEST_STEPS_1M,
    ResearchProfileError,
    describe_profiles,
    parse_lab_profile_key,
    profile_entry,
    steps_for,
    validate_profile_entry,
)
from app.services import strategy_lab_discovery as discovery
from app.services.strategy_lab_discovery import DISCOVERY_DATA_END
from app.services.strategy_lab_proposals import approve_and_build, lab_profiles_from
from app.services.strategy_lab_spec import compile_genome
from tests.strategy_lab_fakes import FakeCandidateRepository, FakeLabRepository, stored_proposal

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
USER = {"id": "11111111-1111-4111-8111-111111111111", "email": "operator@example.com"}


def _orchestrator():
    spec = importlib.util.spec_from_file_location("orchestrator_1m", SCRIPTS / "run_research_orchestrator.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _days(step):
    return (date.fromisoformat(step["end"]) - date.fromisoformat(step["start"])).days + 1


def test_one_minute_steps_are_short_separate_and_inside_the_same_boundaries():
    assert [s["kind"] for s in TEST_STEPS_1M] == [s["kind"] for s in TEST_STEPS]
    for previous, step in zip(TEST_STEPS_1M, TEST_STEPS_1M[1:]):
        assert date.fromisoformat(previous["end"]) < date.fromisoformat(step["start"])
    assert all(_days(s) <= MAX_ONE_MINUTE_STEP_DAYS for s in TEST_STEPS_1M)
    # Development and validation end before the holdout; discovery may read
    # them. The 1m holdout step lies inside the holdout.
    assert all(not touches_holdout(s, 1) for s in TEST_STEPS_1M[:2])
    assert TEST_STEPS_1M[1]["end"] <= DISCOVERY_DATA_END
    assert touches_holdout(TEST_STEPS_1M[2], 1)
    assert steps_for(5) is TEST_STEPS and steps_for(1) is TEST_STEPS_1M
    # Research Validation v2: the same verified 1m periods are its blocks
    # (no 1m range is added); the last one is the 1m holdout.
    assert [(b["start"], b["end"]) for b in VALIDATION_BLOCKS_1M] == [
        (s["start"], s["end"]) for s in TEST_STEPS_1M
    ]
    assert blocks_for(1) is VALIDATION_BLOCKS_1M and blocks_for(5) is VALIDATION_BLOCKS


def test_one_minute_walk_forward_reaches_the_minimum_window_count_and_is_valid():
    defaults = Settings()
    wf = ONE_MINUTE_WALK_FORWARD
    for step in TEST_STEPS_1M:
        windows = (_days(step) - wf["train_days"] - wf["embargo_days"]) // wf["test_days"]
        assert windows >= defaults.research_challenger_symbol_min_windows
    # Purge covers the 240-candle feature history at 1m.
    assert wf["purge_minutes"] >= 240
    # The settings accept the override (the runner reads it from env).
    Settings(research_walk_forward_train_days=wf["train_days"], research_walk_forward_test_days=wf["test_days"],
             research_walk_forward_purge_minutes=wf["purge_minutes"],
             research_walk_forward_embargo_days=wf["embargo_days"])


def _built_one_minute():
    proposal = stored_proposal(timeframes=[1], symbols=["BTC/USD"])
    repo, candidates = FakeLabRepository([proposal]), FakeCandidateRepository()
    row = asyncio.run(approve_and_build(repository=repo, candidate_repository=candidates,
                                        proposal_id=proposal["id"], user=USER))
    return row, candidates


def test_a_one_minute_proposal_is_built_and_decides_on_every_closed_candle():
    row, candidates = _built_one_minute()
    built = row["build"]["candidates"][0]
    assert built["timeframe"] == "1m" and built["profile_key"].endswith("-1m")
    genome = next(iter(candidates.rows.values()))["genome"]
    assert genome["research_evaluation_interval_minutes"] == 1
    assert genome["research_history_candles"] >= 200
    warmup = [r for r in genome["rule_spec"]["entry_rules"] if r["feature"] == "ema_200_warmup_complete"]
    assert warmup == [{"timeframe_minutes": 1, "feature": "ema_200_warmup_complete", "operator": "eq", "value": True}]
    parsed = parse_lab_profile_key(built["profile_key"])
    assert parsed["timeframe_minutes"] == 1 and parsed["intelligence_poll_seconds"] == 900


def test_one_minute_queue_entries_use_the_short_steps_and_cannot_be_widened():
    row, _ = _built_one_minute()
    profiles = lab_profiles_from([row])
    key = next(iter(profiles))
    lab = [p for p in describe_profiles(profiles) if p["source"] == "strategy_lab"][0]
    assert [(s["start"], s["end"]) for s in lab["steps"]] == [(s["start"], s["end"]) for s in TEST_STEPS_1M]
    for step in range(3):
        entry = profile_entry(key, symbol="BTC/USD", step=step, existing_ids=set(), lab_profiles=profiles)
        assert entry["test_period"] == {"start": TEST_STEPS_1M[step]["start"], "end": TEST_STEPS_1M[step]["end"]}
        assert entry["walk_forward"] == ONE_MINUTE_WALK_FORWARD
        validate_profile_entry(entry)
    entry = profile_entry(key, symbol="BTC/USD", existing_ids=set(), lab_profiles=profiles)
    for change in (
        {"test_period": {"start": "2020-01-01", "end": "2021-12-31"}},  # a two-year 1m run
        {"walk_forward": None},
        {"walk_forward": {**ONE_MINUTE_WALK_FORWARD, "test_days": 90}},
    ):
        with pytest.raises(ResearchProfileError):
            validate_profile_entry({**entry, **change})
    # Other timeframes may not carry 1m windows.
    other = profile_entry("trend-following", symbol="BTC/USD", existing_ids=set())
    assert "walk_forward" not in other
    with pytest.raises(ResearchProfileError):
        validate_profile_entry({**other, "walk_forward": ONE_MINUTE_WALK_FORWARD})


def test_the_robot_runs_a_one_minute_entry_with_its_own_windows_only():
    orchestrator = _orchestrator()
    row, _ = _built_one_minute()
    profiles = lab_profiles_from([row])
    entry = profile_entry(next(iter(profiles)), symbol="BTC/USD", existing_ids=set(), lab_profiles=profiles)
    runner = {"evaluation_interval_minutes": 1, "signal_interval_minutes": 1}
    env = orchestrator.entry_environment(entry, runner, base={})
    assert env["RESEARCH_VALIDATION_START_DATE"] == "2023-09-01"
    assert env["RESEARCH_WALK_FORWARD_TRAIN_DAYS"] == "7"
    assert env["RESEARCH_WALK_FORWARD_TEST_DAYS"] == "2"
    assert env["RESEARCH_WALK_FORWARD_PURGE_MINUTES"] == "240"
    assert env["RESEARCH_WALK_FORWARD_EMBARGO_DAYS"] == "0"
    assert env["INTELLIGENCE_POLL_SECONDS"] == "900"
    assert orchestrator._window_test_days(entry) == 2
    assert set(orchestrator.WALK_FORWARD_ENV.values()) <= set(orchestrator.ENV_KEYS)
    other = profile_entry("trend-following", symbol="BTC/USD", existing_ids=set())
    plain = orchestrator.entry_environment(other, {"signal_interval_minutes": 1440}, base={})
    assert not any(key in plain for key in orchestrator.WALK_FORWARD_ENV.values())


def test_missing_one_minute_history_blocks_1m_with_a_reason(monkeypatch):
    calls = []

    async def check(*, database_url, exchange, symbols, timeframes, start, end):
        calls.append((tuple(timeframes), start, end))

        def row(symbol, interval):
            if interval == 1 and symbol == "ETH/USD":
                return {"ok": False, "reason": "no_candles", "count": 0, "expected": 87840}
            return {"ok": True}
        return {"per_symbol": {s: {str(i): row(s, i) for i in (1, 5)} for s in symbols}}

    monkeypatch.setattr(research_data_check, "check_entry_data", check)
    result = asyncio.run(discovery.testable_symbols_by_timeframe(
        database_url="x", exchange="kraken", symbols=["BTC/USD", "ETH/USD"], timeframes=[1, 5]))
    assert result["1"]["testable"] == ["BTC/USD"]
    assert result["1"]["missing"] == ["ETH/USD 1m"]
    assert result["1"]["reasons"]["ETH/USD 1m"] == "block 1 2023-09-01..2023-10-31: no_candles (0/87840 candles)"
    # The 5m list does not inherit the 1m gap.
    assert result["5"] == {"testable": ["BTC/USD", "ETH/USD"], "missing": [], "reasons": {}}
    # 1m is checked on its own short periods only, never on the two-year steps.
    assert {(c[1], c[2]) for c in calls if c[0] == (1,)} == {(s["start"], s["end"]) for s in TEST_STEPS_1M}
    assert {(c[1], c[2]) for c in calls if c[0] == (5,)} == {(b["start"], b["end"]) for b in VALIDATION_BLOCKS}


def test_compile_genome_never_reads_an_unclosed_candle_setting():
    # The 1m genome only lowers the research cadence; the replay still reads
    # closed candles (no intrabar or look-ahead field is set).
    proposal = stored_proposal(timeframes=[1], symbols=["BTC/USD"])
    genome = compile_genome(proposal["spec"], timeframe=1, lineage="strategy-lab-000000000001")
    assert not any("intrabar" in k or "lookahead" in k or "open_candle" in k for k in genome)
    assert genome["cooldown_minutes"] == 1


def test_an_archived_strategy_leaves_the_research_hub_picker():
    row, _ = _built_one_minute()
    profiles = lab_profiles_from([row])
    assert len(profiles) == 1
    candidate_id = str(next(iter(profiles.values()))["candidate_id"])
    assert lab_profiles_from([row], archived={candidate_id}) == {}
    assert lab_profiles_from([row], archived={"someone-else"}) == profiles
