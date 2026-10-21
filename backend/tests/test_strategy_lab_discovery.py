"""Strategy Lab discovery with mocked DeepSeek answers (no API cost)."""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.ai.budget import AIBudgetExceededError
from app.ai.catalog import get_model_spec
from app.ai.providers import ProviderCallError, ProviderResult
from app.config import Settings
from app.services.strategy_lab_discovery import (
    AI_USAGE_PURPOSE,
    DISCOVERY_DATA_END,
    DISCOVERY_ROLE,
    HOLDOUT,
    PostgresDiscoveryEvidenceReader,
    build_evidence_pack,
    check_duplicate,
    lab_results,
    market_regimes,
    run_discovery,
)
from app.services.strategy_lab_spec import normalize_proposal
from tests.strategy_lab_fakes import UNIVERSE, FakeLabRepository, raw_proposal, stored_proposal


def settings(**changes):
    values = dict(strategy_lab_discovery_enabled=True)
    values.update(changes)
    return Settings(_env_file=None, **values)


class Reader:
    async def research_results(self):
        return [{
            "id": "e1", "name": "Breakout BTC", "symbol": "BTC/USD", "lineage": "breakout-trend-v2-1h",
            "strategy_type": "research_rule_spec_v1", "evaluation_start": "2020-01-01",
            "evaluation_end": "2021-12-31", "candidate_title": "Breakout trend v2",
            "summary": {"strategy": {"trade_count": 41, "compound_return_pct": -4.21, "win_rate_pct": 38.0},
                        "evidence_level": "REJECTED", "evidence_level_detail": {"reason": "negative return"}},
            "entry_rules": [{"feature": "bollinger_breakout_up", "operator": "eq", "value": True, "timeframe_minutes": 60}],
            "exit_rules": [],
        }]

    async def verdicts(self):
        return [{"subject_key": "strategy_family:mean-reversion-60m", "evidence_state": "TESTED_NOT_SUPPORTED",
                 "effect_direction": "negative", "claim": {"verdict": "no edge"}}]

    async def hypotheses(self):
        return []

    async def paper_learning(self):
        return []

    async def daily_candles(self, *, symbol):
        return []


async def universe_loader(symbols, timeframes):
    return {"symbols": UNIVERSE, "holdout_covered": UNIVERSE, "not_testable": []}


class Providers:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    async def call(self, **kwargs):
        self.calls.append(kwargs)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        text, finish = (answer if isinstance(answer, tuple) else (answer, "stop"))
        return ProviderResult(
            role=kwargs["role"], provider="deepseek", model="deepseek-flash", text=text,
            input_tokens=9000, output_tokens=1500, cached_tokens=0, search_queries=0,
            source_urls=[], estimated_cost_usd=Decimal("0.0025"), finish_reason=finish,
        )


def answer(*proposals, lessons=None):
    return json.dumps({"lessons": lessons or [], "proposals": list(proposals)}, ensure_ascii=False)


def discover(repo, providers, *, cfg=None, queue=None, force=False, recorded=None):
    async def record(result, purpose):
        if recorded is not None:
            recorded.append((purpose, result.estimated_cost_usd))

    return asyncio.run(run_discovery(
        settings=cfg or settings(), repository=repo, reader=Reader(), providers=providers,
        queue_payload=queue, universe_loader=universe_loader, record_usage=record, force=force,
    ))


def test_role_uses_deepseek_and_the_discovery_flag_is_its_kill_switch():
    spec = get_model_spec(DISCOVERY_ROLE)
    assert (spec.provider, spec.model) == ("deepseek", "deepseek-flash")
    assert Settings(_env_file=None).ai_role_enabled(DISCOVERY_ROLE) is False
    assert settings().ai_role_enabled(DISCOVERY_ROLE) is True
    with pytest.raises(ValueError):
        Settings(_env_file=None, strategy_lab_max_proposals_per_run=50)


def test_disabled_discovery_makes_no_call_and_no_run():
    repo, providers = FakeLabRepository(), Providers([])
    outcome = discover(repo, providers, cfg=settings(strategy_lab_discovery_enabled=False))
    assert outcome["status"] == "disabled" and not repo.runs and not providers.calls


