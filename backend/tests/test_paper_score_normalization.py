"""paper-nonzero-contributors-v3: PAPER/Shadow runtime score denominator.

Decision 2026-10-20: in PAPER and PAPER Shadow a neutral (zero) or
unavailable component no longer dilutes a weighted_signal_v1 seed agent's
score. Replay/backtests never pass the runtime policy and keep their
denominator; the required-component gate keeps blocking BUY without a
required component.
"""

from decimal import Decimal

from app.config import Settings
from app.domain.models import TradeAction
from app.services.agent_strategy import (
    SCORE_NORMALIZATION_LEGACY_V1,
    SCORE_NORMALIZATION_NONZERO_V3,
    SEED_AGENT_GENOMES,
    evaluate_agent_signal,
    score_agent,
)
from app.services.paper_shadow import evaluate_shadow_signal
from app.services.risk import RiskContext, evaluate_risk

import pytest

AVAILABLE = {"quant": True, "news": True, "macro": True, "chief": False}


def _genome(lineage: str) -> dict:
    return dict(
        next(g for g in SEED_AGENT_GENOMES if g["lineage"] == lineage)
    )


def _score(policy: str, *, quant: str, news: str = "0", macro: str = "0"):
    return score_agent(
        genome=_genome("balanced-day"),
        quant=Decimal(quant),
        news=Decimal(news),
        macro=Decimal(macro),
        chief=Decimal("0"),
        component_availability=AVAILABLE,
        normalization_policy=policy,
        exclude_python_chief_reserve=True,
    )


def test_nonzero_v3_drops_neutral_components_from_denominator() -> None:
    legacy = _score(SCORE_NORMALIZATION_LEGACY_V1, quant="1")
    nonzero = _score(SCORE_NORMALIZATION_NONZERO_V3, quant="1")

    # Legacy divides Quant by Q+N+M = 1.0+0.9+0.7.
    assert legacy.denominator == Decimal("2.6")
    assert legacy.score.quantize(Decimal("0.001")) == Decimal("0.385")
    assert nonzero.denominator == Decimal("1.0")
    assert nonzero.score == Decimal("1")
    assert nonzero.denominator_components == {
        "quant": Decimal("1.0"),
        "news": Decimal("0"),
        "macro": Decimal("0"),
        "chief": Decimal("0"),
    }


def test_nonzero_v3_keeps_nonzero_components_in_denominator() -> None:
    # A bearish News reading is evidence and stays in the denominator.
    result = _score(
        SCORE_NORMALIZATION_NONZERO_V3, quant="1", news="-0.5", macro="0"
    )
    assert result.denominator == Decimal("1.9")
    assert result.score == (Decimal("1.0") - Decimal("0.45")) / Decimal("1.9")


def test_nonzero_v3_drops_unavailable_components() -> None:
    result = score_agent(
        genome=_genome("balanced-day"),
        quant=Decimal("0.5"),
        news=Decimal("0.8"),
        macro=Decimal("0"),
        chief=Decimal("0"),
        component_availability={
            "quant": True,
            "news": False,
            "macro": True,
            "chief": False,
        },
        normalization_policy=SCORE_NORMALIZATION_NONZERO_V3,
        exclude_python_chief_reserve=True,
    )
    assert result.denominator == Decimal("1.0")
    assert result.score == Decimal("0.5")


def _neutral_run(quant: float) -> dict:
    """Quant bullish at ``quant`` on every timeframe, News 0, Macro neutral."""
    timeframes = {
        tf: {"score": quant, "bias": "bullish", "close_price": "100"}
        for tf in ("1", "5", "15", "60")
    }
    timeframes["240"] = {"score": 0.5, "bias": "bullish"}
    return {
        "outputs": [
            {
                "role": "quant",
                "output": {
                    "symbols": {
                        "BTC/USD": {"bias": "bullish", "strength": quant}
                    }
                },
            },
            {"role": "news", "output": {"events": []}},
            {"role": "macro", "output": {"macro_regime": "neutral"}},
            {
                "role": "critic",
                "output": {
                    "risk_level": "low",
                    "per_symbol": {
                        "BTC/USD": {
                            "risk_level": "low",
                            "block_entry": False,
                            "warning": "",
                        }
                    },
                },
            },
        ],
        "final_decisions": {
            "decision_engine": "python_agent_strategy_v2",
            "decisions": [],
        },
        "quant_context": {"BTC/USD": timeframes},
    }


