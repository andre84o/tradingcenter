"""What PAPER can run, as Strategy Lab discovery and the dashboard see it.

Operator decision 2026-10-25: discovery should know which rules PAPER runs
today, prefer strategies PAPER can run, and still be free to propose others
(PAPER learns a rule only when a strategy that passed needs it). Every
proposal is labelled "PAPER-klar" or "behöver i PAPER: ...".

Nothing here is a hand-written list. ``paper_capabilities`` compiles one
small probe spec per Strategy Lab element (stop type, take profit, ATR
trail, breakeven, partial exit, comparisons, confirmation timeframe, new
capability, each timeframe) with ``strategy_lab_spec.compile_genome`` and
asks PAPER's own activation check (``paper_activation.paper_runtime_compatibility``)
whether it would run it. When PAPER learns a rule, that check changes, so
the list, its fingerprint (part of the discovery evidence fingerprint: the
next run is a new analysis) and every proposal's label change with it.
``proposal_paper_readiness`` runs the same check on a proposal's own
compiled genomes, so the label never depends on what the AI believed.

One addition the activation check does not make: a genome with
``research_evaluation_interval_minutes`` (Strategy Lab timeframes below
15m) is validated deciding on every closed signal candle, while PAPER
decides on its runtime poll (``strategy_registry.research_evaluation_interval_for_genome``:
"PAPER/LIVE keep the runtime poll"). Such a strategy would trade
differently in PAPER than it was tested, so it is not labelled PAPER-ready
(``research_evaluation_interval_not_paper_supported``). Likewise a rule on a
synthesized research timeframe (``research_timeframe_synthesis.SYNTHETIC_TIMEFRAME_SOURCES``)
that the market-data feed cannot fetch natively
(``config.MARKET_DATA_CANDLE_INTERVALS``): 3h has no Kraken interval, so
PAPER has no 3h candles (``synthetic_research_timeframe_not_paper_supported:3h``).
30m is the exception the owner decided on 2026-10-25: PAPER fetches
Kraken's native 30m candle (``research_history_runtime``), which covers
the same complete UTC-aligned bucket the research synthesis builds from
two 15m candles; the parity was measured on Kraken data before the
change (``docs/strategy-lab-ai-discovery.md``, "PAPER capabilities and
tempo"). Remove these checks here when PAPER runs them and its activation
check says so.

Labels only: nothing here grants or refuses PAPER, changes a gate, a test,
the autopilot or a Champion. Activation keeps its own unchanged check.
"""

from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
from hashlib import sha256
from typing import Any

from app.config import MARKET_DATA_CANDLE_INTERVALS
from app.services.research_timeframe_synthesis import SYNTHETIC_TIMEFRAME_SOURCES
from app.services.strategy_registry import required_timeframes_for_genome
from app.services.strategy_lab_spec import (
    LAB_TIMEFRAMES,
    SPEC_VERSION,
    canonical_json,
    compile_genome,
    timeframe_label,
)

PAPER_CAPABILITIES_VERSION = "strategy-lab-paper-capabilities-v1"
STRATEGY_TYPE = "research_rule_spec_v1"
CADENCE_BLOCKER = "research_evaluation_interval_not_paper_supported"
SYNTHETIC_BLOCKER = "synthetic_research_timeframe_not_paper_supported"
_PROBE_LINEAGE = "strategy-lab-paper-probe"

# Trading tempo of a Strategy Lab timeframe (operator decision 2026-10-25):
# fast up to 15m, medium 30m to 4h, slow 1d.
TEMPOS = ("fast", "medium", "slow")
TEMPO_TIMEFRAMES: dict[str, tuple[int, ...]] = {
    "fast": tuple(t for t in LAB_TIMEFRAMES if t <= 15),
    "medium": tuple(t for t in LAB_TIMEFRAMES if 15 < t < 1440),
    "slow": tuple(t for t in LAB_TIMEFRAMES if t >= 1440),
}
# Never pushed by [TEMPO] (owner 2026-10-26; tempo_block).
UNPRIORITISED_TEMPOS = ("fast",)
TEMPO_DESCRIPTION = {
    "fast": "snabb: 1m-15m, kort hålltid (timmar)",
    "medium": "medel: 30m-4h, hålltid dagar",
    "slow": "långsam: 1d, hålltid veckor",
}


