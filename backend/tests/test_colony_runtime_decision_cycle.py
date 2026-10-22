import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from app.domain.models import ExecutionMode, TradeAction
from app.services.agent_strategy import AgentSignal
from app.workers import colony as colony_worker


class FakeColonyRepository:
    def __init__(self, agent: dict) -> None:
        self.agent = agent
        self.market_observed_at = datetime.now(timezone.utc)
        self.claimed_contexts: set[str] = set()
        self.costed_runs: set[str] = set()
        self.allocated_ai_costs: list[Decimal] = []
        self.saved_decisions: list[dict] = []
        self.saved_risk_evaluations: list[dict] = []
        self.completed_contexts: list[str] = []
        self.failed_contexts: list[str] = []

    async def assert_spot_positions_venue_compatible(self, *, venue):
        self.spot_preflight_venue = venue

    async def ensure_seed_agents(self, **kwargs):
        return [self.agent]

    async def claim_cycle(self, **kwargs):
        fingerprint = kwargs["decision_context_fingerprint"]
        if fingerprint in self.claimed_contexts:
            return None
        self.claimed_contexts.add(fingerprint)

        run_id = str(kwargs["intelligence_run_id"])
        if run_id in self.costed_runs:
            cycle_cost = Decimal("0")
        else:
            self.costed_runs.add(run_id)
            cycle_cost = kwargs["allocated_ai_cost_usd"]

        return {
            "id": len(self.claimed_contexts),
            "allocated_ai_cost_usd": cycle_cost,
        }

    async def allocate_ai_cost(self, **kwargs):
        self.allocated_ai_costs.append(kwargs["amount_usd"])

    async def refresh_agent_equity(self, **kwargs):
        return None

    async def get_active_agents(self):
        return [self.agent]

    async def get_latest_market_reference(self, **kwargs):
        return {
            "last_price": Decimal("100"),
            "bid_price": Decimal("99.5"),
            "ask_price": Decimal("100.5"),
            "source": "kraken_ws_v2",
            "observed_at": self.market_observed_at,
            "market_observation_id": 77,
        }

    async def get_account(self, agent_id):
        return {"cash_balance_usd": Decimal("1000")}

    async def get_position(self, *, agent_id, symbol):
        return None

    async def get_last_trade_at(self, agent_id):
        return None

    async def save_decision(self, **kwargs):
        self.saved_decisions.append(kwargs)
        return uuid4()

    async def save_risk_evaluation(self, **kwargs):
        self.saved_risk_evaluations.append(kwargs)

    async def complete_cycle(self, **kwargs):
        self.completed_contexts.append(
            kwargs["decision_context_fingerprint"]
        )

    async def fail_cycle(self, **kwargs):
        self.failed_contexts.append(
            kwargs["decision_context_fingerprint"]
        )


class FakeIntelligenceRepository:
    def __init__(self) -> None:
        self.run_id = uuid4()
        self.quant_snapshot_id = 100

    async def get_latest_completed_run(self):
        return {
            "id": self.run_id,
            "final_decisions": {},
            "total_ai_cost_usd": Decimal("1"),
            "quant_context": {
                "BTC/USD": {
                    "1": {
                        "id": 1,
                        "score": Decimal("-1"),
                        "bias": "bearish",
                    }
                }
            },
        }

    async def get_latest_quant_snapshots(self, **kwargs):
        self.quant_snapshot_id += 1
        now = datetime.now(timezone.utc)
        return {
            "BTC/USD": {
                "1": {
                    "id": self.quant_snapshot_id,
                    "interval_minutes": 1,
                    "score": Decimal("0.25"),
                    "bias": "bullish",
                    "calculated_at": now,
                    "source_candle_open_time": now,
                }
            }
        }