def test_balanced_day_reaches_threshold_with_neutral_macro_and_zero_news() -> None:
    genome = _genome("balanced-day")

    paper = evaluate_agent_signal(
        genome=genome,
        symbol="BTC/USD",
        intelligence_run=_neutral_run(0.6),
        runtime_score_normalization=SCORE_NORMALIZATION_NONZERO_V3,
    )

    assert paper.snapshot["components"]["news"] == 0.0
    assert paper.snapshot["components"]["macro"] == 0.0
    assert paper.snapshot["score_normalization_policy"] == (
        SCORE_NORMALIZATION_NONZERO_V3
    )
    assert paper.snapshot["runtime_score_normalization"] == {
        "requested": SCORE_NORMALIZATION_NONZERO_V3,
        "applied": True,
        "reason": "applied",
    }
    assert paper.snapshot["score_denominator"] == 1.0
    assert paper.score >= Decimal(str(genome["entry_threshold"]))
    assert paper.snapshot["required_component_gate"]["passed"] is True
    assert paper.action == TradeAction.BUY


def test_replay_path_without_runtime_policy_is_unchanged() -> None:
    genome = _genome("balanced-day")

    replay = evaluate_agent_signal(
        genome=genome,
        symbol="BTC/USD",
        intelligence_run=_neutral_run(0.6),
    )

    assert replay.snapshot["score_normalization_policy"] == (
        SCORE_NORMALIZATION_LEGACY_V1
    )
    assert replay.snapshot["runtime_score_normalization"] is None
    assert replay.snapshot["score_denominator"] == pytest.approx(2.6)
    assert replay.score < Decimal(str(genome["entry_threshold"]))
    assert replay.action == TradeAction.HOLD


def test_paper_shadow_scores_weighted_champion_like_paper() -> None:
    genome = _genome("balanced-day")
    shadow = evaluate_shadow_signal(
        genome=genome,
        symbol="BTC/USD",
        intelligence_run=_neutral_run(0.6),
        runtime_score_normalization=SCORE_NORMALIZATION_NONZERO_V3,
    )
    assert shadow["action"] == "BUY"
    assert shadow["snapshot"]["score_normalization_policy"] == (
        SCORE_NORMALIZATION_NONZERO_V3
    )


def test_genome_cannot_select_runtime_policy_itself() -> None:
    # A genome naming v3 is not honoured: replay of such a genome stays
    # legacy, so v3 can never reach a backtest through the genome.
    genome = _genome("balanced-day")
    genome["score_normalization_policy"] = SCORE_NORMALIZATION_NONZERO_V3

    replay = evaluate_agent_signal(
        genome=genome,
        symbol="BTC/USD",
        intelligence_run=_neutral_run(0.6),
    )
    assert replay.snapshot["score_normalization_policy"] == (
        SCORE_NORMALIZATION_LEGACY_V1
    )

    paper = evaluate_agent_signal(
        genome=genome,
        symbol="BTC/USD",
        intelligence_run=_neutral_run(0.6),
        runtime_score_normalization=SCORE_NORMALIZATION_NONZERO_V3,
    )
    assert paper.snapshot["runtime_score_normalization"]["applied"] is False
    assert paper.snapshot["runtime_score_normalization"]["reason"] == (
        "genome_explicit_policy"
    )


