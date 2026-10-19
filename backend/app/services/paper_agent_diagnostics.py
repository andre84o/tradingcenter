"""Read-only PAPER agent diagnostics.

Deterministic, side-effect free building blocks for:

* attribution of closed PAPER position episodes (entry context, risk,
  execution friction, path, exit) and aggregation per lineage/exit reason;
* ``legacy-retained-v1`` vs ``active-contributors-v2`` score normalization on
  identical persisted decision inputs, with the required-component gate kept
  separate from normalization and from the strategy threshold;
* signal replay of weighted genomes over persisted per-minute decision inputs
  (timeframe scores) for ablation, without new historical walk-forward runs;
* exit-policy counterfactuals on the same entries over persisted 1m candles;
* the economic entry gate candidate applied to the same entries.

Nothing here writes to the database or changes PAPER/LIVE behavior. All
counterfactual output is diagnostic and must not be treated as production
evidence without the existing Replay -> purged walk-forward -> regime ->
consistency -> PAPER shadow chain.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
from decimal import Decimal, InvalidOperation
from statistics import median
from typing import Any, Callable, Iterable

from app.services.agent_strategy import (
    SCORE_FORMULA_VERSION,
    SCORE_NORMALIZATION_ACTIVE_V2,
    SCORE_NORMALIZATION_LEGACY_V1,
    evaluate_required_component_gate,
    score_agent,
)
from app.services.loss_path_analyzer import estimate_break_even_mfe_pct

logger = logging.getLogger(__name__)

DIAGNOSTICS_VERSION = "paper-agent-diagnostics-v1"

# Diagnostic-only third normalization: drop only the structurally retired
# Python-Chief neutral reserve, keep temporarily unavailable components in the
# denominator. Never a runtime policy; reported for comparison.
SCORE_NORMALIZATION_CONFIGURED_COMPONENTS = (
    "diagnostic-configured-components-no-chief-reserve"
)

EXIT_POLICY_RUNTIME = "A_runtime_sl_tp_maxhold_score_exit"
EXIT_POLICY_PROTECTIVE_ONLY = "B_sl_tp_maxhold_only"
EXIT_POLICY_PROFIT_PROTECTION = "C_profit_protection_trailing_v1"
EXIT_POLICY_SCORE_ONLY = "D_score_exit_isolated_with_maxhold"
EXIT_POLICIES = (
    EXIT_POLICY_RUNTIME,
    EXIT_POLICY_PROTECTIVE_ONLY,
    EXIT_POLICY_PROFIT_PROTECTION,
    EXIT_POLICY_SCORE_ONLY,
)
# Same frozen candidate as profit_protection_historical
# (profit-protection-trailing-v1: +1.0% activation / 0.5% trail).
PROFIT_PROTECTION_ACTIVATION_PCT = Decimal("1.0")
PROFIT_PROTECTION_TRAIL_PCT = Decimal("0.5")

ZERO = Decimal("0")
ONE = Decimal("1")
HUNDRED = Decimal("100")
BPS = Decimal("10000")
_COMPONENTS = ("quant", "news", "macro")


def _d(value: Any, default: Decimal | None = None) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return default
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return default
    return result if result.is_finite() else default


def _f(value: Decimal | None) -> float | None:
    return None if value is None else float(value)


def evidence_strength(sample_size: int) -> str:
    if sample_size < 10:
        return "anecdotal_n_lt_10"
    if sample_size < 30:
        return "weak_n_lt_30"
    if sample_size < 100:
        return "moderate_n_lt_100"
    return "substantial_n_ge_100"


def _quantiles(values: list[float]) -> dict[str, float | None]:
    if not values:
        return {"n": 0, "min": None, "p25": None, "p50": None,
                "p75": None, "p90": None, "max": None, "mean": None}
    ordered = sorted(values)

    def q(fraction: float) -> float:
        index = min(len(ordered) - 1, max(0, round(fraction * (len(ordered) - 1))))
        return ordered[index]

    return {
        "n": len(ordered),
        "min": ordered[0],
        "p25": q(0.25),
        "p50": q(0.50),
        "p75": q(0.75),
        "p90": q(0.90),
        "max": ordered[-1],
        "mean": sum(ordered) / len(ordered),
    }


# ---------------------------------------------------------------------------
# Score normalization comparison
# ---------------------------------------------------------------------------


def score_under_policy(
    *,
    components: dict[str, Any],
    weights: dict[str, Any],
    contribution_available: dict[str, bool],
    policy: str,
    python_chief: bool = True,
    chief_score: Any = 0,
    score_formula_version: str | None = None,
) -> tuple[Decimal, Decimal]:
    """Recompute a persisted decision's weighted score under ``policy``.

    Delegates to the runtime ``score_agent``. For ``legacy-retained-v1`` the
    denominator follows the decision's persisted ``score_formula_version``:
    the current version excludes the Python-Chief reserve, while a missing
    (pre-``score-agent-availability-v2``) version keeps it, as those
    decisions were scored. Either way an unavailable component adds no
    numerator term; pre-fix decisions only differ from their stored score if
    an unavailable output carried a non-neutral value.
    """
    configured_weights = {
        role: _d(weights.get(role), ONE)
        for role in ("quant", "news", "macro", "chief")
    }
    chief_available = not python_chief and bool(
        contribution_available.get("chief")
    )
    availability = {
        role: bool(contribution_available.get(role))
        for role in _COMPONENTS
    }
    availability["chief"] = chief_available
    if policy == SCORE_NORMALIZATION_ACTIVE_V2:
        normalization_policy = SCORE_NORMALIZATION_ACTIVE_V2
        exclude_reserve = python_chief
    elif policy == SCORE_NORMALIZATION_CONFIGURED_COMPONENTS:
        normalization_policy = SCORE_NORMALIZATION_LEGACY_V1
        exclude_reserve = python_chief
    else:
        normalization_policy = SCORE_NORMALIZATION_LEGACY_V1
        exclude_reserve = (
            python_chief
            and score_formula_version == SCORE_FORMULA_VERSION
        )
    result = score_agent(
        genome={"weights": configured_weights},
        quant=_d(components.get("quant"), ZERO),
        news=_d(components.get("news"), ZERO),
        macro=_d(components.get("macro"), ZERO),
        chief=ZERO if python_chief else _d(chief_score, ZERO),
        component_availability=availability,
        normalization_policy=normalization_policy,
        exclude_python_chief_reserve=exclude_reserve,
    )
    return result.score, result.denominator


def compare_score_normalization(
    rows: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    """Compare normalization policies on identical persisted inputs.

    Each row is a persisted weighted decision::

        {"lineage", "genome", "components", "contribution_available"|None,
         "higher_timeframe_passed"|None, "critic_block_entry",
         "python_chief", "score_formula_version"|None}

    The legacy policy uses each decision's persisted formula version;
    decisions without one are scored with the pre-fix legacy formula and
    counted in ``legacy_formula_decisions`` with a logged warning.

    The required-component gate, score normalization and strategy threshold
    are evaluated as three separate stages.
    """
    policies = (
        SCORE_NORMALIZATION_LEGACY_V1,
        SCORE_NORMALIZATION_ACTIVE_V2,
        SCORE_NORMALIZATION_CONFIGURED_COMPONENTS,
    )
    by_lineage: dict[str, dict[str, Any]] = {}
    legacy_formula_decisions = 0
    for row in rows:
        lineage = str(row.get("lineage") or "unknown")
        genome = row.get("genome") or {}
        if not isinstance(genome, dict):
            continue
        components = row.get("components") or {}
        known = isinstance(row.get("contribution_available"), dict)
        available = (
            {
                role: bool(row["contribution_available"].get(role))
                for role in _COMPONENTS
            }
            if known
            else {role: True for role in _COMPONENTS}
        )
        threshold = _d(genome.get("entry_threshold"), Decimal("0.35"))
        bucket = by_lineage.setdefault(
            lineage,
            {
                "decisions": 0,
                "availability_unknown_decisions": 0,
                "unavailable_component_sets": {},
                "scores": {policy: [] for policy in policies},
                "margins": {policy: [] for policy in policies},
                "crossings": {policy: 0 for policy in policies},
                "crossings_after_required_gate": {
                    policy: 0 for policy in policies
                },
                "crossings_after_all_entry_filters": {
                    policy: 0 for policy in policies
                },
                "newly_reachable_v2_vs_legacy": 0,
                "false_newly_reachable_v2": 0,
                "legacy_crossings_failing_required_contract": 0,
                "chief_reserve_score_delta": [],
                "unavailable_component_score_delta": [],
            },
        )
        bucket["decisions"] += 1
        if not known:
            bucket["availability_unknown_decisions"] += 1
        missing = tuple(
            role for role in _COMPONENTS if not available[role]
        )
        key = ",".join(missing) or "none"
        bucket["unavailable_component_sets"][key] = (
            bucket["unavailable_component_sets"].get(key, 0) + 1
        )

        gate = evaluate_required_component_gate(
            genome=genome,
            normalization_policy=SCORE_NORMALIZATION_ACTIVE_V2,
            contribution_available=available,
        )
        filters_pass = (
            row.get("higher_timeframe_passed") is not False
            and not bool(row.get("critic_block_entry"))
        )
        score_formula_version = row.get("score_formula_version")
        if score_formula_version is None:
            legacy_formula_decisions += 1
        scores: dict[str, Decimal] = {}
        for policy in policies:
            score, _ = score_under_policy(
                components=components,
                weights=genome.get("weights") or {},
                contribution_available=available,
                policy=policy,
                python_chief=bool(row.get("python_chief", True)),
                score_formula_version=score_formula_version,
            )
            scores[policy] = score
            bucket["scores"][policy].append(float(score))
            bucket["margins"][policy].append(float(score - threshold))
            if score >= threshold:
                bucket["crossings"][policy] += 1
                if gate["passed"]:
                    bucket["crossings_after_required_gate"][policy] += 1
                    if filters_pass:
                        bucket["crossings_after_all_entry_filters"][
                            policy
                        ] += 1
        legacy = scores[SCORE_NORMALIZATION_LEGACY_V1]
        v2 = scores[SCORE_NORMALIZATION_ACTIVE_V2]
        configured = scores[SCORE_NORMALIZATION_CONFIGURED_COMPONENTS]
        if v2 >= threshold > legacy:
            bucket["newly_reachable_v2_vs_legacy"] += 1
            if not gate["passed"]:
                bucket["false_newly_reachable_v2"] += 1
        if legacy >= threshold and not gate["passed"]:
            bucket["legacy_crossings_failing_required_contract"] += 1
        bucket["chief_reserve_score_delta"].append(
            float(configured - legacy)
        )
        bucket["unavailable_component_score_delta"].append(
            float(v2 - configured)
        )

    report: dict[str, Any] = {}
    for lineage, bucket in sorted(by_lineage.items()):
        report[lineage] = {
            "decisions": bucket["decisions"],
            "evidence_strength": evidence_strength(bucket["decisions"]),
            "availability_unknown_decisions": bucket[
                "availability_unknown_decisions"
            ],
            "unavailable_component_sets": bucket[
                "unavailable_component_sets"
            ],
            "score_distribution": {
                policy: _quantiles(values)
                for policy, values in bucket["scores"].items()
            },
            "threshold_margin": {
                policy: _quantiles(values)
                for policy, values in bucket["margins"].items()
            },
            "buy_crossings": bucket["crossings"],
            "buy_crossings_after_required_gate": bucket[
                "crossings_after_required_gate"
            ],
            "buy_crossings_after_all_entry_filters": bucket[
                "crossings_after_all_entry_filters"
            ],
            "newly_reachable_v2_vs_legacy": bucket[
                "newly_reachable_v2_vs_legacy"
            ],
            "false_newly_reachable_v2_blocked_by_required_gate": bucket[
                "false_newly_reachable_v2"
            ],
            "legacy_crossings_failing_required_contract": bucket[
                "legacy_crossings_failing_required_contract"
            ],
            "python_chief_neutral_reserve_effect": _quantiles(
                bucket["chief_reserve_score_delta"]
            ),
            "unavailable_component_rescaling_effect": _quantiles(
                bucket["unavailable_component_score_delta"]
            ),
        }
    if legacy_formula_decisions:
        logger.warning(
            "score normalization comparison: %s decisions lack "
            "score_formula_version; scored with the pre-fix legacy formula",
            legacy_formula_decisions,
        )
    return {
        "version": DIAGNOSTICS_VERSION,
        "legacy_formula_decisions": legacy_formula_decisions,
        "policies": list(policies),
        "stages": [
            "required_component_gate",
            "score_normalization",
            "strategy_threshold",
            "critic_and_higher_timeframe_entry_filters",
        ],
        "lineages": report,
    }


# ---------------------------------------------------------------------------
# Exit simulation
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Candle:
    open_time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    interval_minutes: int = 1

    @property
    def close_time(self) -> datetime:
        return self.open_time + timedelta(minutes=self.interval_minutes)


@dataclass(frozen=True)
class ScorePoint:
    at: datetime
    price: Decimal
    score: Decimal


@dataclass(frozen=True)
class Friction:
    fee_bps: Decimal
    slippage_bps: Decimal

    @property
    def fee(self) -> Decimal:
        return self.fee_bps / BPS

    @property
    def slippage(self) -> Decimal:
        return self.slippage_bps / BPS


def simulate_long_exit(
    *,
    policy: str,
    entry_at: datetime,
    entry_reference_price: Decimal,
    candles: list[Candle],
    score_path: list[ScorePoint],
    stop_loss_pct: Decimal,
    take_profit_rr: Decimal,
    max_hold_minutes: int,
    exit_threshold: Decimal,
    friction: Friction,
    entry_fill_price: Decimal | None = None,
) -> dict[str, Any]:
    """Simulate one long position under one exit policy.

    Conventions mirror PAPER: BUY fills at reference*(1+slippage), SELL fills
    at trigger*(1-slippage), fee charged on both notionals. SL/TP levels are
    computed from the reference price like Risk Guard. Intrabar ambiguity
    (stop and target in the same 1m candle) resolves to the stop
    (conservative). Candles that opened before the entry are skipped because
    their post-entry path is unknown.
    """
    if policy not in EXIT_POLICIES:
        raise ValueError(f"unknown exit policy: {policy}")
    reference = entry_reference_price
    entry_fill = entry_fill_price or reference * (ONE + friction.slippage)
    use_protective = policy != EXIT_POLICY_SCORE_ONLY
    use_score = policy in {EXIT_POLICY_RUNTIME, EXIT_POLICY_SCORE_ONLY}
    use_trail = policy == EXIT_POLICY_PROFIT_PROTECTION
    stop = reference * (ONE - stop_loss_pct) if use_protective else None
    target = (
        reference * (ONE + stop_loss_pct * take_profit_rr)
        if use_protective
        else None
    )
    deadline = entry_at + timedelta(minutes=max_hold_minutes)
    scores = sorted(
        (point for point in score_path if point.at > entry_at),
        key=lambda point: point.at,
    )
    score_index = 0
    high_water = entry_fill
    max_high = entry_fill
    min_low = entry_fill
    ambiguous = False
    exit_reference: Decimal | None = None
    exit_at: datetime | None = None
    reason = "data_end"

    path = [candle for candle in candles if candle.open_time >= entry_at]
    for candle in path:
        while (
            use_score
            and score_index < len(scores)
            and scores[score_index].at <= candle.open_time
        ):
            point = scores[score_index]
            score_index += 1
            if point.at >= deadline:
                break
            if point.score <= -exit_threshold:
                exit_reference = point.price
                exit_at = point.at
                reason = "score_exit"
                break
        if exit_reference is not None:
            break
        if candle.open_time >= deadline:
            exit_reference = candle.open
            exit_at = candle.open_time
            reason = "maximum_holding_time_exit"
            break

        effective_stop = stop
        trailing_active = False
        if use_trail and high_water >= entry_fill * (
            ONE + PROFIT_PROTECTION_ACTIVATION_PCT / HUNDRED
        ):
            trail = high_water * (ONE - PROFIT_PROTECTION_TRAIL_PCT / HUNDRED)
            if effective_stop is None or trail > effective_stop:
                effective_stop = trail
                trailing_active = True

        stop_hit = effective_stop is not None and candle.low <= effective_stop
        target_hit = target is not None and candle.high >= target
        if stop_hit and target_hit:
            ambiguous = True
        if not stop_hit:
            # When the stop triggers, the high's intrabar ordering is unknown;
            # it is conservatively excluded from MFE.
            max_high = max(max_high, candle.high)
        min_low = min(min_low, candle.low)
        if stop_hit:
            exit_reference = min(effective_stop, candle.open)
            exit_at = candle.open_time
            reason = (
                "profit_protection_trailing_exit"
                if trailing_active
                else "stop_loss_exit"
            )
            break
        if target_hit:
            exit_reference = max(target, candle.open)
            exit_at = candle.open_time
            reason = "take_profit_exit"
            break
        high_water = max(high_water, candle.high)

    complete = exit_reference is not None
    if exit_reference is None:
        if path:
            exit_reference = path[-1].close
            exit_at = path[-1].close_time
        else:
            exit_reference = reference
            exit_at = entry_at

    exit_fill = exit_reference * (ONE - friction.slippage)
    entry_cash = entry_fill * (ONE + friction.fee)
    exit_cash = exit_fill * (ONE - friction.fee)
    market_return = (exit_reference / reference - ONE) * HUNDRED
    fill_return = (exit_fill / entry_fill - ONE) * HUNDRED
    net_return = (exit_cash / entry_cash - ONE) * HUNDRED
    return {
        "policy": policy,
        "exit_reason": reason,
        "complete": complete,
        "intrabar_ambiguous": ambiguous,
        "entry_at": entry_at.isoformat(),
        "exit_at": exit_at.isoformat() if exit_at else None,
        "holding_minutes": (
            (exit_at - entry_at).total_seconds() / 60 if exit_at else None
        ),
        "entry_reference_price": float(reference),
        "entry_fill_price": float(entry_fill),
        "exit_reference_price": float(exit_reference),
        "exit_fill_price": float(exit_fill),
        "gross_market_return_pct": float(market_return),
        "return_after_slippage_pct": float(fill_return),
        "net_return_pct": float(net_return),
        "slippage_drag_pct": float(market_return - fill_return),
        "fee_drag_pct": float(fill_return - net_return),
        # Same sign convention as trade_learning_outcomes: both >= 0.
        "mfe_pct": float(max(ZERO, (max_high / entry_fill - ONE) * HUNDRED)),
        "mae_pct": float(max(ZERO, (ONE - min_low / entry_fill) * HUNDRED)),
    }


def trade_metrics(trades: list[dict[str, Any]]) -> dict[str, Any]:
    complete = [trade for trade in trades if trade.get("complete", True)]
    n = len(complete)
    if not n:
        return {
            "sample_size": 0,
            "incomplete_excluded": len(trades),
            "evidence_strength": evidence_strength(0),
        }
    net = [float(trade["net_return_pct"]) for trade in complete]
    gross = [float(trade["gross_market_return_pct"]) for trade in complete]
    wins = [value for value in net if value > 0]
    losses = [value for value in net if value <= 0]
    equity = 0.0
    peak = 0.0
    drawdown = 0.0
    for trade in sorted(complete, key=lambda item: item["entry_at"]):
        equity += float(trade["net_return_pct"])
        peak = max(peak, equity)
        drawdown = min(drawdown, equity - peak)
    by_regime: dict[str, list[float]] = {}
    by_exit: dict[str, list[float]] = {}
    for trade in complete:
        by_regime.setdefault(
            str(trade.get("regime") or "unknown"), []
        ).append(float(trade["net_return_pct"]))
        by_exit.setdefault(str(trade["exit_reason"]), []).append(
            float(trade["net_return_pct"])
        )
    return {
        "sample_size": n,
        "incomplete_excluded": len(trades) - n,
        "evidence_strength": evidence_strength(n),
        "win_rate": len(wins) / n,
        "gross_expectancy_pct": sum(gross) / n,
        "net_expectancy_pct": sum(net) / n,
        "median_net_return_pct": median(net),
        "mean_mfe_pct": sum(float(t["mfe_pct"]) for t in complete) / n,
        "mean_mae_pct": sum(float(t["mae_pct"]) for t in complete) / n,
        "max_drawdown_sum_of_net_returns_pct": drawdown,
        "mean_fee_drag_pct": sum(
            float(t["fee_drag_pct"]) for t in complete
        ) / n,
        "mean_slippage_drag_pct": sum(
            float(t["slippage_drag_pct"]) for t in complete
        ) / n,
        "profit_factor": (
            sum(wins) / abs(sum(losses))
            if losses and sum(losses) != 0
            else None
        ),
        "mean_holding_minutes": sum(
            float(t.get("holding_minutes") or 0) for t in complete
        ) / n,
        "intrabar_ambiguous": sum(
            1 for t in complete if t.get("intrabar_ambiguous")
        ),
        "by_regime": {
            key: {
                "n": len(values),
                "net_expectancy_pct": sum(values) / len(values),
                "win_rate": sum(1 for v in values if v > 0) / len(values),
            }
            for key, values in sorted(by_regime.items())
        },
        "by_exit_reason": {
            key: {
                "n": len(values),
                "net_expectancy_pct": sum(values) / len(values),
            }
            for key, values in sorted(by_exit.items())
        },
    }


# ---------------------------------------------------------------------------
# Signal replay (timeframe ablation) over persisted decision inputs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DecisionInput:
    at: datetime
    symbol: str
    price: Decimal
    timeframe_scores: dict[str, float]
    components: dict[str, float]
    order_book_imbalance_by_timeframe: dict[str, float] | None = None
    higher_timeframe_passed: bool | None = None
    critic_block_entry: bool = False
    regime: str | None = None
    quant_symbol_context: dict[str, Any] | None = None


def quant_score_for_variant(
    *,
    timeframe_scores: dict[str, float],
    timeframe_weights: dict[str, Any],
    order_book_imbalance_by_timeframe: dict[str, float] | None = None,
    exclude_order_book: bool = False,
) -> Decimal | None:
    """Recompute the weighted Quant score from persisted timeframe scores.

    The persisted per-timeframe score is the mean of five components, one of
    which is the same live order-book imbalance on every timeframe. With
    ``exclude_order_book`` the component is removed exactly:
    ``(5*score - imbalance) / 4``.
    """
    weighted = ZERO
    total = ZERO
    for interval, raw_weight in (timeframe_weights or {}).items():
        weight = _d(raw_weight, ZERO)
        if weight is None or weight <= ZERO:
            continue
        if str(interval) not in timeframe_scores:
            continue
        score = _d(timeframe_scores[str(interval)], ZERO)
        if exclude_order_book:
            imbalance = (order_book_imbalance_by_timeframe or {}).get(
                str(interval)
            )
            if imbalance is None:
                return None
            score = (
                score * Decimal(5) - Decimal(str(imbalance))
            ) / Decimal(4)
        score = max(-ONE, min(ONE, score))
        weighted += score * weight
        total += weight
    if total <= ZERO:
        return None
    return max(-ONE, min(ONE, weighted / total))


def replay_weighted_genome(
    *,
    decisions: list[DecisionInput],
    genome: dict[str, Any],
    timeframe_weights: dict[str, Any],
    candles_by_symbol: dict[str, list[Candle]],
    friction: Friction,
    max_hold_minutes: int,
    exclude_order_book: bool = False,
    exit_policy: str = EXIT_POLICY_RUNTIME,
    entry_gate: Callable[[DecisionInput], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Replay a weighted genome over persisted decision inputs.

    Score = legacy normalization over persisted News/Macro components with a
    recomputed Quant component, matching current seed runtime. Entry when
    score >= entry_threshold and >= min_confidence, entry filters pass,
    cooldown elapsed and no open position on the symbol (no scale-ins; PAPER
    runtime can scale in, which is reported separately from actual trades).
    """
    weights = genome.get("weights") or {}
    entry_threshold = _d(genome.get("entry_threshold"), Decimal("0.35"))
    min_confidence = _d(genome.get("min_confidence"), entry_threshold)
    exit_threshold = _d(genome.get("exit_threshold"), Decimal("0.30"))
    cooldown = timedelta(minutes=int(genome.get("cooldown_minutes") or 0))
    stop_loss_pct = _d(genome.get("stop_loss_pct"), Decimal("0.02"))
    take_profit_rr = _d(genome.get("take_profit_rr"), Decimal("2"))

    ordered = sorted(decisions, key=lambda item: (item.at, item.symbol))
    scored: list[tuple[DecisionInput, Decimal]] = []
    skipped = 0
    for item in ordered:
        quant = quant_score_for_variant(
            timeframe_scores=item.timeframe_scores,
            timeframe_weights=timeframe_weights,
            order_book_imbalance_by_timeframe=(
                item.order_book_imbalance_by_timeframe
            ),
            exclude_order_book=exclude_order_book,
        )
        if quant is None:
            skipped += 1
            continue
        score, _ = score_under_policy(
            components={**item.components, "quant": quant},
            weights=weights,
            contribution_available={role: True for role in _COMPONENTS},
            policy=SCORE_NORMALIZATION_LEGACY_V1,
            # The ablation replays the current seed runtime formula.
            score_formula_version=SCORE_FORMULA_VERSION,
        )
        scored.append((item, score))

    paths: dict[str, list[ScorePoint]] = {}
    for item, score in scored:
        paths.setdefault(item.symbol, []).append(
            ScorePoint(at=item.at, price=item.price, score=score)
        )

    trades: list[dict[str, Any]] = []
    crossings = 0
    gate_blocked = 0
    open_until: dict[str, datetime] = {}
    last_entry: datetime | None = None
    for item, score in scored:
        if score < entry_threshold or score < min_confidence:
            continue
        crossings += 1
        if item.higher_timeframe_passed is False or item.critic_block_entry:
            continue
        if item.symbol in open_until and item.at < open_until[item.symbol]:
            continue
        if last_entry is not None and item.at - last_entry < cooldown:
            continue
        gate_result = None
        if entry_gate is not None:
            gate_result = entry_gate(item)
            if not gate_result.get("passed"):
                gate_blocked += 1
                continue
        trade = simulate_long_exit(
            policy=exit_policy,
            entry_at=item.at,
            entry_reference_price=item.price,
            candles=candles_by_symbol.get(item.symbol) or [],
            score_path=paths.get(item.symbol) or [],
            stop_loss_pct=stop_loss_pct,
            take_profit_rr=take_profit_rr,
            max_hold_minutes=max_hold_minutes,
            exit_threshold=exit_threshold,
            friction=friction,
        )
        trade.update(
            {
                "symbol": item.symbol,
                "entry_score": float(score),
                "regime": item.regime,
                "economic_gate": gate_result,
            }
        )
        trades.append(trade)
        last_entry = item.at
        exit_at = trade.get("exit_at")
        open_until[item.symbol] = (
            datetime.fromisoformat(exit_at) if exit_at else item.at
        )

    return {
        "decision_inputs": len(ordered),
        "decision_inputs_skipped_missing_timeframes": skipped,
        "buy_signal_count": crossings,
        "economic_gate_blocked": gate_blocked,
        "metrics": trade_metrics(trades),
        "trades": trades,
    }


