"""Independent derivation of live decisions for V4_BASELINE.

Recomputes score and action from the row inputs and a genome without
score_agent or evaluate_agent_signal: live denominator (Python-Chief reserve
excluded, temporarily unavailable legacy weights retained), numerator over
available components only, thresholds, and the BUY-only required-component
and higher-timeframe vetoes. The golden runs carry no critic output.
"""

from decimal import Decimal

from app.services.seed_genome_capability import (
    SEED_GENOME_CAPABILITY_CONTRACTS,
)
from tests.agent_score_golden_values import PYTHON_CHIEF

ROLES = ("quant", "news", "macro", "chief")
ONE = Decimal("1")


def derive_live_decision(case: tuple, genome: dict) -> dict:
    (
        lineage,
        policy,
        engine,
        quant,
        news,
        macro,
        chief,
        news_available,
        macro_available,
        htf,
    ) = case[:10]
    python_chief = engine == PYTHON_CHIEF
    weights = {
        role: Decimal(str(genome["weights"][role])) for role in ROLES
    }
    values = {
        "quant": Decimal(quant),
        "news": Decimal(news) if news is not None else Decimal("0"),
        "macro": Decimal(macro) if macro is not None else Decimal("0"),
        "chief": (
            Decimal(chief)
            if not python_chief and chief is not None
            else Decimal("0")
        ),
    }
    available = {
        "quant": True,
        "news": news_available,
        "macro": macro_available,
        "chief": not python_chief and chief is not None,
    }
    if policy == "active-contributors-v2":
        denominator = sum(
            (abs(weights[r]) for r in ROLES if available[r]),
            Decimal("0"),
        )
    else:
        denominator = sum(
            (
                abs(weights[r])
                for r in ROLES
                if not (r == "chief" and python_chief)
            ),
            Decimal("0"),
        )
    numerator = None
    for role in ROLES:
        if available[role]:
            term = values[role] * weights[role]
            numerator = term if numerator is None else numerator + term
    score = max(-ONE, min(ONE, numerator / denominator))

    entry = Decimal(str(genome["entry_threshold"]))
    exit_ = Decimal(str(genome["exit_threshold"]))
    action = (
        "buy" if score >= entry else "sell" if score <= -exit_ else "hold"
    )
    if action == "buy":
        required = SEED_GENOME_CAPABILITY_CONTRACTS[lineage]["required"]
        if any(not available[role] for role in required):
            action = "hold"
        rules = (genome.get("higher_timeframe_entry_filter") or {}).get(
            "rules"
        ) or []
        for rule in rules:
            if htf == "none" or htf not in rule["allowed_biases"]:
                action = "hold"
    return {"score": score, "denominator": denominator, "action": action}