def test_runtime_policy_skips_genome_without_required_contract() -> None:
    genome = _genome("balanced-day")
    genome["lineage"] = "unknown-lineage"

    paper = evaluate_agent_signal(
        genome=genome,
        symbol="BTC/USD",
        intelligence_run=_neutral_run(0.6),
        runtime_score_normalization=SCORE_NORMALIZATION_NONZERO_V3,
    )
    assert paper.snapshot["score_normalization_policy"] == (
        SCORE_NORMALIZATION_LEGACY_V1
    )
    assert paper.snapshot["runtime_score_normalization"]["reason"] == (
        "required_component_contract_unresolved"
    )


def test_required_gate_still_blocks_buy_when_macro_unavailable() -> None:
    genome = _genome("balanced-day")
    run = _neutral_run(0.9)
    for output in run["outputs"]:
        if output["role"] == "macro":
            output["output"] = {
                "macro_regime": "neutral",
                "agent_disabled": True,
                "disabled_reason": "snapshot missing",
            }

    paper = evaluate_agent_signal(
        genome=genome,
        symbol="BTC/USD",
        intelligence_run=run,
        runtime_score_normalization=SCORE_NORMALIZATION_NONZERO_V3,
    )

    assert paper.score >= Decimal(str(genome["entry_threshold"]))
    assert paper.action == TradeAction.HOLD
    assert paper.snapshot["required_component_veto_applied"] is True
    assert paper.snapshot["required_component_gate"][
        "missing_required_components"
    ] == ["macro"]


def test_settings_default_and_allowed_values() -> None:
    assert Settings().paper_score_normalization_policy == (
        SCORE_NORMALIZATION_NONZERO_V3
    )
    assert Settings(
        paper_score_normalization_policy=SCORE_NORMALIZATION_LEGACY_V1
    ).paper_score_normalization_policy == SCORE_NORMALIZATION_LEGACY_V1
    with pytest.raises(ValueError):
        Settings(paper_score_normalization_policy="active-contributors-v2")


def _risk_context(**overrides) -> RiskContext:
    values = {
        "agent_status": "active",
        "net_equity_usd": Decimal("100"),
        "peak_net_equity_usd": Decimal("100"),
        "cash_balance_usd": Decimal("100"),
        "position_quantity": Decimal("0"),
        "market_price_usd": Decimal("100"),
        "last_trade_at": None,
        "genome": {
            "min_confidence": 0.30,
            "risk_per_trade_pct": 0.01,
            "max_position_pct": 0.20,
            "stop_loss_pct": 0.02,
            "take_profit_rr": 2.0,
            "max_drawdown_pct": 0.20,
            "cooldown_minutes": 30,
        },
        # Other agents lost 40% of the colony today.
        "colony_starting_net_equity_usd": Decimal("500"),
        "colony_current_net_equity_usd": Decimal("300"),
        "colony_total_exposure_usd": Decimal("450"),
    }
    values.update(overrides)
    return RiskContext(**values)


def test_agent_entry_is_independent_of_other_agents_losses() -> None:
    # COLONY_MAX_DAILY_LOSS_PCT=0 and COLONY_MAX_TOTAL_EXPOSURE_PCT=0 (the
    # production setting since 2026-10-20) switch the colony-wide guards
    # off, so other agents' losses and exposure never block this entry.
    settings = Settings()
    assert settings.colony_max_daily_loss_pct == 0
    assert settings.colony_max_total_exposure_pct == 0
    independent = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.90"),
        context=_risk_context(
            colony_max_daily_loss_pct=settings.colony_max_daily_loss_pct,
            colony_max_total_exposure_pct=(
                settings.colony_max_total_exposure_pct
            ),
        ),
    )
    assert independent.approved is True

    coupled = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.90"),
        context=_risk_context(colony_max_daily_loss_pct=Decimal("0.10")),
    )
    assert coupled.approved is False
    assert coupled.reason == "colony_daily_loss_guard"
