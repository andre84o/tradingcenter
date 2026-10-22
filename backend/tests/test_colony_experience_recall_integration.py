import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from app.domain.models import ExecutionMode, TradeAction
from app.services.agent_strategy import AgentSignal
from app.services.knowledge_bank import canonical_fingerprint
from app.workers import colony as colony_worker


class FakeColonyRepository:
    def __init__(self, agent: dict) -> None:
        self.agent = agent
        self.saved_decisions: list[dict] = []
        self.saved_risk_evaluations: list[dict] = []
        self.failed_cycles: list[str] = []
        self.completed_cycles = 0

    async def assert_spot_positions_venue_compatible(self, *, venue):
        self.spot_preflight_venue = venue

    async def ensure_seed_agents(self, **kwargs):
        return [self.agent]

    async def claim_cycle(self, **kwargs):
        return {
            "id": 1,
            "allocated_ai_cost_usd": kwargs[
                "allocated_ai_cost_usd"
            ],
        }

    async def allocate_ai_cost(self, **kwargs):
        return None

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
            "observed_at": datetime.now(timezone.utc),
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
        self.completed_cycles += 1

    async def fail_cycle(self, **kwargs):
        self.failed_cycles.append(str(kwargs.get("error")))


class FakeIntelligenceRepository:
    def __init__(self) -> None:
        self.run_id = uuid4()

    async def get_latest_completed_run(self):
        return {
            "id": self.run_id,
            "final_decisions": {},
            "total_ai_cost_usd": Decimal("0"),
            "quant_context": {"BTC/USD": {}},
        }

    async def get_latest_quant_snapshots(self, **kwargs):
        return {
            "BTC/USD": {
                "1": {
                    "id": 101,
                    "interval_minutes": 1,
                    "score": Decimal("0"),
                    "bias": "neutral",
                    "calculated_at": datetime.now(timezone.utc),
                    "source_candle_open_time": datetime.now(
                        timezone.utc
                    ),
                }
            }
        }


class FakePaperExperimentRepository:
    async def get_active_runtime_assignments(self, **kwargs):
        return []

    async def record_decision_exposures(self, **kwargs):
        return 0


class FakeRecallRepository:
    def __init__(self, row: dict) -> None:
        self.row = row
        self.calls: list[dict] = []

    async def get_runtime_recall_outcomes(self, **kwargs):
        self.calls.append(kwargs)
        return [self.row]


def test_colony_persists_runtime_experience_recall_on_decision(
    monkeypatch,
) -> None:
    genome = {
        "strategy_type": "weighted_signal_v1",
        "min_confidence": 0.35,
    }
    strategy_version_id = uuid4()
    agent = {
        "id": uuid4(),
        "lineage": "momentum-day",
        "status": "active",
        "net_equity_usd": Decimal("1000"),
        "peak_net_equity_usd": Decimal("1000"),
        "genome": genome,
        "execution_role": "evolution",
        "paper_activation_status": "",
        "strategy_version_id": strategy_version_id,
        "trading_style": "day",
    }
    recall_row = {
        "id": uuid4(),
        "agent_id": uuid4(),
        "closed_at": datetime.now(timezone.utc) - timedelta(hours=1),
        "outcome": "loss",
        "net_return_pct": Decimal("-1.25"),
        "economic_pnl_after_entry_ai_cost_usd": Decimal("-2.50"),
        "mfe_pct": Decimal("0.40"),
        "mae_pct": Decimal("1.80"),
        "entry_strategy_version_id": strategy_version_id,
        "entry_genome_fingerprint": canonical_fingerprint(genome),
        "entry_market_regime": {"primary_regime": "unknown"},
    }

    colony = FakeColonyRepository(agent)
    recall_repository = FakeRecallRepository(recall_row)
    settings = SimpleNamespace(
        execution_mode=ExecutionMode.PAPER,
        database_backend="postgres",
        database_url="postgresql://test",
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

    async def fake_process_protective_exits(**kwargs):
        return 0

    async def fake_process_lifecycle(**kwargs):
        return "active"

    monkeypatch.setattr(colony_worker, "get_settings", lambda: settings)
    monkeypatch.setattr(
        colony_worker,
        "create_colony_repository",
        lambda _settings: colony,
    )
    monkeypatch.setattr(
        colony_worker,
        "create_intelligence_repository",
        lambda _settings: FakeIntelligenceRepository(),
    )
    monkeypatch.setattr(
        colony_worker,
        "PostgresPaperExperimentRepository",
        lambda **kwargs: FakePaperExperimentRepository(),
    )
    monkeypatch.setattr(
        colony_worker,
        "PostgresLearningAnalysisRepository",
        lambda **kwargs: recall_repository,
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
        lambda **kwargs: AgentSignal(
            action=TradeAction.HOLD,
            confidence=Decimal("0.50"),
            score=Decimal("0"),
            rationale="test hold",
            snapshot={"test_signal": True},
        ),
    )

    asyncio.run(colony_worker.run_once())

    assert len(recall_repository.calls) == 1
    recall_call = recall_repository.calls[0]
    assert recall_call["lineage"] == "momentum-day"
    assert recall_call["symbol"] == "BTC/USD"
    assert recall_call["before"] > recall_row["closed_at"]

    assert len(colony.saved_decisions) == 1
    saved = colony.saved_decisions[0]
    recall = saved["strategy_snapshot"]["runtime_experience_recall"]
    assert recall["status"] == "ready"
    assert recall["candidate_count"] == 1
    assert recall["recalled_count"] == 1
    assert [
        row["outcome_id"]
        for row in recall["recalled_outcomes"]
    ] == [str(recall_row["id"])]
    assert recall["authority"]["decision_effect"] == (
        "none_observational_v1"
    )
    assert saved["strategy_snapshot"]["test_signal"] is True
    assert len(colony.saved_risk_evaluations) == 1
    assert colony.completed_cycles == 1
    assert colony.failed_cycles == []