def timeframe_information_coefficients(
    *,
    decisions: list[DecisionInput],
    candles_by_symbol: dict[str, list[Candle]],
    horizon_minutes: int = 60,
) -> dict[str, Any]:
    """Spearman rank IC of each timeframe score vs forward market return.

    In-sample and descriptive; used only to motivate an ablation variant,
    never as standalone evidence.
    """
    closes: dict[str, dict[datetime, Decimal]] = {
        symbol: {candle.open_time: candle.close for candle in candles}
        for symbol, candles in candles_by_symbol.items()
    }

    def forward_return(item: DecisionInput) -> float | None:
        target = item.at + timedelta(minutes=horizon_minutes)
        target = target.replace(second=0, microsecond=0)
        close = closes.get(item.symbol, {}).get(target)
        if close is None or item.price <= ZERO:
            return None
        return float(close / item.price - ONE)

    pairs: dict[str, list[tuple[float, float]]] = {}
    for item in decisions:
        fwd = forward_return(item)
        if fwd is None:
            continue
        for interval, value in item.timeframe_scores.items():
            pairs.setdefault(str(interval), []).append((float(value), fwd))

    def ranks(values: list[float]) -> list[float]:
        order = sorted(range(len(values)), key=lambda index: values[index])
        result = [0.0] * len(values)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
                j += 1
            average = (i + j) / 2
            for k in range(i, j + 1):
                result[order[k]] = average
            i = j + 1
        return result

    report: dict[str, Any] = {}
    for interval, items in sorted(pairs.items(), key=lambda kv: int(kv[0])):
        if len(items) < 3:
            report[interval] = {"n": len(items), "rank_ic": None}
            continue
        xs = ranks([x for x, _ in items])
        ys = ranks([y for _, y in items])
        mean_x = sum(xs) / len(xs)
        mean_y = sum(ys) / len(ys)
        cov = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
        var_x = sum((x - mean_x) ** 2 for x in xs)
        var_y = sum((y - mean_y) ** 2 for y in ys)
        ic = cov / (var_x * var_y) ** 0.5 if var_x and var_y else None
        report[interval] = {"n": len(items), "rank_ic": ic}
    return {
        "horizon_minutes": horizon_minutes,
        "in_sample": True,
        "timeframes": report,
    }


