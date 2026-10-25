"""The agent plan: how an agent trades, explained from its genome (read-only)."""

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient

import app.main as main_module
from app.dependencies.auth import require_authenticated_user
from app.main import app
from app.services.agent_plan import agent_plan_view, explain_genome
from app.services.agent_strategy import SEED_AGENT_GENOMES
from app.services.futures_short_strategies import bearish_trend_short_loosened, trend_long_short
from app.services.strategy_lab_spec import compile_genome, normalize_proposal
from tests.strategy_lab_fakes import UNIVERSE, raw_proposal


def _codes(items):
    return [i["code"] for i in items]


def _seed(lineage):
    return next(g for g in SEED_AGENT_GENOMES if g["lineage"] == lineage)


def test_a_seed_agent_is_explained_from_its_own_numbers():
    plan = explain_genome(_seed("balanced-day"))
    assert (plan["kind"], plan["direction"], plan["market"], plan["uses_ai"]) == (
        "weighted_signal", "long", "spot", True)
    assert plan["timeframes"] == {"primary": 15, "confirmation": [5, 60]}
    entry = {i["code"]: i["values"] for i in plan["entry"]}
    assert entry["score_threshold"] == {"threshold": 0.34, "min_confidence": 0.34}
    assert entry["weights"] == {"chief": 1.1, "macro": 0.7, "news": 0.9, "quant": 1.0}
    assert entry["higher_timeframe_bias"] == {"timeframe": 240, "biases": ["bullish", "neutral"]}
    assert entry["news_veto"] == {"below": -0.5}
    exits = {i["code"]: i["values"] for i in plan["exit"]}
    assert exits["stop_pct"] == {"pct": 2.0} and exits["take_profit_rr"] == {"rr": 2.1}
    risk = {i["code"]: i["values"] for i in plan["risk"]}
    assert risk["risk_per_trade"] == {"pct": 0.8} and risk["max_position"] == {"pct": 20.0}
    # Every seed lineage is explained without leftovers.
    for genome in SEED_AGENT_GENOMES:
        explained = explain_genome(genome)
        assert explained["kind"] == "weighted_signal" and explained["entry"], genome["lineage"]
        assert explained["parameters"] == {}, genome["lineage"]


def test_a_changed_genome_is_a_changed_plan():
    genome = {**_seed("balanced-day"), "entry_threshold": 0.5}
    entry = {i["code"]: i["values"] for i in explain_genome(genome)["entry"]}
    assert entry["score_threshold"]["threshold"] == 0.5


def test_a_research_rule_strategy_shows_its_rules_and_futures_exits():
    plan = explain_genome(bearish_trend_short_loosened()["genome"])
    assert (plan["kind"], plan["direction"], plan["market"], plan["uses_ai"]) == (
        "rule_spec", "short", "futures", False)
    texts = [i["values"]["text"] for i in plan["entry"]]
    assert texts == [
        "ema_20 < ema_50", "close_price < ema_20", "adx_14 > 15", "rsi_14 25–65",
        "(close_price - nearest_support) / atr_14 ≥ 1.2",
    ]
    assert _codes(plan["exit"]) == [
        "exit_rules", "rule", "swing_stop", "partial_exit", "lock_profit", "atr_trail", "exit_confirm"]
    swing = next(i for i in plan["exit"] if i["code"] == "swing_stop")["values"]
    assert swing == {"lookback": 20, "buffer_atr": 0.35, "min_atr": 1.1, "max_atr": 2.3, "capped": True}
    risk = {i["code"]: i["values"] for i in plan["risk"]}
    assert risk["risk_per_trade"] == {"pct": 0.9} and risk["max_hold"] == {"minutes": 7200}


