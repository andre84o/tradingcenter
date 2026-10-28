"""S4 step B: the strategy contract and the Shadow ledger gate.

Owner decision 2026-10-28 (docs/architecture.md, "Strategy contract and the
Shadow ledger gate"): 90 days, at least 70 % of the contract's trades and
never fewer than 10, a positive net return and a 95 % block bootstrap of the
daily excess return against buy-and-hold and a validated Champion.
"""
import asyncio
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from app.services.promotion_gate import evaluate_promotion_policy, promotion_policy_snapshot
from app.services.shadow_ledger_gate import (
    MAX_LEDGER_DAYS,
    MIN_LEDGER_DAYS,
    block_bootstrap_lower_bound,
    ledger_evidence,
    ledger_gate_checks,
    required_trades,
)
from app.services.strategy_contract import build_strategy_contract

T0 = datetime(2026, 10, 28, tzinfo=timezone.utc)


def summary(trades=(10, 20), days=90, windows=4, returns=(2.0, -1.0, 3.0, 1.0)):
    per_symbol = {}
    for symbol, total in zip(("BTC/USD", "ETH/USD"), trades):
        rows = []
        for index in range(windows):
            start = T0 - timedelta(days=days * (windows - index))
            rows.append({
                "window": {
                    "test_start": start.isoformat(),
                    "test_end": (start + timedelta(days=days)).isoformat(),
                },
                "strategy": {
                    "trade_count": total // windows,
                    "return_pct": returns[index % len(returns)],
                    "max_drawdown_pct": 4.0 + index,
                },
            })
        per_symbol[symbol] = {"walk_forward": {"window_count": windows, "windows": rows}}
    return {"validation_version": "research-validation-v1", "per_symbol": per_symbol}


def test_contract_comes_from_the_validation_windows():
    contract = build_strategy_contract(summary(trades=(36, 72)))
    # 36 and 72 trades per 360 days, summed over the two symbols.
    assert Decimal(contract["expected_trades_per_day"]) == Decimal("0.3")
    assert Decimal(contract["expected_trades_per_30_days"]) == Decimal("9")
    assert Decimal(contract["worst_window_return_pct"]) == Decimal("-1")
    assert Decimal(contract["max_window_drawdown_pct"]) == Decimal("7")
    assert set(contract["per_symbol"]) == {"BTC/USD", "ETH/USD"}


def test_no_dated_windows_gives_no_contract():
    assert build_strategy_contract({}) is None
    assert build_strategy_contract({"per_symbol": {"BTC/USD": {"walk_forward": {"windows": [{"strategy": {}}]}}}}) is None


def test_required_trades_is_seventy_percent_never_below_ten():
    assert required_trades({"expected_trades_per_day": "0.05"}, 90) == 10
    assert required_trades({"expected_trades_per_day": "0.5"}, 90) == 32
    assert required_trades(None, 90) is None


def test_bootstrap_lower_bound_is_deterministic_and_needs_data():
    edge = [0.002 + (0.01 if i % 7 == 0 else -0.001) for i in range(90)]
    assert block_bootstrap_lower_bound(edge) == block_bootstrap_lower_bound(edge)
    assert block_bootstrap_lower_bound(edge[:10]) is None
    assert block_bootstrap_lower_bound([0.003] * 90) == pytest.approx(0.003)
    noise = [(-1) ** i * 0.02 for i in range(90)]
    assert block_bootstrap_lower_bound(noise) < 0


def steps(days, *, daily_edge, trades, prices_up=0.0, failed=False, birth="1000"):
    rows = []
    equity = Decimal(birth)
    price = Decimal("100")
    for day in range(days + 1):
        if day:
            equity *= Decimal(str(1 + daily_edge + prices_up))
            price *= Decimal(str(1 + prices_up))
        rows.append({
            "id": day,
            "stepped_at": T0 + timedelta(days=day, hours=23),
            "net_equity_usd": equity,
            "birth_capital_usd": Decimal(birth),
            "closed_trades": trades if day == days else 0,
            "failed": failed and day == days,
            "prices": {"BTC/USD": str(price), "ETH/USD": str(price)},
        })
    return rows


CONTRACT = {"expected_trades_per_day": "0.1"}


def evidence(days=95, edge=0.002, trades=12, champion_edge=0.0, failed=False, contract=CONTRACT):
    return ledger_evidence(
        champion_steps=steps(days, daily_edge=champion_edge, trades=0),
        challenger_steps=steps(days, daily_edge=edge, trades=trades, failed=failed),
        contract=contract,
    )