def ic_weighted_timeframe_weights(
    ic_report: dict[str, Any],
) -> dict[str, float] | None:
    positive = {
        interval: float(item["rank_ic"])
        for interval, item in (ic_report.get("timeframes") or {}).items()
        if item.get("rank_ic") is not None and item["rank_ic"] > 0
    }
    total = sum(positive.values())
    if total <= 0:
        return None
    return {key: value / total for key, value in positive.items()}


# ---------------------------------------------------------------------------
# Closed PAPER episode attribution
# ---------------------------------------------------------------------------


def _late_entry_flags(raw_quant: dict[str, Any]) -> list[str]:
    flags: list[str] = []
    for interval in ("1", "5"):
        snapshot = raw_quant.get(interval) or raw_quant.get(int(interval)) or {}
        if not isinstance(snapshot, dict):
            continue
        rsi = _d(snapshot.get("rsi_14"))
        close = _d(snapshot.get("close_price"))
        vwap = _d(snapshot.get("vwap_20"))
        atr = _d(snapshot.get("atr_14"))
        if rsi is not None and rsi >= Decimal("70"):
            flags.append(f"rsi_{interval}m_ge_70")
        if (
            close is not None
            and vwap is not None
            and atr is not None
            and atr > ZERO
            and (close - vwap) / atr >= Decimal("1.5")
        ):
            flags.append(f"price_{interval}m_ge_1_5_atr_above_vwap")
    return flags