def test_a_strategy_lab_genome_shows_its_atr_stop_and_trail():
    raw = raw_proposal(timeframes=[60], risk={
        "stop": {"type": "atr", "atr_multiple": 2}, "take_profit_rr": 2, "max_hold_hours": 48,
        "trailing_stop": {"atr_multiple": 3, "activation_r": 1}})
    spec = normalize_proposal(raw, universe=UNIVERSE, evidence_refs={"R1"})["spec"]
    plan = explain_genome(compile_genome(spec, timeframe=60, lineage="strategy-lab-x"))
    assert plan["market"] == "spot" and plan["direction"] == "long"
    exits = {i["code"]: i["values"] for i in plan["exit"]}
    assert exits["atr_stop"] == {"multiple": 2.0, "timeframe": 60}
    assert exits["atr_trail"] == {"multiple": 3.0, "activation_r": 1.0}
    assert "close_price > ema_200" in [i["values"]["text"] for i in plan["entry"]]


def test_two_sided_and_unknown_genomes():
    plan = explain_genome(trend_long_short()["genome"])
    assert plan["kind"] == "two_sided" and set(plan["sides"]) == {"long", "short"}
    assert plan["sides"]["long"]["direction"] == "long" and plan["sides"]["short"]["direction"] == "short"
    assert explain_genome(None)["kind"] == "unknown"
    other = explain_genome({"strategy_type": "autonomous_trader_v1", "aggression": 0.3})
    assert other["kind"] == "other" and other["parameters"]["aggression"] == 0.3


def _row(**agent):
    return {
        "agent": {"id": uuid4(), "agent_number": 3, "full_name": "Rut Isaksson", "lineage": "balanced-day",
                  "status": "active", "execution_mode": "paper", "execution_role": None,
                  "strategy_version_id": None, "trading_style": "day", "max_holding_minutes": 1080,
                  "genome": _seed("balanced-day"), **agent},
        "decisions": [{"created_at": datetime(2026, 10, 25, 18, 0, tzinfo=timezone.utc), "symbol": "BTC/USD",
                       "action": "hold", "confidence": "0.41000", "strategy_score": "0.2100000000",
                       "rationale_summary": "score 0.21 below threshold 0.34",
                       "risk_approved": None, "risk_reason": None, "risk_notional_usd": None},
                      {"created_at": datetime(2026, 10, 25, 17, 45, tzinfo=timezone.utc), "symbol": "ETH/USD",
                       "action": "buy", "confidence": "1", "strategy_score": "1",
                       "rationale_summary": "research rule entry conditions matched",
                       "risk_approved": False, "risk_reason": "trade_cooldown", "risk_notional_usd": "0"}],
    }


def test_the_view_adds_the_agents_hold_limit_and_its_decisions():
    view = agent_plan_view(_row())
    assert view["agent"]["execution_role"] == "evolution"
    assert {"code": "max_hold", "values": {"minutes": 1080}} in view["plan"]["risk"]
    hold, rejected = view["decisions"]
    assert hold == {"created_at": "2026-10-25T18:00:00+00:00", "symbol": "BTC/USD", "action": "hold",
                    "confidence": 0.41, "score": 0.21, "rationale": "score 0.21 below threshold 0.34",
                    "risk": None}
    # A BUY signal Risk Guard refused is shown as refused, not as a trade.
    assert rejected["risk"] == {"approved": False, "reason": "trade_cooldown", "notional_usd": 0.0}


class Repo:
    def __init__(self, row):
        self.row = row

    async def agent_plan(self, *, agent_id):
        return self.row


def _client(monkeypatch, row):
    async def authenticated_user():
        return {"id": "22222222-2222-4222-8222-222222222222"}

    app.dependency_overrides[require_authenticated_user] = authenticated_user
    monkeypatch.setattr(main_module, "get_settings", lambda: SimpleNamespace(
        database_backend="postgres", database_url="postgresql://test"))
    monkeypatch.setattr(main_module, "PostgresAgentPlanRepository", lambda database_url: Repo(row))
    return TestClient(app)


def test_api_returns_the_plan_and_404_for_an_unknown_agent(monkeypatch):
    try:
        client = _client(monkeypatch, _row())
        response = client.get(f"/v1/agents/{uuid4()}/plan")
        assert response.status_code == 200
        body = response.json()
        assert body["plan"]["kind"] == "weighted_signal" and body["decisions"][0]["action"] == "hold"
        assert _client(monkeypatch, None).get(f"/v1/agents/{uuid4()}/plan").status_code == 404
    finally:
        app.dependency_overrides.clear()