def test_a_valid_answer_becomes_a_stored_proposal_with_its_cost_recorded():
    repo, providers, recorded = FakeLabRepository(), Providers([answer(raw_proposal(why="R1 förlorade 4,21 % i svag trend."),
                                                                         lessons=[{"ref": "R1", "worked": "x", "failed": "y", "next": "z"}])]), []
    outcome = discover(repo, providers, recorded=recorded)
    assert outcome["status"] == "completed" and len(outcome["created"]) == 1
    row = next(iter(repo.rows.values()))
    assert row["status"] == "proposed"
    assert row["supporting_evidence"][0]["item"]["strategy"] == "Breakout trend v2"
    assert recorded == [(AI_USAGE_PURPOSE, Decimal("0.0025"))]
    run = repo.runs[0]
    assert run["status"] == "completed" and run["ai_calls"] == 1 and run["proposals_created"] == 1
    assert run["lessons"][0]["ref"] == "R1"
    prompt = providers.calls[0]["prompt"]
    assert "[KATALOG]" in prompt and "JSON" in prompt and "R1" in prompt
    assert HOLDOUT["start"] not in prompt.split("[EVIDENS]")[1].split("holdout_excluded")[0]


def test_invalid_and_invented_proposals_are_counted_not_stored():
    bad = [
        raw_proposal(direction="short"),
        raw_proposal(name="Påhittad vinst", why="Gav 55 % per år enligt R1."),
        raw_proposal(name="Utan evidens", supporting_evidence=[]),
    ]
    repo = FakeLabRepository()
    outcome = discover(repo, Providers([answer(*bad)]), cfg=settings(strategy_lab_max_proposals_per_run=5))
    assert outcome["status"] == "completed" and not repo.rows
    assert {i["code"] for i in outcome["invalid"]} == {
        "outside_trading_model", "unsupported_numeric_claim", "no_supporting_evidence"}


def test_only_max_proposals_per_run_are_considered():
    repo = FakeLabRepository()
    three = [raw_proposal(name=f"Idé {n}", timeframes=[t]) for n, t in ((1, 5), (2, 15), (3, 60))]
    discover(repo, Providers([answer(*three)]), cfg=settings(strategy_lab_max_proposals_per_run=2))
    assert len(repo.rows) == 2


def test_duplicates_and_revisits():
    existing = stored_proposal()
    repo = FakeLabRepository([existing])
    outcome = discover(repo, Providers([answer(raw_proposal(name="Samma igen"))]))
    assert outcome["duplicates"] == 1 and len(repo.rows) == 1  # exact spec: nothing stored
    # The same idea on another timeframe is stored as a duplicate of it.
    outcome = discover(repo, Providers([answer(raw_proposal(timeframes=[15], symbols=["BTC/USD"]))]), force=True)
    dup = [r for r in repo.rows.values() if r["status"] == "duplicate"]
    assert len(dup) == 1 and dup[0]["duplicate_of"] == existing["id"]
    # A failed idea may come back only with what changed.
    repo.rows[existing["id"]]["status"] = "rejected"
    revisit = raw_proposal(timeframes=[60], symbols=["BTC/USD"],
                           revisit={"ref": "L1", "what_changed": "Ny evidens R1 visar svag trend."})
    discover(repo, Providers([answer(revisit)]), force=True)
    assert any(r["status"] == "proposed" and r["revisit"] for r in repo.rows.values())


def test_same_rules_as_an_existing_research_candidate_are_not_proposed():
    normalized = normalize_proposal(raw_proposal(), universe=UNIVERSE, evidence_refs={"R1"})
    candidate = {"id": "c1", "title": "Old", "status": "rejected",
                 "entry_rules": [{"feature": "lab_close_price_gt_ema_200", "operator": "eq", "value": True},
                                 {"feature": "rsi_14", "operator": "between", "value": [55, 70]},
                                 {"feature": "ema_200_warmup_complete", "operator": "eq", "value": True}],
                 "exit_rules": [{"feature": "rsi_14", "operator": "lt", "value": 45}]}
    assert check_duplicate(normalized, proposals=[], candidates=[candidate])["kind"] == "same_rules_as_candidate"
    similar = dict(candidate, exit_rules=[])
    assert check_duplicate(normalized, proposals=[], candidates=[similar])["kind"] == "similar"


@pytest.mark.parametrize(
    "setup, reason",
    [
        (lambda r: r.rows.update({p["id"]: p for p in [stored_proposal(name=f"Plan {n}", timeframes=[t])
                                                        for n, t in ((1, 5), (2, 15))]}), "wait for the operator"),
        (lambda r: setattr(r, "cost_today", Decimal("0.50")), "spend today"),
    ],
)
def test_gates_skip_without_calling_the_ai(setup, reason):
    repo, providers = FakeLabRepository(), Providers([])
    setup(repo)
    outcome = discover(repo, providers, cfg=settings(strategy_lab_max_open_proposals=2))
    assert outcome["status"] == "skipped" and reason in outcome["reason"] and not providers.calls