def attribute_paper_episode(
    episode: dict[str, Any],
    *,
    friction: Friction,
) -> dict[str, Any]:
    """Flatten one closed PAPER episode into an attribution row."""
    snapshot = episode.get("entry_strategy_snapshot") or {}
    genome = episode.get("entry_genome") or snapshot.get("agent_genome") or {}
    regime = snapshot.get("deterministic_market_regime") or {}
    htf = snapshot.get("higher_timeframe_entry_filter") or {}
    news = episode.get("entry_news_output") or {}
    macro = episode.get("entry_macro_output") or {}
    entry_price = _d(episode.get("average_entry_price_usd"))
    exit_price = _d(episode.get("average_exit_price_usd"))
    entry_cash = _d(episode.get("entry_cash_out_usd"))
    fees = _d(episode.get("exchange_fee_usd"), ZERO)
    slippage = _d(episode.get("slippage_cost_usd"), ZERO)
    net_pnl = _d(episode.get("net_trade_pnl_usd"), ZERO)
    net_return = _d(episode.get("net_return_pct"))
    mfe = _d(episode.get("mfe_pct"))
    break_even = estimate_break_even_mfe_pct(
        fee_bps=friction.fee_bps,
        slippage_bps=friction.slippage_bps,
    )

    gross_fill_return = (
        (exit_price / entry_price - ONE) * HUNDRED
        if entry_price and exit_price
        else None
    )
    gross_market_return = (
        (
            (exit_price / (ONE - friction.slippage))
            / (entry_price / (ONE + friction.slippage))
            - ONE
        )
        * HUNDRED
        if entry_price and exit_price
        else None
    )
    fee_drag = fees / entry_cash * HUNDRED if entry_cash else None
    slippage_drag = slippage / entry_cash * HUNDRED if entry_cash else None

    exit_reason = str(episode.get("exit_reason") or "unknown")
    modes: list[str] = []
    is_loss = net_pnl < ZERO
    if is_loss:
        if mfe is not None and mfe < break_even:
            modes.append("no_opportunity_mfe_below_break_even")
        elif mfe is not None:
            modes.append("whipsaw_giveback_after_break_even_mfe")
        if gross_market_return is not None and gross_market_return > ZERO:
            modes.append("friction_turned_market_winner_into_loss")
        if exit_reason == "approved_exit":
            modes.append("score_reversal_exit_loss")
    late = _late_entry_flags(episode.get("entry_raw_quant") or {})
    if late:
        modes.append("late_entry_extended_price")
    local = str(regime.get("local_consensus") or "")
    macro_consensus = str(regime.get("macro_consensus") or "")
    if (
        str(regime.get("directional_state") or regime.get("regime") or "")
        == "bearish"
        or (local == "bullish" and macro_consensus == "bearish")
    ):
        modes.append("regime_mismatch_long_in_bearish_context")
    requested = _d(episode.get("requested_notional_usd"))
    approved = _d(episode.get("approved_notional_usd"))
    if (
        requested is not None
        and approved is not None
        and requested > ZERO
        and approved < requested * Decimal("0.999")
    ):
        modes.append("risk_sizing_capped")
    if episode.get("scale_in_entries", 0) and int(
        episode.get("scale_in_entries") or 0
    ) > 1:
        modes.append("scale_in_pyramiding")

    components = snapshot.get("components") or {}
    return {
        "position_episode_id": episode.get("position_episode_id"),
        "lineage": episode.get("lineage"),
        "agent_id": episode.get("agent_id"),
        "generation": episode.get("generation"),
        "symbol": episode.get("symbol"),
        "entry_at": episode.get("opened_at"),
        "entry_price": _f(entry_price),
        "strategy_score": _f(_d(episode.get("entry_strategy_score"))),
        "entry_threshold": snapshot.get("entry_threshold")
        or genome.get("entry_threshold"),
        "confidence": _f(_d(episode.get("entry_confidence"))),
        "quant_total_score": components.get("quant"),
        "quant_score_by_timeframe": snapshot.get("timeframe_scores"),
        "news_score": components.get("news"),
        "news_event_risk": news.get("event_risk")
        if isinstance(news, dict)
        else None,
        "news_events": len(news.get("events") or [])
        if isinstance(news, dict)
        else None,
        "macro_score": components.get("macro"),
        "macro_regime": macro.get("macro_regime")
        if isinstance(macro, dict)
        else None,
        "macro_agent_disabled": bool(
            isinstance(macro, dict) and macro.get("agent_disabled")
        ),
        "score_normalization_policy": snapshot.get(
            "score_normalization_policy"
        ),
        "score_contribution_available": snapshot.get(
            "score_contribution_available"
        ),
        "deterministic_market_regime": regime.get("primary_regime")
        or regime.get("regime"),
        "higher_timeframe_context": htf.get("context"),
        "higher_timeframe_passed": htf.get("passed"),
        "critic_risk_level": snapshot.get("critic_risk_level"),
        "critic_block_entry": snapshot.get("critic_block_entry"),
        "risk_approved": episode.get("risk_approved"),
        "risk_reason": episode.get("risk_reason"),
        "requested_notional_usd": _f(requested),
        "approved_notional_usd": _f(approved),
        "execution_price": _f(entry_price),
        "fee_usd": _f(fees),
        "slippage_usd": _f(slippage),
        "mfe_pct": _f(mfe),
        "mae_pct": _f(_d(episode.get("mae_pct"))),
        "exit_at": episode.get("closed_at"),
        "exit_price": _f(exit_price),
        "exit_reason": exit_reason,
        "gross_market_return_pct": _f(gross_market_return),
        "gross_fill_return_pct": _f(gross_fill_return),
        "net_return_pct": _f(net_return),
        "net_pnl_usd": _f(net_pnl),
        "fee_drag_pct": _f(fee_drag),
        "slippage_drag_pct": _f(slippage_drag),
        "break_even_mfe_pct": _f(break_even),
        "holding_minutes": _f(_d(episode.get("holding_minutes"))),
        "late_entry_flags": late,
        "scale_in_entries": episode.get("scale_in_entries"),
        "failure_modes": modes,
    }