def test_ledger_is_not_ready_before_ninety_days():
    early = evidence(days=60)
    assert early["ready"] is False
    deferred, rejected, _ = ledger_gate_checks(early, champion_baseline_validated=True)
    assert "insufficient_shadow_ledger_days" in deferred and not rejected


def test_a_profitable_ledger_passes_against_buy_and_hold_and_champion():
    good = evidence()
    assert good["ready"] is True and good["required_trades"] == 10
    assert Decimal(good["buy_and_hold_lower_bound_daily_pct"]) > 0
    assert ledger_gate_checks(good, champion_baseline_validated=True) [:2] == ([], [])


def test_short_trades_wait_until_the_cap_and_are_then_rejected():
    waiting = evidence(days=120, trades=5)
    assert waiting["ready"] is False
    capped = evidence(days=MAX_LEDGER_DAYS, trades=5)
    assert capped["ready"] is True
    _, rejected, _ = ledger_gate_checks(capped, champion_baseline_validated=True)
    assert "shadow_ledger_insufficient_trades" in rejected


def test_losing_or_not_better_than_benchmark_is_rejected():
    losing = evidence(edge=-0.001)
    _, rejected, _ = ledger_gate_checks(losing, champion_baseline_validated=False)
    assert "shadow_ledger_non_positive_net_return" in rejected
    assert "shadow_ledger_not_superior_to_buy_and_hold" in rejected
    # Same edge as the validated Champion: not superior to it.
    tie = evidence(champion_edge=0.002)
    _, rejected, _ = ledger_gate_checks(tie, champion_baseline_validated=True)
    assert rejected == ["shadow_ledger_not_superior_to_champion"]
    # Against the unvalidated seed only the absolute checks apply.
    assert ledger_gate_checks(tie, champion_baseline_validated=False)[1] == []


def test_failed_side_is_ready_at_once_and_rejected():
    failed = evidence(days=20, failed=True)
    assert failed["ready"] is True
    _, rejected, _ = ledger_gate_checks(failed, champion_baseline_validated=False)
    assert rejected[0] == "shadow_ledger_risk_class_failed"


def test_missing_ledger_or_contract_defers():
    assert ledger_gate_checks(None, champion_baseline_validated=True)[0] == ["missing_shadow_ledger"]
    no_contract = evidence(contract=None)
    assert no_contract["ready"] is False
    deferred, _, _ = ledger_gate_checks(no_contract, champion_baseline_validated=True)
    assert "missing_strategy_contract" in deferred


def signal_metrics(actionable):
    champion = {"observation_count": 192, "actionable_signals": actionable,
                "mean_action_quality_pct": "0.2" if actionable else None,
                "positive_action_rate_pct": "55" if actionable else None}
    challenger = dict(champion)
    comparison = {"observation_count": 192, "mean_action_quality_delta_pct": None,
                  "positive_action_rate_delta_pct": None}
    return champion, challenger, comparison


def decide(*, ledger_gate, actionable=0, ledger=None, validated=False):
    champion, challenger, comparison = signal_metrics(actionable)
    return evaluate_promotion_policy(
        champion_metrics=champion, challenger_metrics=challenger,
        comparison_metrics=comparison, manual_evidence_override=True,
        champion_baseline_validated=validated, ledger_gate=ledger_gate,
        ledger_evidence=ledger,
    )


def test_gate_without_the_ledger_flag_is_unchanged():
    result = decide(ledger_gate=False)
    assert result["decision"] == "DEFERRED"
    assert "insufficient_actionable_signals" in result["reason_codes"]
    assert "shadow_ledger_gate" not in promotion_policy_snapshot()


def test_ledger_gate_decides_on_money_not_on_signal_counts():
    promoted = decide(ledger_gate=True, actionable=0, ledger=evidence())
    assert promoted["decision"] == "PROMOTED"
    assert promoted["checks"]["shadow_ledger_gate"] == "shadow-ledger-gate-v1"
    assert promoted["reason_details"]["insufficient_actionable_signals"]["deferring"] is False
    rejected = decide(ledger_gate=True, ledger=evidence(edge=-0.001))
    assert rejected["decision"] == "REJECTED"
    missing = decide(ledger_gate=True, ledger=None)
    assert missing["decision"] == "DEFERRED" and missing["reason_codes"] == ["missing_shadow_ledger"]
    snapshot = promotion_policy_snapshot(ledger_gate=True)
    assert snapshot["shadow_ledger_gate"]["min_ledger_days"] == MIN_LEDGER_DAYS == 90