def tempo_of(timeframe: int) -> str:
    return next(t for t, frames in TEMPO_TIMEFRAMES.items() if int(timeframe) in frames)


def tempos_of(timeframes: list[int] | tuple[int, ...]) -> list[str]:
    found = {tempo_of(t) for t in timeframes or [] if int(t) in LAB_TIMEFRAMES}
    return [t for t in TEMPOS if t in found]


_BASE_RULE = {"feature": "rsi_14", "operator": "gt", "value": 50, "timeframe": "signal"}


def _base_spec(timeframe: int) -> dict[str, Any]:
    return {
        "version": SPEC_VERSION,
        "direction": "long",
        "symbols": ["BTC/USD"],
        "timeframes": [timeframe],
        "entry_rules": [dict(_BASE_RULE)],
        "exit_rules": [],
        "risk": {
            "stop": {"type": "atr", "atr_multiple": 2.0},
            "take_profit_rr": 2.0,
            "max_hold_hours": 48,
            "trailing_stop": None,
            "breakeven": None,
            "partial_exit": None,
        },
        "new_capabilities": [],
    }


def _probe(name: str, timeframe: int = 240) -> dict[str, Any]:
    """The base spec with exactly the element ``name``."""
    spec = _base_spec(timeframe)
    risk = spec["risk"]
    if name == "stop_percent":
        risk["stop"] = {"type": "percent", "percent": 2.0}
    elif name == "no_take_profit":
        risk["take_profit_rr"] = None
    elif name == "trailing_stop":
        risk["trailing_stop"] = {"atr_multiple": 3.0, "activation_r": None}
    elif name == "trailing_stop_activation_r":
        risk["trailing_stop"] = {"atr_multiple": 3.0, "activation_r": 1.0}
    elif name == "breakeven":
        risk["breakeven"] = {"trigger_r": 1.0, "offset_r": 0.0}
    elif name == "partial_exit":
        risk["partial_exit"] = {"trigger_r": 1.5, "fraction": 0.5}
    elif name == "comparison_rule":
        spec["entry_rules"].append(
            {"feature": "close_price", "operator": "gt", "compare_to": "ema_50", "timeframe": "signal"}
        )
    elif name == "exit_rule":
        spec["exit_rules"].append({"feature": "rsi_14", "operator": "lt", "value": 40, "timeframe": "signal"})
    elif name == "confirmation_timeframe":
        spec["entry_rules"].append({"feature": "adx_14", "operator": "gte", "value": 20, "timeframe": 1440})
    elif name == "new_capability":
        spec["new_capabilities"] = [{"name": "probe_capability", "description": "probe", "why": ""}]
        spec["entry_rules"].append(
            {"feature": "probe_capability", "operator": "gt", "value": 0, "timeframe": "signal", "unresolved": True}
        )
    return spec


# The elements a Strategy Lab spec can contain beyond the base (ATR stop,
# take profit, max hold, a numeric entry rule), in prompt order.
ELEMENTS = (
    "stop_atr",
    "stop_percent",
    "no_take_profit",
    "max_hold",
    "exit_rule",
    "comparison_rule",
    "confirmation_timeframe",
    "trailing_stop",
    "trailing_stop_activation_r",
    "breakeven",
    "partial_exit",
    "new_capability",
)


def genome_blockers(genome: dict[str, Any]) -> list[str]:
    """Why PAPER would not run this compiled genome as validated ([] = it
    would): PAPER's activation check plus the decision-cadence check."""
    from app.services.paper_activation import paper_runtime_compatibility

    try:
        _, reasons = paper_runtime_compatibility(genome=genome, strategy_type=STRATEGY_TYPE)
    except Exception as exc:  # noqa: BLE001 - an unexpected refusal is a blocker, never "ready"
        reasons = [f"paper_check_failed:{type(exc).__name__}"]
    out = list(reasons)
    if genome.get("research_evaluation_interval_minutes") is not None:
        out.append(CADENCE_BLOCKER)
    try:
        required = required_timeframes_for_genome(genome)
    except (ValueError, TypeError):
        required = []
    out += [
        f"{SYNTHETIC_BLOCKER}:{timeframe_label(int(tf))}"
        for tf in required
        if int(tf) in SYNTHETIC_TIMEFRAME_SOURCES and int(tf) not in MARKET_DATA_CANDLE_INTERVALS
    ]
    return sorted(set(out))


