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
    # These tests cover discovery itself on short timeframes; the owner's
    # research brief has its own tests (test_strategy_lab_brief.py).
    values = dict(strategy_lab_discovery_enabled=True, strategy_lab_research_brief="")
    values.update(changes)
    return Settings(_env_file=None, **values)


class Reader:
    async def research_results(self, **kwargs):
        # A failed EMA200 trend test on BTC/USD 5m: research focus F1 is
        # trend on BTC/USD 5m and R1 is its contradicting evidence.
        return [{
            "id": "e1", "name": "EMA trend BTC", "symbol": "BTC/USD", "lineage": "ema-trend-v2-5m",
            "strategy_type": "research_rule_spec_v1", "evaluation_start": "2020-01-01",
            "evaluation_end": "2021-12-31", "candidate_title": "EMA trend v2",
            "summary": {"strategy": {"trade_count": 41, "compound_return_pct": -4.21, "win_rate_pct": 38.0},
                        "evidence_level": "REJECTED", "evidence_level_detail": {"reason": "negative return"}},
            "entry_rules": [{"feature": "lab_close_price_gt_ema_200", "operator": "eq", "value": True, "timeframe_minutes": 5}],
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
    assert row["supporting_evidence"][0]["item"]["strategy"] == "EMA trend v2"
    assert row["thesis"]["market_problem"].startswith("Trendföljande") and row["autopilot_eligible"] is True
    assert row["focus"]["family"] == "trend" and {r["ref"] for r in row["knowledge_refs"]} == {"R1"}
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
    three = [raw_proposal(name=f"Idé {n}", risk={"stop": {"type": "atr", "atr_multiple": 2},
                                                 "take_profit_rr": 2, "max_hold_hours": h})
             for n, h in ((1, 24), (2, 48), (3, 72))]
    discover(repo, Providers([answer(*three)]), cfg=settings(strategy_lab_max_proposals_per_run=2))
    assert len(repo.rows) == 2


def test_duplicates_and_revisits():
    existing = stored_proposal()
    repo = FakeLabRepository([existing])
    outcome = discover(repo, Providers([answer(raw_proposal(name="Samma igen"))]))
    assert outcome["duplicates"] == 1 and len(repo.rows) == 1  # exact spec: nothing stored
    # The same idea on another timeframe is stored as a duplicate of it.
    outcome = discover(repo, Providers([answer(raw_proposal(timeframes=[5, 15], symbols=["BTC/USD"]))]), force=True)
    dup = [r for r in repo.rows.values() if r["status"] == "duplicate"]
    assert len(dup) == 1 and dup[0]["duplicate_of"] == existing["id"]
    # A failed idea may come back only with what changed.
    repo.rows[existing["id"]]["status"] = "rejected"
    revisit = raw_proposal(timeframes=[5, 60], symbols=["BTC/USD"],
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
        (lambda r: setattr(r, "cost_today", Decimal("0.50")), "strategy_lab_budget"),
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
    assert pack["holdout_excluded"] == HOLDOUT and pack["data_until"] == "2024-12-31"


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
            return not (symbol == "ETH/USD" and interval == 5 and start == "2025-01-01")
        return {"per_symbol": {s: {str(i): {"ok": ok(s, i)} for i in (5, 15, 60)} for s in symbols}}

    monkeypatch.setattr(research_data_check, "check_entry_data", check)
    universe = asyncio.run(testable_universe(
        database_url="x", exchange="kraken", symbols=["BTC/USD", "ETH/USD", "DOGE/USD"], timeframes=[5, 30, 60]))
    assert universe["symbols"] == {"BTC/USD": [5, 30, 60], "ETH/USD": [5, 30, 60]}
    assert universe["holdout_covered"]["ETH/USD"] == [30, 60]  # 5m holdout missing
    assert "DOGE/USD 5m" in universe["not_testable"]


# --- AI cost cap: reserve the maximum before the call ------------------------

from app.services.strategy_lab_discovery import call_max_cost_usd  # noqa: E402


def _max_cost(repo):
    return Decimal(str(repo.runs[-1].get("reserved_cost_usd", 0)))


def test_call_is_refused_when_its_maximum_cost_does_not_fit():
    repo, providers = FakeLabRepository(), Providers([answer()])
    # Spent today leaves less than one call's conservative maximum.
    repo.cost_today = Decimal("0.4999")
    outcome = discover(repo, providers)
    assert outcome["status"] == "skipped" and "strategy_lab_budget" in outcome["reason"]
    assert "may cost up to" in outcome["reason"]
    assert not providers.calls


def test_reservation_is_released_after_a_recorded_call():
    repo, providers, recorded = FakeLabRepository(), Providers([answer()]), []
    discover(repo, providers, recorded=recorded)
    run = repo.runs[0]
    assert repo.reservations == 1
    assert run["reserved_cost_usd"] == 0 and run.get("unsettled_cost_usd", 0) == 0
    assert recorded == [(AI_USAGE_PURPOSE, Decimal("0.0025"))]


def test_a_failed_call_keeps_its_reservation_counted_as_spent():
    repo = FakeLabRepository()
    outcome = discover(repo, Providers([ProviderCallError("timeout")]))
    assert outcome["status"] == "failed"
    run = repo.runs[0]
    assert run["reserved_cost_usd"] == 0
    assert run["unsettled_cost_usd"] > 0  # possible charge never forgotten
    assert asyncio.run(repo.ai_budget_used_today(purpose_prefix="strategy_lab:")) == run["unsettled_cost_usd"]


def test_a_global_budget_block_releases_the_reservation():
    repo = FakeLabRepository()
    outcome = discover(repo, Providers([AIBudgetExceededError("global daily limit")]))
    assert outcome["status"] == "skipped" and outcome["reason"] == "ai_budget_blocked"
    run = repo.runs[0]
    assert run["reserved_cost_usd"] == 0 and run.get("unsettled_cost_usd", 0) == 0


def test_the_retry_needs_its_own_reservation():
    probe = Providers([answer()])
    discover(FakeLabRepository(), probe)
    one_call = call_max_cost_usd(probe.calls[0]["prompt"])
    repo = FakeLabRepository()
    providers = Providers([("{not json", "stop"), answer()])

    async def record(result, purpose):  # what ai_usage would hold
        repo.cost_today += Decimal(str(result.estimated_cost_usd))

    # Room for one maximum plus half of the first call's real cost: after
    # the first call is recorded, a second maximum no longer fits.
    cfg = settings(strategy_lab_daily_cost_limit_usd=float(one_call + Decimal("0.00125")))
    outcome = asyncio.run(run_discovery(
        settings=cfg, repository=repo, reader=Reader(), providers=providers,
        queue_payload=None, universe_loader=universe_loader, record_usage=record,
    ))
    assert len(providers.calls) == 1
    assert outcome["status"] == "failed" and outcome["reason"] == "unreadable_ai_answer"
    assert asyncio.run(repo.ai_budget_used_today(purpose_prefix="strategy_lab:")) <= Decimal(
        str(cfg.strategy_lab_daily_cost_limit_usd))


def test_maximum_cost_uses_the_full_output_budget_and_peak_rates():
    from app.ai.catalog import estimate_cost_usd, max_cost_usd, max_input_tokens_for

    spec = get_model_spec(DISCOVERY_ROLE)
    prompt = "ÅÄÖ" * 1000
    assert max_input_tokens_for(prompt) == len(prompt.encode("utf-8"))
    bound = max_cost_usd(spec=spec, input_tokens=10_000)
    for hour in range(24):
        at = datetime(2026, 1, 5, hour, tzinfo=timezone.utc)
        real = estimate_cost_usd(spec=spec, input_tokens=10_000, output_tokens=spec.max_output_tokens, at=at)
        assert real <= bound
    assert call_max_cost_usd(prompt) > 0


# --- holdout leakage --------------------------------------------------------


def test_no_result_reaching_the_holdout_enters_the_evidence():
    queue = {"entries": [
        {"profile": "strategy-lab-aaaaaaaaaaaa-v1-5m", "step": 1, "result": {"per_symbol": {}},
         "test_period": {"start": "2022-01-01", "end": "2023-12-31"}, "status": "completed"},
        # A step-1 label on a period that reaches the holdout must not leak.
        {"profile": "strategy-lab-bbbbbbbbbbbb-v1-1m", "step": 1, "result": {"per_symbol": {}},
         "test_period": {"start": "2023-11-01", "end": "2024-02-29"}, "status": "completed"},
        {"profile": "strategy-lab-cccccccccccc-v1-5m", "step": 2, "result": {"per_symbol": {}},
         "test_period": {"start": "2024-01-01", "end": "2026-06-30"}, "status": "completed"},
    ]}
    periods = [r["period"] for r in lab_results(queue)]
    assert periods == [["2022-01-01", "2023-12-31"]]


def test_undated_knowledge_verdicts_are_not_evidence():
    import inspect

    source = inspect.getsource(PostgresDiscoveryEvidenceReader.verdicts)
    assert "evidence_period_end is not null" in source
    assert "evidence_period_end is null or" not in source


def test_a_completed_run_records_the_holdout_filter_version():
    from app.services.research_evidence_status import HOLDOUT_FILTER_VERSION

    repo = FakeLabRepository()
    discover(repo, Providers([answer()]))
    summary = repo.runs[0]["evidence_summary"]
    assert summary["holdout_filter_version"] == HOLDOUT_FILTER_VERSION
    assert summary["data_until"] == DISCOVERY_DATA_END
