"""The whole knowledge-driven research chain against PostgreSQL, with a
small synthetic research source and a mocked DeepSeek (no API cost):

book rule (research source) -> discovery retrieves it (owner allow-list)
-> AI thesis citing the book -> validated proposal with provenance
-> autopilot approves and builds (no click) -> step 0 queued
-> Test-Robot result -> Research Learning record (once)
-> autopilot queues the next period -> next discovery reads the learning
and the Knowledge Bank regime result -> unchanged knowledge costs nothing.

PAPER, Risk Guard, execution and LIVE tables are checked to be untouched.
Skipped without TEST_DATABASE_URL."""

import asyncio
import importlib.util
import json
import os
import random
import re
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb

from app.ai.providers import ProviderCallError, ProviderResult
from app.config import Settings
from app.services.knowledge_repository import PostgresKnowledgeRepository
from app.services.research_hub_queue import queue_jobs
from app.services.research_queue import Queue
from app.services.strategy_candidate_repository import PostgresStrategyCandidateRepository
from app.services.strategy_lab_autopilot import run_autopilot
from app.services.strategy_lab_discovery import PostgresDiscoveryEvidenceReader, run_discovery
from app.services.strategy_lab_learning import record_learnings
from app.services.strategy_lab_proposals import PostgresStrategyLabRepository

DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not set")
SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
UNIVERSE = {"BTC/USD": [15]}
GUARDED_TABLES = ("trades", "risk_evaluations", "execution_orders", "paper_strategy_activations",
                  "agent_strategy_assignments", "challengers")


def run(coro):
    return asyncio.run(coro)