def _settings() -> SimpleNamespace:
    return SimpleNamespace(
        execution_mode=ExecutionMode.PAPER,
        database_backend="supabase",
        database_url="",
        agent_birth_capital_usd=Decimal("1000"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
        market_data_provider="kraken",
        market_data_symbol_list=["BTC/USD"],
        quant_timeframe_list=[1],
        quant_history_candles=120,
        paper_score_normalization_policy="legacy-retained-v1",
        quant_min_candles=40,
        analysis_timeframe_list=[1],
        colony_max_daily_loss_pct=Decimal("0"),
        colony_max_total_exposure_pct=Decimal("0"),
        paper_fee_bps=Decimal("0"),
        critic_high_risk_size_multiplier=Decimal("0.50"),
        entry_market_reference_max_age_seconds=10,
    )


def _agent() -> dict:
    return {
        "id": uuid4(),
        "lineage": "momentum-day",
        "status": "active",
        "net_equity_usd": Decimal("1000"),
        "peak_net_equity_usd": Decimal("1000"),
        "genome": {
            "strategy_type": "weighted_signal_v1",
            "min_confidence": 0.35,
        },
        "execution_role": "evolution",
        "paper_activation_status": "",
        "strategy_version_id": None,
        "trading_style": "day",
    }


def test_colony_reuses_ai_context_but_reacts_to_fresh_quant(
    monkeypatch,
) -> None:
    colony = FakeColonyRepository(_agent())
    intelligence = FakeIntelligenceRepository()
    seen_quant_snapshot_ids: list[int] = []

    async def fake_process_protective_exits(**kwargs):
        return 0

    async def fake_process_lifecycle(**kwargs):
        return "active"

    def fake_evaluate_agent_signal(**kwargs):
        snapshot = kwargs["intelligence_run"]["quant_context"][
            "BTC/USD"
        ]["1"]
        seen_quant_snapshot_ids.append(int(snapshot["id"]))
        return AgentSignal(
            action=TradeAction.HOLD,
            confidence=Decimal("0.50"),
            score=Decimal("0"),
            rationale="test hold",
            snapshot={"test_signal": True},
        )

    monkeypatch.setattr(
        colony_worker,
        "get_settings",
        _settings,
    )
    monkeypatch.setattr(
        colony_worker,
        "create_colony_repository",
        lambda _settings: colony,
    )
    monkeypatch.setattr(
        colony_worker,
        "create_intelligence_repository",
        lambda _settings: intelligence,
    )
    monkeypatch.setattr(
        colony_worker,
        "_process_protective_exits",
        fake_process_protective_exits,
    )
    monkeypatch.setattr(
        colony_worker,
        "_process_lifecycle",
        fake_process_lifecycle,
    )
    monkeypatch.setattr(
        colony_worker,
        "evaluate_agent_signal",
        fake_evaluate_agent_signal,
    )

    asyncio.run(colony_worker.run_once())
    asyncio.run(colony_worker.run_once())

    assert seen_quant_snapshot_ids == [101, 102]
    assert len(colony.saved_decisions) == 2
    assert len(colony.claimed_contexts) == 2
    assert len(colony.completed_contexts) == 2
    assert colony.failed_contexts == []

    assert colony.allocated_ai_costs == [Decimal("1.00000000")]

    contexts = [
        row["strategy_snapshot"]["runtime_decision_context"]
        for row in colony.saved_decisions
    ]
    assert contexts[0]["source_intelligence_run_id"] == str(
        intelligence.run_id
    )
    assert contexts[1]["source_intelligence_run_id"] == str(
        intelligence.run_id
    )
    assert contexts[0]["quant_snapshot_ids"] == [101]
    assert contexts[1]["quant_snapshot_ids"] == [102]
    assert (
        contexts[0]["decision_context_fingerprint"]
        != contexts[1]["decision_context_fingerprint"]
    )


def test_colony_persists_stale_entry_rejection(monkeypatch) -> None:
    repository = FakeColonyRepository(_agent())
    repository.market_observed_at = (
        datetime.now(timezone.utc) - timedelta(seconds=30)
    )
    intelligence = FakeIntelligenceRepository()

    async def fake_process_protective_exits(**kwargs):
        return 0

    async def fake_process_lifecycle(**kwargs):
        return "active"

    def fake_evaluate_agent_signal(**kwargs):
        return AgentSignal(
            action=TradeAction.BUY,
            confidence=Decimal("0.90"),
            score=Decimal("0.90"),
            rationale="test buy",
            snapshot={"test_signal": True},
        )

    monkeypatch.setattr(colony_worker, "get_settings", _settings)
    monkeypatch.setattr(
        colony_worker,
        "create_colony_repository",
        lambda _settings: repository,
    )
    monkeypatch.setattr(
        colony_worker,
        "create_intelligence_repository",
        lambda _settings: intelligence,
    )
    monkeypatch.setattr(
        colony_worker,
        "_process_protective_exits",
        fake_process_protective_exits,
    )
    monkeypatch.setattr(
        colony_worker,
        "_process_lifecycle",
        fake_process_lifecycle,
    )
    monkeypatch.setattr(
        colony_worker,
        "evaluate_agent_signal",
        fake_evaluate_agent_signal,
    )

    asyncio.run(colony_worker.run_once())

    assert len(repository.saved_decisions) == 1
    assert len(repository.saved_risk_evaluations) == 1
    evaluation = repository.saved_risk_evaluations[0]
    assert evaluation["approval"].approved is False
    assert evaluation["approval"].reason == "market_data_stale"
    assert (
        Decimal(
            evaluation["snapshot"]["market_reference_age_seconds"]
        )
        > Decimal("10")
    )
    assert (
        evaluation["snapshot"][
            "entry_market_reference_max_age_seconds"
        ]
        == "10"
    )
    assert repository.failed_contexts == []


def test_colony_logs_knowledge_recommendations_without_changing_decision(
    monkeypatch,
) -> None:
    colony = FakeColonyRepository(_agent())
    intelligence = FakeIntelligenceRepository()
    seen_runtime_policies: list[str | None] = []
    evidence_reads: list[int] = []

    async def fake_process_protective_exits(**kwargs):
        return 0

    async def fake_process_lifecycle(**kwargs):
        return "active"

    async def fake_knowledge_evidence(settings):
        evidence_reads.append(1)
        return (
            [
                {
                    "knowledge_item_id": "ki-1",
                    "lineage": "trend-following-1d",
                    "symbol_scope": ["BTC/USD"],
                    "sample_size": 87,
                    "metrics": {
                        "win_rate_pct": "46.0",
                        "compound_strategy_return_pct": "112.4",
                    },
                    "genome": {
                        "research_exit_policy": {
                            "atr_trail": {"multiplier": 3}
                        }
                    },
                }
            ],
            None,
        )

    def fake_evaluate_agent_signal(**kwargs):
        seen_runtime_policies.append(
            kwargs.get("runtime_score_normalization")
        )
        return AgentSignal(
            action=TradeAction.HOLD,
            confidence=Decimal("0.50"),
            score=Decimal("0"),
            rationale="test hold",
            snapshot={"test_signal": True},
        )

    monkeypatch.setattr(colony_worker, "get_settings", _settings)
    monkeypatch.setattr(
        colony_worker,
        "create_colony_repository",
        lambda _settings: colony,
    )
    monkeypatch.setattr(
        colony_worker,
        "create_intelligence_repository",
        lambda _settings: intelligence,
    )
    monkeypatch.setattr(
        colony_worker,
        "_process_protective_exits",
        fake_process_protective_exits,
    )
    monkeypatch.setattr(
        colony_worker,
        "_process_lifecycle",
        fake_process_lifecycle,
    )
    monkeypatch.setattr(
        colony_worker,
        "_knowledge_evidence",
        fake_knowledge_evidence,
    )
    monkeypatch.setattr(
        colony_worker,
        "evaluate_agent_signal",
        fake_evaluate_agent_signal,
    )

    asyncio.run(colony_worker.run_once())

    assert evidence_reads == [1]
    assert seen_runtime_policies == ["legacy-retained-v1"]
    assert len(colony.saved_decisions) == 1
    row = colony.saved_decisions[0]
    assert row["action"] == TradeAction.HOLD
    block = row["strategy_snapshot"]["knowledge_recommendations"]
    assert block["status"] == "available"
    assert block["authority"]["decision_effect"] == "none_observational_v1"
    assert [item["recommendation"] for item in block["recommendations"]] == [
        "consider ATR-trailing from trend-following-1d "
        "(win_rate 46%, BTC/USD)"
    ]


def test_colony_knowledge_read_is_unavailable_without_postgres() -> None:
    evidence, reason = asyncio.run(
        colony_worker._knowledge_evidence(_settings())
    )
    assert evidence is None
    assert reason == "postgres_backend_required"