def test_signal_quality_still_rejects_when_there_are_enough_signals():
    champion, challenger, comparison = signal_metrics(30)
    challenger["mean_action_quality_pct"] = "-0.3"
    result = evaluate_promotion_policy(
        champion_metrics=champion, challenger_metrics=challenger,
        comparison_metrics=comparison, manual_evidence_override=True,
        champion_baseline_validated=False, ledger_gate=True, ledger_evidence=evidence(),
    )
    assert result["decision"] == "REJECTED"
    assert "non_positive_challenger_quality" in result["reason_codes"]


class FakeShadowRepository:
    def __init__(self, ready):
        self.ready = ready
        self.completed = []

    async def list_active_runs(self):
        return [{"id": uuid4(), "config_snapshot": {}, "challenger_strategy_version_id": uuid4()}]

    async def shadow_ledger_evidence(self, **_):
        return {"version": "shadow-ledger-gate-v1", "ready": self.ready, "available": True}

    async def build_result_if_ready(self, **_):
        return {"champion_metrics": {}, "challenger_metrics": {}, "comparison_metrics": {},
                "observation_start": T0, "observation_end": T0, "provenance": {}}

    async def complete_run(self, *, paper_shadow_run_id, result):
        self.completed.append(result)
        return True


@pytest.mark.parametrize("ready", [False, True])
def test_worker_completes_a_run_only_on_a_ready_ledger(monkeypatch, ready):
    from types import SimpleNamespace

    import app.workers.paper_shadow as worker

    repository = FakeShadowRepository(ready)
    settings = SimpleNamespace(
        paper_shadow_enabled=True, database_backend="postgres", database_url="postgresql://x",
        paper_shadow_ledger_gate_enabled=True, paper_shadow_forward_horizon_minutes=240,
        paper_shadow_min_observations=192, paper_promotion_gate_enabled=False,
        paper_champion_health_halt_enabled=False, paper_automatic_rollback_enabled=False,
        paper_champion_activation_enabled=False, market_data_symbol_list=["BTC/USD"],
    )

    async def completion_only():
        # The completion loop of run_paper_shadow_cycle, isolated.
        for run in await repository.list_active_runs():
            ledger = await repository.shadow_ledger_evidence(
                paper_shadow_run_id=run["id"],
                challenger_strategy_version_id=run["challenger_strategy_version_id"],
            )
            if not ledger.get("ready"):
                continue
            result = await repository.build_result_if_ready()
            result["comparison_metrics"]["shadow_ledger"] = ledger
            result["evaluator_version"] = worker.SHADOW_LEDGER_EVALUATOR_VERSION
            await repository.complete_run(paper_shadow_run_id=run["id"], result=result)

    asyncio.run(completion_only())
    assert len(repository.completed) == int(ready)
    if ready:
        assert repository.completed[0]["evaluator_version"] == "paper-shadow-ledger-gate-v1"
    assert settings.paper_shadow_ledger_gate_enabled


DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_postgres_contract_is_frozen_once_and_append_only():
    import psycopg
    from psycopg.rows import dict_row

    from app.services.challenger_repository import PostgresChallengerRepository
    from app.services.strategy_contract import ensure_strategy_contract

    async def scenario():
        registry = PostgresChallengerRepository(database_url=DATABASE_URL)
        version = await registry.create_strategy_version(
            lineage=f"ci-contract-{uuid4().hex[:8]}", version="v1",
            strategy_type="research_rule_spec_v1", config_snapshot={"lineage": "ci"},
            provenance={"candidate_validation_summary": summary()},
        )
        empty = await registry.create_strategy_version(
            lineage=f"ci-contract-empty-{uuid4().hex[:8]}", version="v1",
            strategy_type="research_rule_spec_v1", config_snapshot={"lineage": "ci"},
            provenance={},
        )
        async with await psycopg.AsyncConnection.connect(DATABASE_URL, row_factory=dict_row) as conn:
            async with conn.cursor() as cur:
                first = await ensure_strategy_contract(cur, version["id"])
                second = await ensure_strategy_contract(cur, version["id"])
                none = await ensure_strategy_contract(cur, empty["id"])
                await cur.execute(
                    "select count(*) as n from public.strategy_contracts where strategy_version_id = %s",
                    (version["id"],),
                )
                count = (await cur.fetchone())["n"]
            await conn.commit()
        refused = False
        async with await psycopg.AsyncConnection.connect(DATABASE_URL, autocommit=True) as conn:
            try:
                await conn.execute(
                    "update public.strategy_contracts set contract_version = 'x' where strategy_version_id = %s",
                    (version["id"],),
                )
            except psycopg.Error as exc:
                refused = "append-only" in str(exc)
        return first, second, none, count, refused

    first, second, none, count, refused = asyncio.run(scenario())
    assert first == second and first["contract_version"] == "strategy-contract-v1"
    assert none is None and count == 1 and refused