def _spec_blockers(spec: dict[str, Any], timeframe: int) -> list[str]:
    try:
        genome = compile_genome(spec, timeframe=timeframe, lineage=_PROBE_LINEAGE)
    except Exception as exc:  # noqa: BLE001
        return [f"not_compilable:{type(exc).__name__}"]
    return genome_blockers(genome)


def paper_capabilities() -> dict[str, Any]:
    """Which Strategy Lab elements and timeframes PAPER runs, from PAPER's
    own check. Deterministic; ``fingerprint`` changes when PAPER does (a
    deploy, so one computation per process is enough)."""
    return deepcopy(_paper_capabilities())


@lru_cache(maxsize=1)
def _paper_capabilities() -> dict[str, Any]:
    elements = {name: _spec_blockers(_probe(name), 240) for name in ELEMENTS}
    timeframes = {timeframe_label(tf): _spec_blockers(_base_spec(tf), tf) for tf in LAB_TIMEFRAMES}
    body = {"elements": elements, "timeframes": timeframes}
    return {
        "version": PAPER_CAPABILITIES_VERSION,
        "supported": [k for k, v in elements.items() if not v],
        "not_supported": {k: v for k, v in elements.items() if v},
        "timeframes_supported": [k for k, v in timeframes.items() if not v],
        "timeframes_not_supported": {k: v for k, v in timeframes.items() if v},
        "fingerprint": sha256(canonical_json(body).encode("utf-8")).hexdigest(),
    }


def spec_elements(spec: dict[str, Any]) -> list[str]:
    """The ``ELEMENTS`` a normalized Strategy Lab spec uses."""
    risk = spec.get("risk") or {}
    stop = risk.get("stop") or {}
    rules = list(spec.get("entry_rules") or []) + list(spec.get("exit_rules") or [])
    used = {"max_hold"}
    used.add("stop_percent" if stop.get("type") == "percent" else "stop_atr")
    if risk.get("take_profit_rr") is None:
        used.add("no_take_profit")
    if spec.get("exit_rules"):
        used.add("exit_rule")
    if any(r.get("compare_to") for r in rules):
        used.add("comparison_rule")
    if any(r.get("timeframe") not in (None, "signal") for r in rules):
        used.add("confirmation_timeframe")
    trail = risk.get("trailing_stop")
    if trail:
        used.add("trailing_stop_activation_r" if trail.get("activation_r") else "trailing_stop")
    if risk.get("breakeven"):
        used.add("breakeven")
    if risk.get("partial_exit"):
        used.add("partial_exit")
    if spec.get("new_capabilities") or any(r.get("unresolved") for r in rules):
        used.add("new_capability")
    return [e for e in ELEMENTS if e in used]