def test_interval_and_unchanged_evidence_prevent_repeated_analyses():
    repo = FakeLabRepository()
    discover(repo, Providers([answer()]))
    assert discover(repo, Providers([]))["status"] == "not_due"
    repo.runs[0]["started_at"] -= timedelta(days=2)
    outcome = discover(repo, Providers([]))
    assert outcome["status"] == "skipped" and "unchanged" in outcome["reason"]


def test_one_discovery_at_a_time():
    repo = FakeLabRepository()
    repo.runs.append({"id": "x", "status": "running", "started_at": datetime.now(timezone.utc)})
    assert discover(repo, Providers([]))["status"] == "busy"


def test_unreadable_answer_is_retried_once_then_fails():
    repo = FakeLabRepository()
    providers = Providers([("{not json", "stop"), ('{"proposals": [', "length")])
    outcome = discover(repo, providers)
    assert outcome["status"] == "failed" and len(providers.calls) == 2
    assert repo.runs[0]["ai_calls"] == 2 and repo.runs[0]["estimated_cost_usd"] == Decimal("0.0050")


def test_budget_block_and_provider_errors_are_recorded_not_raised():
    repo = FakeLabRepository()
    blocked = discover(repo, Providers([AIBudgetExceededError("daily limit")]))
    assert blocked["status"] == "skipped" and blocked["reason"] == "ai_budget_blocked"
    failed = discover(repo, Providers([ProviderCallError("HTTP 500")]), force=True)
    assert failed["status"] == "failed" and repo.runs[-1]["error"].startswith("ProviderCallError")


def test_lab_results_never_include_the_holdout_step():
    entries = [
        {"profile": "strategy-lab-aaaaaaaaaaaa-v1-5m", "step": step, "status": "completed",
         "test_period": {"start": "2020-01-01", "end": "2021-12-31"},
         "result": {"per_symbol": {"BTC/USD": {"trade_count": 3}}}}
        for step in (0, 1, 2)
    ]
    assert [r["step"] for r in lab_results({"entries": entries})] == [0, 1]


def test_market_regimes_stop_at_the_discovery_data_end():
    start = datetime(2019, 6, 1, tzinfo=timezone.utc)
    candles = [{"open_time": start + timedelta(days=n), "close": 100 + n * 0.1} for n in range(1700)]
    years = [row["year"] for row in market_regimes(candles)]
    assert years[0] == 2020 and years[-1] == int(DISCOVERY_DATA_END[:4])


def test_evidence_pack_cites_ids_and_excludes_the_holdout():
    pack = build_evidence_pack(
        universe={"symbols": UNIVERSE}, research=asyncio.run(Reader().research_results()),
        verdicts=[], hypotheses=[], paper=[], regimes={}, lab=[], previous=[],
    )
    assert set(pack["evidence"]) == {"R1"}
    assert pack["holdout_excluded"] == HOLDOUT and pack["data_until"] == "2023-12-31"


def test_reader_queries_stop_before_the_holdout(monkeypatch):
    captured = []

    async def rows(self, sql, params):
        captured.append(params)
        return []

    monkeypatch.setattr(PostgresDiscoveryEvidenceReader, "_rows", rows)
    reader = PostgresDiscoveryEvidenceReader(database_url="postgresql://x", exchange="kraken")
    asyncio.run(reader.research_results())
    asyncio.run(reader.verdicts())
    asyncio.run(reader.hypotheses())
    asyncio.run(reader.paper_learning())
    assert [p[0] for p in captured[:3]] == [DISCOVERY_DATA_END] * 3
    assert captured[3][0] == HOLDOUT["end"]  # PAPER findings only after the holdout


def test_testable_universe_needs_in_sample_and_out_of_sample_data(monkeypatch):
    from app.services import research_data_check
    from app.services.strategy_lab_discovery import testable_universe

    async def check(*, database_url, exchange, symbols, timeframes, start, end):
        def ok(symbol, interval):
            if symbol == "DOGE/USD" and start == "2020-01-01":
                return False  # no early DOGE history
            return not (symbol == "ETH/USD" and interval == 5 and start == "2024-01-01")
        return {"per_symbol": {s: {str(i): {"ok": ok(s, i)} for i in (5, 15, 60)} for s in symbols}}

    monkeypatch.setattr(research_data_check, "check_entry_data", check)
    universe = asyncio.run(testable_universe(
        database_url="x", exchange="kraken", symbols=["BTC/USD", "ETH/USD", "DOGE/USD"], timeframes=[5, 30, 60]))
    assert universe["symbols"] == {"BTC/USD": [5, 30, 60], "ETH/USD": [5, 30, 60]}
    assert universe["holdout_covered"]["ETH/USD"] == [30, 60]  # 5m holdout missing
    assert "DOGE/USD 5m" in universe["not_testable"]