def _orchestrator():
    spec = importlib.util.spec_from_file_location("orchestrator_chain", SCRIPTS / "run_research_orchestrator.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def insert_book(conn, *, owner, title, quote):
    source_id, candidate_id = uuid4(), uuid4()
    conn.execute(
        """insert into public.research_sources (id, owner_user_id, source_type, title, status,
               retention_mode, content_sha256, metadata)
           values (%s, %s, 'document', %s, 'completed', 'keep_source', %s, %s)""",
        (source_id, owner, title, sha256(title.encode()).hexdigest(),
         Jsonb({"document": {"format": "pdf", "title": title, "author": "Test Author"}})),
    )
    conn.execute(
        """insert into public.strategy_candidates (id, origin_type, research_source_id, title, strategy_type,
               lineage, hypothesis, genome, evidence, status)
           values (%s, 'research_source', %s, %s, 'research_rule_spec_v1', %s, %s, %s, %s, 'draft')""",
        (candidate_id, source_id, f"{title}: volume breakout", "research-video-" + candidate_id.hex[:12],
         Jsonb({"statement": "A breakout on high volume tends to continue."}),
         Jsonb({"rule_spec": {"entry_rules": [
             {"feature": "bollinger_breakout_up", "operator": "eq", "value": True, "timeframe_minutes": 15},
             {"feature": "volume_ratio_20", "operator": "gte", "value": 2, "timeframe_minutes": 15}],
             "exit_rules": []}}),
         Jsonb({"kind": "source_rule", "citations": [{"segment_index": 4, "quote": quote,
                "evidence_type": "source_text", "locator": {"pdf": {"page_start": 88, "page_end": 90},
                                                             "heading_path": ["Breakouts"]}}],
                "parameters_missing": []})),
    )
    conn.commit()
    return source_id, candidate_id


def _section(prompt, name):
    match = re.search(rf"\[{name}\](.*)\n", prompt)
    return json.loads(match.group(1)) if match else None


class ThesisProviders:
    """A DeepSeek double that answers from what the prompt actually shows:
    it cites the S item of the allowed book, answers the breakout focus and
    names that focus's contradicting evidence."""

    def __init__(self, book_title, *, fail=False, exit_rsi=45):
        self.book_title = book_title
        self.exit_rsi = exit_rsi
        self.prompts = []
        self.fail = fail

    async def call(self, **kwargs):
        prompt = kwargs["prompt"]
        self.prompts.append(prompt)
        if self.fail:
            raise ProviderCallError("HTTP 503")
        evidence = json.loads(prompt.split("[EVIDENS]")[1].split("\n[TIDIGARE]")[0])["evidence"]
        focus = next(f for f in _section(prompt, "FOKUS") if f["family"] == "breakout")
        contra = (_section(prompt, "MOTSTRID") or {}).get(focus["id"]) or []
        book = next(ref for ref, item in evidence.items() if ref.startswith("S") and item.get("source") == self.book_title)
        quote = evidence[book]["citations"][0]["quote"]
        proposal = {
            "focus": focus["id"], "name": "Volymbekräftad breakout",
            "summary": "Köper utbrott över övre Bollinger-bandet när volymen är hög. Otestad hypotes.",
            "why": f"{book} beskriver volymbekräftade utbrott; inget test finns ännu.",
            "symbols": ["BTC/USD"], "timeframes": [15],
            "entry_rules": [{"feature": "bollinger_breakout_up", "operator": "eq", "value": True},
                            {"feature": "volume_ratio_20", "operator": "gte", "value": 2}],
            "exit_rules": [{"feature": "rsi_14", "operator": "lt", "value": self.exit_rsi}],
            "risk": {"stop": {"type": "atr", "atr_multiple": 2}, "take_profit_rr": 2, "max_hold_hours": 24},
            "market_conditions": {"intended": ["trendstart"], "risky": ["sidledes"]},
            "supporting_evidence": [{"ref": book, "note": "bokens regel", "quote": quote[:30]}],
            "contradicting_evidence": [{"ref": r, "note": "talar emot"} for r in contra[:2]],
            "thesis": {
                "market_problem": "Utbrott utan volym misslyckas ofta och ger falska signaler.",
                "edge_hypothesis": "Hög volym visar verkligt köpintresse som kan driva utbrottet vidare.",
                "edge_basis": "documented_source_claim", "causality": "plausible_mechanism",
                "causality_note": "Boken beskriver ett samband, inte en bevisad orsak.",
                "prior_research": {"supports": [book], "contradicts": contra[:2], "missing": "Inget historiskt test ännu."},
                "rule_rationale": "Bollinger-utbrott ger signalen, volymkvoten filtrerar, ATR-stopp begränsar förlusten.",
                "do_not_use_when": ["sidledes marknad med låg volym"],
                "falsification": {"min_trades": 30, "min_net_return_pct": 0, "max_drawdown_pct": 25,
                                  "min_positive_window_share": 0.5, "must_beat_buy_and_hold": True,
                                  "notes": "Förlust efter avgifter motbevisar idén."},
            },
            "complexity": "low",
        }
        text = json.dumps({"abstain": None, "lessons": [], "proposals": [proposal]}, ensure_ascii=False)
        return ProviderResult(role=kwargs["role"], provider="deepseek", model="deepseek-flash", text=text,
                              input_tokens=5000, output_tokens=900, cached_tokens=0, search_queries=0,
                              source_urls=[], estimated_cost_usd=Decimal("0.002"), finish_reason="stop")


class Reader(PostgresDiscoveryEvidenceReader):
    async def daily_candles(self, *, symbol):
        return []


async def universe_loader(symbols, timeframes):
    return {"symbols": UNIVERSE, "holdout_covered": UNIVERSE, "not_testable": []}


def discover(cfg, providers, queue, *, force=True):
    return run(run_discovery(
        settings=cfg, repository=PostgresStrategyLabRepository(database_url=DATABASE_URL),
        reader=Reader(database_url=DATABASE_URL, exchange="kraken"), providers=providers,
        queue_payload=queue.load(), universe_loader=universe_loader, record_usage=None, force=force,
    ))


def counts(conn):
    return {t: conn.execute(f"select count(*) from public.{t}").fetchone()[0] for t in GUARDED_TABLES}


def write_outputs(run_dir, *, candidate_id, experiment_id):
    run_dir.mkdir(parents=True, exist_ok=True)
    per_symbol = {"BTC/USD": {"window_count": 24, "trade_count": 74, "win_rate_pct": 47.0, "average_r": 0.21,
                              "compound_return_pct": 7.4, "positive_windows": 14, "max_window_drawdown_pct": 9.0,
                              "exit_reasons": {"stop_loss_exit": 30, "take_profit_exit": 44},
                              "net_pnl_usd": 7.1, "gross_pnl_usd": 12.0, "fees_and_slippage_usd": 4.9,
                              "wins": 35, "losses": 39, "mean_return_pct": 0.3, "buy_hold_mean_return_pct": 0.1,
                              "regimes": {"uptrend/high_volatility": {"mean_return_pct": 0.9, "windows": 10},
                                          "downtrend/low_volatility": {"mean_return_pct": -0.4, "windows": 8}}}}
    for name, payload in (
        ("validate", {"validated": [{"id": candidate_id, "status": "validated"}]}),
        ("report", {"candidates": [{"evidence_level": {"evidence_level": "PROMISING"}, "per_symbol": per_symbol}]}),
        ("persist", {"persisted": [{"symbol": "BTC/USD", "experiment_id": experiment_id}]}),
        ("diagnose", {"rule_pass_rates": [{"symbol": "BTC/USD", "all_rules_pass_count": 120}]}),
    ):
        (run_dir / f"{name}.json").write_text(json.dumps(payload))


def project_regime_result(experiment_id):
    item = {
        "knowledge_type": "STRATEGY_REGIME_HISTORICAL_VALIDATION", "subject_key": f"strategy:test:{experiment_id}",
        "subject": {"kind": "strategy", "lineage": "breakout-volume-test"},
        "claim": {"predicate": "historical_regime_performance", "scope_kind": "regime",
                  "trend_regime": "downtrend", "volatility_regime": "low_volatility"},
        "scope": {"symbols": ["BTC/USD"], "timeframes": ["15m"], "regimes": ["downtrend"]},
        "symbol_scope": ["BTC/USD"], "timeframe_scope": ["15m"], "regime_scope": ["downtrend"],
        "lineage": "breakout-volume-test", "evidence_state": "OBSERVED", "evidence_type": "historical_validation",
        "effect_direction": "negative", "evidence_quality": "medium", "sample_size": 20,
        "metrics": {"trade_count": 20, "compound_return_pct": -3.3},
        "evidence_period_start": "2020-01-01", "evidence_period_end": "2021-12-31",
        "source_kind": "research_experiment", "source_id": experiment_id,
        "source_fingerprint": sha256(experiment_id.encode()).hexdigest(),
        "claim_fingerprint": sha256(("c" + experiment_id).encode()).hexdigest(),
        "projector_name": "historical-validation", "projector_version": "v1",
        "provenance": {"research_experiment_id": experiment_id},
    }
    return run(PostgresKnowledgeRepository(database_url=DATABASE_URL).project_items(
        run_key=sha256(f"test-chain-{experiment_id}".encode()).hexdigest(), projector_name="historical-validation", projector_version="v1",
        source_kind="research_experiment", source_id=experiment_id,
        source_fingerprint=item["source_fingerprint"], items=[item]))


def test_the_whole_research_chain_runs_without_clicks_and_learns(tmp_path):
    owner, stranger = str(uuid4()), str(uuid4())
    title = f"Volume Breakouts {uuid4().hex[:6]}"
    secret = f"Private Strategies {uuid4().hex[:6]}"
    cfg = Settings(_env_file=None, strategy_lab_discovery_enabled=True, strategy_lab_autopilot_enabled=True,
                   strategy_lab_research_brief="",
                   strategy_lab_knowledge_owner_ids=owner, strategy_lab_focus_count=4,
                   strategy_lab_knowledge_max_items=12, strategy_lab_max_open_proposals=50,
                   strategy_lab_daily_cost_limit_usd=Decimal("50"))
    queue = Queue(tmp_path / "queue.json")
    repo = PostgresStrategyLabRepository(database_url=DATABASE_URL)
    with psycopg.connect(DATABASE_URL) as conn:
        # Leftovers of an earlier run of this test in a shared database.
        conn.execute("update public.strategy_candidates set status = 'archived' "
                     "where title like 'Volymbekräftad breakout%%' and status <> 'archived'")
        conn.execute("update public.strategy_lab_proposals set status = 'rejected', decided_at = now() "
                     "where name = 'Volymbekräftad breakout' and status = 'proposed'")
        conn.commit()
        source_id, _ = insert_book(conn, owner=owner, title=title,
                                   quote="Enter the breakout only when volume is at least twice its average.")
        insert_book(conn, owner=stranger, title=secret, quote="Never share this rule.")
        guarded = counts(conn)

    # 1-3. A new book reaches discovery; DeepSeek cites it with a thesis.
    # A unique exit threshold keeps this run's spec unique in a shared test database.
    exit_rsi = round(random.uniform(30, 44), 2)
    providers = ThesisProviders(title, exit_rsi=exit_rsi)
    outcome = discover(cfg, providers, queue)
    assert outcome["status"] == "completed" and len(outcome["created"]) == 1, outcome
    assert title in providers.prompts[0] and secret not in providers.prompts[0]
    proposal = run(repo.get(proposal_id=outcome["created"][0]))
    assert proposal["autopilot_eligible"] and proposal["thesis"]["edge_basis"] == "documented_source_claim"
    book_ref = next(r for r in proposal["knowledge_refs"] if r["kind"] == "S")
    assert book_ref["provenance"]["source_id"] == str(source_id)
    assert book_ref["verification"] == "untested_source_claim"
    assert book_ref["item"]["citations"][0]["evidence_type"] == "book_quote"

    # 8. Autopilot: approved, built and queued without a click.
    services = {"repository": repo, "candidate_repository": PostgresStrategyCandidateRepository(database_url=DATABASE_URL),
                "capability_center": None, "data_check": None}
    pilot = run(run_autopilot(settings=cfg, queue=queue, build=True, **services))
    assert pilot["status"] == "completed", pilot
    built = run(repo.get(proposal_id=proposal["id"]))
    assert built["status"] == "ready_for_test" and built["approval_mode"] == "autopilot"
    def mine():
        return [e for e in queue.load()["entries"] if e["strategy_lab_proposal_id"] == str(proposal["id"])]

    # Research Validation v2: one validation batch per standard symbol
    # (BTC/USD and ETH/USD since 445395f7), every block in order; the BTC
    # batch comes first and is the one completed below.
    entries = mine()
    assert [(e["block"], e["symbols"]) for e in entries] == [
        (b, [symbol]) for symbol in ("BTC/USD", "ETH/USD") for b in (1, 2, 3, 4, 5)
    ]
    assert len({e["batch_id"] for e in entries}) == 2
    events = [e["event_type"] for e in run(repo.events(proposal_id=proposal["id"]))]
    assert events[:4] == ["proposed", "auto_approved", "build_started", "built"] and "auto_test_queued" in events
    # A second pass (another nightly run) queues nothing twice.
    run(run_autopilot(settings=cfg, queue=queue, build=True, **services))
    assert len(mine()) == 10

    # The Test-Robot's results for the development blocks, parsed by its
    # own outcome code.
    orchestrator = _orchestrator()
    candidate_id = built["build"]["candidates"][0]["candidate_id"]
    runner = {"candidate_id": candidate_id, "label": "A", "script": "run_strategy_lab_candidates.py",
              "spec_version": "x", "signal_interval_minutes": 15}
    experiment_ids = []
    for entry in entries[:4]:
        experiment_id = str(uuid4())
        experiment_ids.append(experiment_id)
        run_dir = tmp_path / "runs" / entry["id"]
        write_outputs(run_dir, candidate_id=candidate_id, experiment_id=experiment_id)
        queue.update_entry(entry["id"], orchestrator.outcome_from_outputs(
            entry, runner, run_dir, costs={"fee_bps_per_side": 10.0, "slippage_bps_per_side": 5.0}))
    assert {e["status"] for e in mine()[:4]} == {"completed"}
    project_regime_result(experiment_ids[0])

    # 6-7. Research Learning stores the conclusion of the development
    # blocks together, once (never a single block or the holdout).
    development = f"{entries[0]['batch_id']}:development"
    payload = queue.load()
    learned = run(record_learnings(repository=repo, payload=payload, jobs=queue_jobs(payload),
                                   min_trades=10, solid_trades=50))
    learned = [r for r in learned if str(r["proposal_id"]) == str(proposal["id"])]
    assert [(r["queue_entry_id"], r["verdict"]) for r in learned] == [(development, "promising")]
    assert learned[0]["holdout"] is False
    assert learned[0]["analysis"]["regimes_failed"] == ["downtrend/low_volatility"]
    again = run(record_learnings(repository=repo, payload=payload, jobs=queue_jobs(payload),
                                 min_trades=10, solid_trades=50))
    assert development not in {r["queue_entry_id"] for r in again}

    # The blocks run by themselves: the autopilot adds no "next step".
    run(run_autopilot(settings=cfg, queue=queue, build=False, **services))
    assert len(mine()) == 10

    # The next discovery reads the learning (T) and the Knowledge Bank
    # regime result (B) of this test.
    second = ThesisProviders(title, exit_rsi=exit_rsi)
    discover(cfg, second, queue)
    prompt = second.prompts[0]
    evidence = json.loads(prompt.split("[EVIDENS]")[1].split("\n[TIDIGARE]")[0])["evidence"]
    assert any(ref.startswith("T") and item.get("verdict") == "promising" and item.get("proposal_id") == str(proposal["id"])
               for ref, item in evidence.items())
    assert any(ref.startswith("B") and item.get("regime") == "downtrend/low_volatility" for ref, item in evidence.items())

    # 9. Unchanged knowledge: no new AI call (interval passed, fingerprint equal).
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute("update public.strategy_lab_discovery_runs set started_at = started_at - interval '3 days' "
                     "where status = 'completed'")
        conn.commit()
    third = ThesisProviders(title)
    unchanged = discover(cfg, third, queue, force=False)
    assert unchanged["status"] == "skipped", unchanged
    assert "unchanged" in unchanged["reason"] and third.prompts == []

    # 15. A provider error is a failed run, never a success, and creates nothing.
    failing = ThesisProviders(title, fail=True)
    failed = discover(cfg, failing, queue)
    assert failed["status"] == "failed" and failed["reason"] == "provider_error"

    # 13. PAPER, Risk Guard, execution and LIVE state untouched.
    with psycopg.connect(DATABASE_URL) as conn:
        assert counts(conn) == guarded


def test_learning_rows_are_append_only():
    repo = PostgresStrategyLabRepository(database_url=DATABASE_URL)
    row = run(repo.insert_learning(learning={
        "queue_entry_id": f"q-{uuid4().hex[:8]}", "proposal_id": None, "learning_version": "strategy-lab-learning-v1",
        "result_fingerprint": "a" * 64, "verdict": "insufficient_evidence", "step": 0, "symbols": ["BTC/USD"],
        "timeframe_minutes": 15, "test_period_start": "2020-01-01", "test_period_end": "2021-12-31",
        "holdout": False, "evidence_status": "DEVELOPMENT", "experiment_ids": [], "metrics": {}, "analysis": {}}))
    assert row is not None
    with psycopg.connect(DATABASE_URL) as conn:
        with pytest.raises(psycopg.errors.RaiseException):
            conn.execute("update public.strategy_lab_test_learnings set verdict = 'promising' where id = %s", (row["id"],))


def test_the_autopilot_needs_a_thesis_in_the_database():
    with psycopg.connect(DATABASE_URL) as conn:
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(
                """insert into public.strategy_lab_proposals (status, spec_fingerprint, logic_fingerprint,
                       spec_version, spec, name, summary, why, symbols, timeframes, complexity, provider, model,
                       autopilot_eligible)
                   values ('proposed', %s, 'l', 'v', '{}', 'Utan tes', 's', 'w', '{BTC/USD}', '{15}', 'low',
                           'deepseek', 'm', true)""",
                (uuid4().hex,),
            )