def proposal_paper_readiness(
    spec: dict[str, Any] | None,
    *,
    capabilities: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Whether PAPER would run a proposal's compiled strategy, per timeframe.

    ``paper_ready`` comes from PAPER's check on the proposal's own genomes;
    ``missing`` names the spec elements and timeframes PAPER lacks (from the
    probes), ``blockers`` the raw codes. None without a usable spec."""
    if not isinstance(spec, dict) or not spec.get("timeframes"):
        return None
    caps = capabilities or _paper_capabilities()
    per_timeframe: dict[str, list[str]] = {}
    for tf in spec["timeframes"]:
        per_timeframe[timeframe_label(int(tf))] = _spec_blockers(spec, int(tf))
    blockers = sorted({b for codes in per_timeframe.values() for b in codes})
    missing = [e for e in spec_elements(spec) if e in caps["not_supported"]]
    missing += [
        f"timeframe:{label}" for label in per_timeframe
        if label in caps["timeframes_not_supported"]
    ]
    if blockers and not missing:
        # PAPER refuses for a reason no single element explains: show it.
        missing = list(blockers)
    return {
        "version": PAPER_CAPABILITIES_VERSION,
        "paper_ready": not blockers,
        "ready_timeframes": [k for k, v in per_timeframe.items() if not v],
        "missing": missing,
        "blockers": blockers,
        "capabilities_fingerprint": caps["fingerprint"],
    }


def prompt_block(capabilities: dict[str, Any]) -> dict[str, Any]:
    """The [PAPER] block of the discovery prompt (no fingerprint)."""
    return {
        "beskrivning": (
            "Vad PAPER (simulerad handel) kan köra i dag, framräknat ur PAPER:s egen kontroll. "
            "En strategi blir bara Champion om PAPER kan köra den som den testades."
        ),
        "kan_kora": capabilities["supported"],
        "kan_inte_kora": sorted(capabilities["not_supported"]),
        "tidsramar_kan_kora": capabilities["timeframes_supported"],
        "tidsramar_kan_inte_kora": sorted(capabilities["timeframes_not_supported"]),
    }


def tempo_block(
    previous: list[dict[str, Any]],
    universe_minutes: dict[str, list[int]],
    capabilities: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The [TEMPO] block: the three tempos, the earlier proposals per tempo
    and the testable tempos with the fewest, which this run should cover.

    With ``capabilities`` it also lists the testable timeframes PAPER can
    run, least used by earlier proposals first (``prova_tidsramar``), so a
    timeframe nobody has tried (30m on 2026-10-25) comes first; on a tie
    the longer timeframe first.

    The fast tempo (15m and shorter) is never prioritised or offered for
    exploration (owner 2026-10-26): it pays the round-trip cost most often
    and the 15m/1h strategies tested so far lost on costs. The AI may still
    propose it when the evidence is strong."""
    from collections import Counter

    counts: Counter[str] = Counter()
    used: Counter[int] = Counter()
    for p in previous:
        frames = [m for m in (_minutes(t) for t in p.get("timeframes") or []) if m]
        used.update(frames)
        for tempo in tempos_of(frames):
            counts[tempo] += 1
    testable = {t for tfs in universe_minutes.values() for t in tfs}
    available = [t for t in TEMPOS if t not in UNPRIORITISED_TEMPOS
                 and any(tf in testable for tf in TEMPO_TIMEFRAMES[t])]
    least = sorted(available, key=lambda t: (counts[t], TEMPOS.index(t)))
    block: dict[str, Any] = {
        "tempon": {t: TEMPO_DESCRIPTION[t] for t in TEMPOS},
        "tidigare_per_tempo": {t: counts[t] for t in TEMPOS},
        "prioritera": least,
    }
    if capabilities is not None:
        ready = set(capabilities["timeframes_supported"])
        frames = sorted(
            (tf for tf in testable if timeframe_label(tf) in ready
             and tempo_of(tf) not in UNPRIORITISED_TEMPOS),
            key=lambda tf: (used[tf], -tf),
        )
        block["prova_tidsramar"] = [
            {"tidsram": timeframe_label(tf), "tidigare_forslag": used[tf]} for tf in frames
        ]
    return block


def _minutes(label: Any) -> int | None:
    text = str(label or "")
    try:
        if text.isdigit():
            return int(text)
        if text.endswith("m"):
            return int(text[:-1])
        if text.endswith("h"):
            return int(text[:-1]) * 60
        if text.endswith("d"):
            return int(text[:-1]) * 1440
    except ValueError:
        return None
    return None


__all__ = [
    "CADENCE_BLOCKER",
    "ELEMENTS",
    "PAPER_CAPABILITIES_VERSION",
    "TEMPOS",
    "genome_blockers",
    "paper_capabilities",
    "prompt_block",
    "proposal_paper_readiness",
    "spec_elements",
    "tempo_block",
    "tempo_of",
    "tempos_of",
]