def aggregate_attributions(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def summarize(items: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(items)
        net = [float(item.get("net_return_pct") or 0) for item in items]
        pnl = sum(float(item.get("net_pnl_usd") or 0) for item in items)
        friction_usd = sum(
            float(item.get("fee_usd") or 0) + float(item.get("slippage_usd") or 0)
            for item in items
        )
        modes: dict[str, int] = {}
        for item in items:
            for mode in item.get("failure_modes") or []:
                modes[mode] = modes.get(mode, 0) + 1
        gross = [
            float(item["gross_market_return_pct"])
            for item in items
            if item.get("gross_market_return_pct") is not None
        ]
        return {
            "episodes": n,
            "evidence_strength": evidence_strength(n),
            "wins": sum(1 for value in net if value > 0),
            "win_rate": (sum(1 for value in net if value > 0) / n) if n else None,
            "net_expectancy_pct": sum(net) / n if n else None,
            "gross_market_expectancy_pct": (
                sum(gross) / len(gross) if gross else None
            ),
            "net_pnl_usd": pnl,
            "fees_plus_slippage_usd": friction_usd,
            "net_pnl_ex_friction_usd": pnl + friction_usd,
            "friction_share_of_net_loss": (
                friction_usd / abs(pnl) if pnl < 0 else None
            ),
            "mean_mfe_pct": (
                sum(float(item.get("mfe_pct") or 0) for item in items) / n
                if n
                else None
            ),
            "mean_mae_pct": (
                sum(float(item.get("mae_pct") or 0) for item in items) / n
                if n
                else None
            ),
            "mean_holding_minutes": (
                sum(float(item.get("holding_minutes") or 0) for item in items)
                / n
                if n
                else None
            ),
            "failure_modes": dict(sorted(modes.items())),
        }

    by_lineage: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_lineage.setdefault(str(row.get("lineage") or "unknown"), []).append(row)
    lineages: dict[str, Any] = {}
    for lineage, items in sorted(by_lineage.items()):
        by_exit: dict[str, list[dict[str, Any]]] = {}
        for item in items:
            by_exit.setdefault(str(item.get("exit_reason")), []).append(item)
        lineages[lineage] = {
            "overall": summarize(items),
            "by_exit_reason": {
                reason: summarize(group)
                for reason, group in sorted(by_exit.items())
            },
        }
    return {
        "version": DIAGNOSTICS_VERSION,
        "overall": summarize(rows),
        "lineages": lineages,
    }
