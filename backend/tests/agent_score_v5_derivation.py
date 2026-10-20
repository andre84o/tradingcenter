"""Independent derivation of decisions for V5_BASELINE (step 5).

Recomputes live and replay decisions without evaluate_agent_signal,
score_agent, weighted_replay_decision or the filter functions. The V4 score
and action come from tests/agent_score_v4_derivation.py (itself independent of
the code); step 5 then adds two BUY-only vetoes:

- primary timeframe: the primary timeframe's Quant score must reach the entry
  threshold and at least one confirmation timeframe must be positive;
- News: available News below ``veto_below`` blocks the entry.

Removing 1m does not change the golden scores: every golden run gives each
timeframe the same Quant score, so the weighted Quant score equals that score
for any positive timeframe weights.
"""

from decimal import Decimal

from app.services.seed_genome_capability import (
    SEED_GENOME_CAPABILITY_CONTRACTS,
)
from tests.agent_score_v4_derivation import derive_live_decision

ZERO = Decimal("0")

PRIMARY_VETO = "primary_timeframe_veto"
NEWS_VETO = "news_veto"


def step5_veto(*, genome: dict, quant: str, news: str | None,
               news_available: bool) -> str | None:
    """First step-5 veto that blocks a BUY, or None."""
    if "primary_timeframe" in genome:
        timeframe_score = Decimal(quant)
        threshold = Decimal(str(genome["entry_threshold"]))
        if timeframe_score < threshold or not timeframe_score > ZERO:
            return PRIMARY_VETO
    config = genome.get("news_entry_filter")
    if (
        config
        and news_available
        and news is not None
        and Decimal(news) < Decimal(str(config["veto_below"]))
    ):
        return NEWS_VETO
    return None


def derive_v5_live_decision(case: tuple, genome: dict) -> dict:
    v4 = derive_live_decision(case, genome)
    action = v4["action"]
    veto = None
    if action == "buy":
        veto = step5_veto(
            genome=genome,
            quant=case[3],
            news=case[4],
            news_available=case[7],
        )
        if veto is not None:
            action = "hold"
    return {"score": v4["score"], "action": action, "veto": veto}


def live_change_label(*, v4_action: str, v5_action: str,
                      veto: str | None) -> str:
    if veto is None:
        return "unchanged"
    return f"{veto}:{v4_action}_to_{v5_action}"


def derive_v5_replay_vetoes(*, lineage: str, quant: str,
                            genome: dict) -> str:
    """Replay entry vetoes with every timeframe at ``quant`` and bullish.

    Historical News, Macro and Chief are unavailable, so the required-
    component gate vetoes lineages that require News or Macro, the
    higher-timeframe filter passes (bullish) and the News filter never
    vetoes.
    """
    vetoes = []
    required = SEED_GENOME_CAPABILITY_CONTRACTS[lineage]["required"]
    if any(role != "quant" for role in required):
        vetoes.append("required_component_gate")
    if "primary_timeframe" in genome:
        score = Decimal(quant)
        if score < Decimal(str(genome["entry_threshold"])) or not score > ZERO:
            vetoes.append("primary_timeframe_filter")
    return ",".join(vetoes) or "none"
