"""Step 5b run configuration: breakout_trend as four research candidates.

The momentum-day research profile (strategy family ``breakout_trend``) has an
entry gate with two either/or choices (5m or 15m, Bollinger breakout or
breakout retest) that ``research_rule_spec_v1`` cannot express
(RESEARCH_RULE_LANGUAGE_CANNOT_EXPRESS_OR). This script therefore freezes one
all-rules candidate per gate branch and drives each through the existing
validation chain. It only orchestrates existing primitives:

- ``create``: idempotent draft candidates (origin_type=manual, because the
  ``strategy_candidates`` check constraint has no ``system_hypothesis`` value;
  the system-hypothesis origin and profile provenance live in ``evidence``).
- ``validate``: ``validate_strategy_candidate`` with PostgreSQL checkpoints
  (historical preflight, purged walk-forward per symbol, regime labels,
  challenger eligibility). A rerun resumes from completed checkpoints.
- ``persist``: one research experiment per candidate and symbol, built from
  the checkpointed window results (no recomputation), then the existing
  historical-validation Knowledge Bank projection.
- ``baseline``: momentum-day FAITHFUL walk-forward per symbol over the same
  range, persisted as research experiments with the same projection.
- ``diagnose``: per-rule pass rates for one window, to explain zero trades.
- ``report``: per-symbol comparison against the baseline.

Zero PAPER/LIVE authority: nothing here promotes, activates or mutates
Risk Guard, seed genomes or Champion state.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from app.config import get_settings
from app.domain.models import BacktestMode, TradeAction
from app.services.agent_strategy import SEED_AGENT_GENOMES
from app.services.agent_strategy_research import (
    get_agent_strategy_research_profile,
)
from app.services.backtest import prepare_multitimeframe_backtest
from app.services.knowledge_bank import canonical_fingerprint
from app.services.strategy_registry import (
    evaluate_registered_strategy,
    research_evaluation_interval_for_genome,
)
from app.services.walk_forward import summarize_walk_forward

# Risk overrides on top of the momentum-day seed per frozen spec version.
# v2 keeps the seed risk; v3 tests a wider stop and lower reward multiple
# (target = stop_loss_pct * take_profit_rr = +3.75%).
SPEC_VERSIONS: dict[str, dict[str, Any]] = {
    "breakout-trend-candidates-v2": {},
    "breakout-trend-candidates-v3": {
        "stop_loss_pct": 0.025,
        "take_profit_rr": 1.5,
    },
}
SPEC_VERSION = "breakout-trend-candidates-v3"
EVIDENCE_LABEL_VERSION = "breakout-trend-evidence-label-v1"
PROFILE_LINEAGE = "momentum-day"
PROFILE_FAMILY = "breakout_trend"
RESEARCH_HISTORY_CANDLES = 240
OR_GAP = "RESEARCH_RULE_LANGUAGE_CANNOT_EXPRESS_OR"
RUN_SUMMARY_KEY = "breakout_trend_run_v1"
# Set by the Research Test-Robot for one queue entry (a Research Hub step or
# validation block): the run's status and summary go to this file in the
# entry's run directory and the later steps read them from there. The
# candidate row keeps the full candidate validation; a block, a holdout or a
# short step never becomes the candidate's status (Research Validation v2:
# a block's own gate is never the verdict).
RUN_SUMMARY_ENV = "RESEARCH_RUN_SUMMARY_FILE"
# Set by the Test-Robot for a full candidate validation
# (app.services.full_candidate_validation): stored in the candidate's
# validation_summary, e.g. that the holdout years were already seen.
VALIDATION_CONTEXT_ENV = "RESEARCH_VALIDATION_CONTEXT"

# (label, timeframe, entry feature, entry type): one per _momentum_gate
# branch.
VARIANTS = (
    ("A", 5, "bollinger_breakout_up", "bollinger"),
    ("B", 5, "breakout_retest_confirmation", "retest"),
    ("C", 15, "bollinger_breakout_up", "bollinger"),
    ("D", 15, "breakout_retest_confirmation", "retest"),
)

# Risk settings copied from the momentum-day seed so the comparison isolates
# the entry hypothesis (stop is stop_loss_pct: MISSING_ATR_STOP_IN_GENOME).
SEED_RISK_KEYS = (
    "risk_per_trade_pct",
    "entry_cash_pct",
    "max_position_pct",
    "stop_loss_pct",
    "take_profit_rr",
    "max_drawdown_pct",
    "cooldown_minutes",
)

ZERO = Decimal("0")


def _seed_genome(lineage: str) -> dict[str, Any]:
    return deepcopy(
        next(
            item
            for item in SEED_AGENT_GENOMES
            if item["lineage"] == lineage
        )
    )


def momentum_gate_rules(
    interval: int,
    breakout_feature: str,
) -> list[dict[str, Any]]:
    """One all-rules branch of agent_strategy_research_gates._momentum_gate."""

    def rule(feature: str, operator: str, value: Any) -> dict[str, Any]:
        return {
            "timeframe_minutes": interval,
            "feature": feature,
            "operator": operator,
            "value": value,
        }

    return [
        rule(breakout_feature, "eq", True),
        rule("volume_ratio_20", "gte", 1),
        rule("macd_histogram", "gt", 0),
        rule("ema_200_distance_pct", "gt", 0),
        rule("momentum_10_pct", "gt", 0),
        rule("rsi_14", "gte", 50),
        rule("ema_200_warmup_complete", "eq", True),
    ]


def build_candidates(
    spec_version: str | None = None,
) -> list[dict[str, Any]]:
    spec_version = spec_version or SPEC_VERSION
    risk_overrides = SPEC_VERSIONS[spec_version]
    profile = get_agent_strategy_research_profile(PROFILE_LINEAGE)
    if profile.get("strategy_family") != PROFILE_FAMILY:
        raise SystemExit("momentum-day profile is not breakout_trend")
    if profile.get("entry_runtime_status") != "research_testable":
        raise SystemExit("breakout_trend entry is not research_testable")
    if profile.get("required_new_features"):
        raise SystemExit("breakout_trend still declares new features")

    seed = _seed_genome(PROFILE_LINEAGE)
    risk = {key: seed[key] for key in SEED_RISK_KEYS if key in seed}
    risk.update(risk_overrides)
    profile_fingerprint = canonical_fingerprint(profile)

    candidates = []
    for label, interval, feature, entry_type in VARIANTS:
        lineage = f"breakout-trend-{interval}m-{entry_type}"
        entry_rules = momentum_gate_rules(interval, feature)
        genome = {
            "lineage": lineage,
            "strategy_type": "research_rule_spec_v1",
            "research_only": True,
            # swing gives the replay a 4320-minute maximum holding time
            # instead of day's 1080 (backtest.py); the profile has none.
            "trading_style": "swing",
            "research_history_candles": RESEARCH_HISTORY_CANDLES,
            # Decide on every closed candle of the rule timeframe instead of
            # the runtime 15-minute poll.
            "research_evaluation_interval_minutes": interval,
            **risk,
            "rule_spec": {
                "version": "research_rule_spec_v1",
                "direction": "long",
                "trading_style": "swing",
                "entry_logic": "all",
                "exit_logic": "any",
                "entry_rules": entry_rules,
                "exit_rules": [],
                "risk_rules": {},
                # In this chain required_features means "features the
                # Feature Builder must still build"; every gate feature is
                # already supported (profile required_new_features=[]).
                "required_features": [],
                "unresolved_rules": {
                    "entry_rules": [],
                    "exit_rules": [],
                },
                "feature_specs": [],
                "feature_adapters": {},
            },
        }
        provenance = {
            "origin": "system_hypothesis",
            "spec_version": spec_version,
            "profile_module": "app.services.agent_strategy_research",
            "profile_lineage": PROFILE_LINEAGE,
            "strategy_family": PROFILE_FAMILY,
            "profile_fingerprint": profile_fingerprint,
            "gate": (
                "app.services.agent_strategy_research_gates"
                "._momentum_gate"
            ),
            "gate_branch": {
                "label": label,
                "timeframe_minutes": interval,
                "entry_type": entry_type,
                "entry_feature": feature,
            },
            "workaround_for_gap": OR_GAP,
            "known_simplifications": {
                "stop_model": "stop_loss_pct (MISSING_ATR_STOP_IN_GENOME)",
                "order_book_imbalance": "0 in replay (no history)",
                "direction": "long only (research_rule_spec_v1)",
                "exit": "stop_loss_pct/take_profit_rr only; no exit rules",
                "max_hold": "4320 minutes (trading_style=swing)",
            },
            "risk_source": f"seed genome {PROFILE_LINEAGE}",
        }
        if risk_overrides:
            provenance["risk_overrides"] = dict(risk_overrides)
        fingerprint = canonical_fingerprint(
            {
                "spec_version": spec_version,
                "genome": genome,
                "provenance": provenance,
            }
        )
        candidates.append(
            {
                "label": label,
                "id": uuid5(
                    NAMESPACE_URL,
                    "tradingcenter:breakout-trend-candidate:"
                    + fingerprint,
                ),
                "fingerprint": fingerprint,
                "title": (
                    f"breakout_trend {label}: {interval}m "
                    f"{entry_type} (momentum-day profile branch)"
                ),
                "strategy_type": "research_rule_spec_v1",
                "lineage": lineage,
                "hypothesis": {
                    "statement": profile["entry_hypothesis"],
                    "direction": "long",
                    "trading_style": "swing",
                    "gate_branch": provenance["gate_branch"],
                    "uncertainties": [
                        OR_GAP,
                        "MISSING_ATR_STOP_IN_GENOME",
                        "order book imbalance is 0 in replay",
                    ],
                },
                "evidence": {
                    "origin": "system_hypothesis",
                    "provenance": provenance,
                    "manual_design_fingerprint": fingerprint,
                    "design_version": spec_version,
                },
                "genome": genome,
            }
        )
    return candidates


def _selected(
    candidates: list[dict[str, Any]],
    only: str | None,
) -> list[dict[str, Any]]:
    """The labelled candidates; with RESEARCH_PARAMETER_OVERRIDES set (an
    approved Research Hub proposal, passed by the research orchestrator)
    each becomes a derived candidate with those allow-listed changes and
    its own id. Without the variable the frozen candidates are unchanged."""
    from app.services.research_parameter_overrides import (
        derive_candidate,
        overrides_from_env,
    )

    if only:
        labels = {item.strip().upper() for item in only.split(",")}
        candidates = [item for item in candidates if item["label"] in labels]
    overrides = overrides_from_env()
    if overrides:
        candidates = [derive_candidate(item, overrides) for item in candidates]
    return candidates


def _d(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


def window_metrics(
    results: list[dict[str, Any]],
    *,
    test_days: int,
) -> dict[str, Any]:
    """Per-symbol metrics from full walk-forward window results."""
    trades = wins = losses = 0
    r_values: list[Decimal] = []
    returns: list[Decimal] = []
    drawdowns: list[Decimal] = []
    exit_reasons: dict[str, int] = {}
    gross = net = costs = ZERO
    by_regime: dict[str, list[Decimal]] = {}
    buy_hold: list[Decimal] = []
    evaluated_steps = entry_signals = 0
    for result in results:
        strategy = result.get("strategy") or {}
        trades += int(strategy.get("trade_count") or 0)
        wins += int(strategy.get("wins") or 0)
        losses += int(strategy.get("losses") or 0)
        diagnostics = strategy.get("score_diagnostics") or {}
        evaluated_steps += int(strategy.get("evaluated_steps") or 0)
        entry_signals += int(diagnostics.get("entry_signal_count") or 0)
        window_return = _d(strategy.get("return_pct"))
        if window_return is not None:
            returns.append(window_return)
            regime = str(
                (result.get("regime") or {}).get("trend_regime")
                or "unclassified"
            )
            by_regime.setdefault(regime, []).append(window_return)
        drawdown = _d(strategy.get("max_drawdown_pct"))
        if drawdown is not None:
            drawdowns.append(drawdown)
        hold = _d(
            ((result.get("benchmarks") or {}).get("buy_and_hold") or {})
            .get("return_pct")
        )
        if hold is not None:
            buy_hold.append(hold)
        for trade in strategy.get("trade_audit") or []:
            reason = str(trade.get("exit_reason") or "unknown")
            exit_reasons[reason] = exit_reasons.get(reason, 0) + 1
            gross += _d(trade.get("gross_pnl_usd")) or ZERO
            net += _d(trade.get("net_pnl_usd")) or ZERO
            costs += (_d(trade.get("exchange_fee_usd")) or ZERO) + (
                _d(trade.get("slippage_cost_usd")) or ZERO
            )
            quantity = _d(trade.get("quantity"))
            entry = _d(trade.get("entry_fill_price_usd"))
            stop = _d(trade.get("stop_loss_price_usd"))
            pnl = _d(trade.get("net_pnl_usd"))
            if None in (quantity, entry, stop, pnl):
                continue
            risk = quantity * (entry - stop)
            if risk > ZERO:
                r_values.append(pnl / risk)

    compound = Decimal("1")
    for value in returns:
        compound *= Decimal("1") + value / Decimal("100")
    sharpe = None
    if len(returns) >= 2:
        mean = sum(returns) / len(returns)
        variance = sum((value - mean) ** 2 for value in returns) / (
            len(returns) - 1
        )
        if variance > ZERO:
            sharpe = float(mean) / math.sqrt(float(variance)) * math.sqrt(
                365 / test_days
            )
    return {
        "window_count": len(results),
        "trade_count": trades,
        "wins": wins,
        "losses": losses,
        "win_rate_pct": (
            float(Decimal(wins * 100) / (wins + losses))
            if wins + losses
            else None
        ),
        "average_r": (
            float(sum(r_values) / len(r_values)) if r_values else None
        ),
        "max_window_drawdown_pct": (
            float(max(drawdowns)) if drawdowns else None
        ),
        "window_sharpe_annualized": sharpe,
        "positive_windows": sum(1 for value in returns if value > ZERO),
        "compound_return_pct": float((compound - 1) * 100),
        "buy_hold_mean_return_pct": (
            float(sum(buy_hold) / len(buy_hold)) if buy_hold else None
        ),
        "mean_return_pct": (
            float(sum(returns) / len(returns)) if returns else None
        ),
        "regimes": {
            regime: {
                "windows": len(values),
                "mean_return_pct": float(sum(values) / len(values)),
                "positive_windows": sum(1 for v in values if v > ZERO),
            }
            for regime, values in sorted(by_regime.items())
        },
        "exit_reasons": exit_reasons,
        "gross_pnl_usd": float(gross),
        "net_pnl_usd": float(net),
        "fees_and_slippage_usd": float(costs),
        "evaluated_steps": evaluated_steps,
        "entry_signal_count": entry_signals,
    }


def evidence_label(per_symbol: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Descriptive label per breakout-trend-evidence-label-v1.

    The Knowledge Bank stores evidence_quality, not these labels, so the label
    is persisted in the experiment summary and candidate validation summary.
    Same-period cross-symbol agreement is not independent replication, so
    this run never assigns REPLICATED_SIGNAL or SUPPORTED (Evidence Policy v1
    requires non-overlapping same-symbol replication).
    """
    total_trades = sum(
        int(item.get("trade_count") or 0) for item in per_symbol.values()
    )
    if total_trades == 0:
        return {"evidence_level": "REJECTED", "reason": "no_trades"}

    def positive(metrics: dict[str, Any]) -> bool:
        return (
            metrics.get("trade_count", 0) > 0
            and metrics.get("compound_return_pct", 0) > 0
            and metrics.get("positive_windows", 0) * 2
            > metrics.get("window_count", 0)
        )

    positive_symbols = sorted(
        symbol for symbol, metrics in per_symbol.items() if positive(metrics)
    )
    if positive_symbols:
        return {
            "evidence_level": "EXPLORATORY_SIGNAL",
            "reason": "positive_without_independent_replication",
            "positive_symbols": positive_symbols,
        }

    regimes = None
    for metrics in per_symbol.values():
        good = {
            regime
            for regime, item in (metrics.get("regimes") or {}).items()
            if item["windows"] >= 3 and item["mean_return_pct"] > 0
        }
        regimes = good if regimes is None else regimes & good
    if regimes:
        return {
            "evidence_level": "REGIME_CONDITIONAL",
            "reason": "positive_only_in_regime_on_every_symbol",
            "regimes": sorted(regimes),
        }
    return {"evidence_level": "REJECTED", "reason": "not_positive"}


async def _repositories(settings):
    from app.services.repository_factory import (
        create_backtest_repository,
        create_research_results_repository,
    )
    from app.services.research_repository import (
        PostgresResearchRepository,
    )

    return (
        PostgresResearchRepository(database_url=settings.database_url),
        create_backtest_repository(settings),
        create_research_results_repository(settings),
    )


def _run_summary_file() -> Path | None:
    value = os.environ.get(RUN_SUMMARY_ENV, "").strip()
    return Path(value) if value else None


def _read_run_summaries(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise SystemExit(f"{path} is not a run summary file")
    return data


async def _record_validation(
    research_repository,
    *,
    candidate_id: UUID,
    status: str,
    validation_summary: dict[str, Any],
) -> None:
    """Store a validation result: on the candidate row for a plain run,
    in the run summary file for a Test-Robot entry."""
    path = _run_summary_file()
    if path is None:
        context = os.environ.get(VALIDATION_CONTEXT_ENV, "").strip()
        if context:
            validation_summary = {
                **validation_summary,
                "validation_context": json.loads(context),
            }
        await research_repository.update_strategy_candidate_validation(
            candidate_id=candidate_id,
            status=status,
            validation_summary=validation_summary,
        )
        return
    data = _read_run_summaries(path)
    data[str(candidate_id)] = {
        "status": status,
        "validation_summary": validation_summary,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, default=str), encoding="utf-8")
    tmp.replace(path)


def _with_run_summary(candidate: dict[str, Any]) -> dict[str, Any]:
    """The candidate as this run left it: in a Test-Robot entry its status
    and summary come from the run summary file (fail closed when `validate`
    has not written one); otherwise the stored row."""
    path = _run_summary_file()
    if path is None:
        return candidate
    run = _read_run_summaries(path).get(str(candidate["id"]))
    if run is None:
        raise SystemExit(
            f"Candidate {candidate['id']} has no validation in this run "
            f"({path}); run `validate` first"
        )
    return {
        **candidate,
        "status": run["status"],
        "validation_summary": run["validation_summary"],
    }


async def _load_candidate(
    research_repository, spec, *, stored: bool = False
) -> dict[str, Any]:
    """The frozen candidate. ``stored`` returns the row itself (what
    `validate` builds on); otherwise the run's view (`_with_run_summary`)."""
    candidate = await research_repository.get_strategy_candidate(
        candidate_id=spec["id"]
    )
    if candidate is None:
        raise SystemExit(
            f"Candidate {spec['label']} ({spec['id']}) is missing; "
            "run `create --apply` first"
        )
    if canonical_fingerprint(candidate.get("genome")) != (
        canonical_fingerprint(spec["genome"])
    ):
        raise SystemExit(
            f"Candidate {spec['label']} genome differs from the frozen spec"
        )
    return dict(candidate) if stored else _with_run_summary(dict(candidate))


async def cmd_plan(args, candidates) -> dict[str, Any]:
    return {
        "spec_version": SPEC_VERSION,
        "candidates": [
            {
                "label": item["label"],
                "id": str(item["id"]),
                "fingerprint": item["fingerprint"],
                "lineage": item["lineage"],
                "title": item["title"],
                "entry_rules": item["genome"]["rule_spec"]["entry_rules"],
                "research_history_candles": item["genome"][
                    "research_history_candles"
                ],
            }
            for item in candidates
        ],
    }


async def cmd_create(args, candidates) -> dict[str, Any]:
    if not args.apply:
        raise SystemExit("create writes candidates; pass --apply")
    from app.services.strategy_candidate_repository import (
        PostgresStrategyCandidateRepository,
    )

    settings = get_settings()
    repository = PostgresStrategyCandidateRepository(
        database_url=settings.database_url
    )
    created = []
    for spec in candidates:
        row, new = await repository.create_manual_research_candidate(
            candidate_id=spec["id"],
            design_fingerprint=spec["fingerprint"],
            title=spec["title"],
            strategy_type=spec["strategy_type"],
            lineage=spec["lineage"],
            hypothesis=spec["hypothesis"],
            evidence=spec["evidence"],
            genome=spec["genome"],
        )
        created.append(
            {
                "label": spec["label"],
                "id": str(row["id"]),
                "created_now": new,
                "status": row["status"],
                "origin_type": row["origin_type"],
            }
        )
        print(
            f"candidate={spec['label']} id={row['id']} "
            f"created_now={new} status={row['status']}",
            flush=True,
        )
    return {"created": created}


async def cmd_validate(args, candidates) -> dict[str, Any]:
    from app.services.research_validation import (
        validate_strategy_candidate,
    )

    settings = get_settings()
    research_repository, backtest_repository, _ = await _repositories(
        settings
    )
    outcomes = []
    for spec in candidates:
        candidate = await _load_candidate(research_repository, spec, stored=True)
        label = spec["label"]

        async def progress(detail: dict, label: str = label) -> None:
            if (
                detail.get("phase") == "historical_preflight"
                and detail.get("engine_phase")
            ):
                # Emitted in 10% steps by _run_preflight_with_progress.
                print(
                    f"candidate={label} phase=historical_preflight "
                    f"symbol={detail.get('symbol')} "
                    f"step={detail.get('engine_phase')} "
                    f"{float(detail.get('engine_percent') or 0):.0f}%",
                    flush=True,
                )
                return
            if detail.get("window_status") == "completed" or detail.get(
                "phase"
            ) in {"symbol_complete", "challenger_eligibility"}:
                print(
                    f"candidate={label} phase={detail.get('phase')} "
                    f"symbol={detail.get('symbol')} "
                    f"window={detail.get('window_index')}/"
                    f"{detail.get('window_total')} "
                    f"fraction={float(detail.get('fraction') or 0):.3f} "
                    "resumed="
                    f"{bool(detail.get('resumed_from_checkpoint'))}",
                    flush=True,
                )

        if _run_summary_file() is None:
            # A plain run marks the candidate in progress; a Test-Robot
            # entry leaves the row alone.
            await research_repository.update_strategy_candidate_validation(
                candidate_id=spec["id"],
                status="backtesting",
                validation_summary={
                    "validation_version": "research-validation-v1",
                    "stage": "historical_preflight",
                    "provider_calls": 0,
                    "paper_promotion_allowed": False,
                    RUN_SUMMARY_KEY: {"spec_version": SPEC_VERSION},
                },
            )
        status, summary = await validate_strategy_candidate(
            candidate=candidate,
            settings=settings,
            backtest_repository=backtest_repository,
            progress_callback=progress,
            checkpoint_repository=research_repository,
        )
        summary[RUN_SUMMARY_KEY] = {
            "spec_version": SPEC_VERSION,
            "label": label,
            "origin": "system_hypothesis",
        }
        await _record_validation(
            research_repository,
            candidate_id=spec["id"],
            status=status,
            validation_summary=summary,
        )
        checkpointing = summary.get("checkpointing") or {}
        outcome = {
            "label": label,
            "id": str(spec["id"]),
            "status": status,
            "rejection_reason": summary.get("rejection_reason"),
            "reused_preflights": checkpointing.get("reused_preflights"),
            "reused_windows": checkpointing.get("reused_windows"),
            "saved_windows": checkpointing.get("saved_windows"),
            "checkpoint_fingerprint": checkpointing.get("fingerprint"),
            # Minimal per-window rows of this run's symbols (Research
            # Validation v2 groups windows of several block runs into one
            # challenger gate; carried-over symbols are left out).
            "windows": gate_windows(summary, settings.market_data_symbol_list),
        }
        outcomes.append(outcome)
        print(
            "candidate_validated "
            + " ".join(f"{key}={value}" for key, value in outcome.items()),
            flush=True,
        )
    return {"validated": outcomes}


def gate_windows(
    summary: dict[str, Any],
    symbols: list[str],
) -> dict[str, list[dict[str, Any]]]:
    """Per symbol: each walk-forward window as the challenger gate reads it
    (window bounds, strategy return/trades/drawdown, benchmark returns and
    regime), small enough to keep in the Test-Robot queue."""
    out: dict[str, list[dict[str, Any]]] = {}
    for symbol in symbols:
        value = (summary.get("per_symbol") or {}).get(symbol) or {}
        if value.get("carried_over"):
            continue
        rows = []
        for item in ((value.get("walk_forward") or {}).get("windows") or []):
            window = item.get("window") or {}
            strategy = item.get("strategy") or {}
            benchmarks = item.get("benchmarks") or {}
            regime = item.get("regime") or {}
            rows.append({
                "window": {
                    key: window.get(key)
                    for key in ("index", "test_start", "test_end")
                },
                "strategy": {
                    key: strategy.get(key)
                    for key in ("return_pct", "trade_count", "wins", "losses", "max_drawdown_pct")
                },
                "benchmarks": {
                    name: {"return_pct": (benchmarks.get(name) or {}).get("return_pct")}
                    for name in ("buy_and_hold", "sma_trend")
                },
                "regime": {
                    key: regime.get(key)
                    for key in ("trend_regime", "realized_bar_volatility_pct")
                },
            })
        out[symbol] = rows
    return out


async def _checkpoint_windows(
    research_repository,
    candidate: dict[str, Any],
) -> dict[str, list[dict[str, Any]]]:
    summary = candidate.get("validation_summary") or {}
    fingerprint = (summary.get("checkpointing") or {}).get("fingerprint")
    if not fingerprint:
        raise SystemExit(
            f"Candidate {candidate['id']} has no completed validation; "
            "run `validate` first"
        )
    # Each symbol's windows live under the fingerprint of the run that
    # validated it; symbols kept from an earlier run carry their own.
    symbol_fingerprints: dict[str, str] = {}
    for symbol, value in (summary.get("per_symbol") or {}).items():
        if isinstance(value, dict):
            symbol_fingerprints[symbol] = str(
                value.get("checkpoint_fingerprint") or fingerprint
            )
    windows: dict[str, list[dict[str, Any]]] = {}
    for symbol_fingerprint in sorted(
        set(symbol_fingerprints.values()) | {fingerprint}
    ):
        rows = await research_repository.get_validation_checkpoints(
            candidate_id=UUID(str(candidate["id"])),
            validation_fingerprint=symbol_fingerprint,
        )
        for row in rows:
            if row["checkpoint_kind"] != "walk_forward":
                continue
            symbol = row["symbol"]
            if symbol_fingerprints.get(symbol, fingerprint) != (
                symbol_fingerprint
            ):
                continue
            result = (row.get("payload") or {}).get("result")
            if isinstance(result, dict):
                windows.setdefault(symbol, []).append(result)
    for results in windows.values():
        results.sort(key=lambda item: int(item["window"]["index"]))
    return windows


async def _persist_experiment(
    *,
    results_repository,
    settings,
    candidate_id: UUID | None,
    name: str,
    lineage: str,
    strategy_type: str,
    mode: str,
    symbol: str,
    history: dict[str, Any],
    results: list[dict[str, Any]],
    config: dict[str, Any],
    extra_summary: dict[str, Any],
) -> dict[str, Any]:
    from app.services.knowledge_historical_validation_projection import (
        project_completed_historical_validation_knowledge,
    )
    from app.services.knowledge_repository import (
        PostgresKnowledgeRepository,
    )
    from app.services.walk_forward_runner import parse_utc_datetime

    fingerprint = canonical_fingerprint(
        {
            "spec_version": SPEC_VERSION,
            "candidate_id": str(candidate_id) if candidate_id else None,
            "lineage": lineage,
            "symbol": symbol,
            "config": config,
        }
    )
    create = results_repository.create_idempotent_experiment
    experiment, created = await create(
        plan={
            "candidate_id": candidate_id,
            "experiment_fingerprint": fingerprint,
            "name": name,
            "experiment_type": "walk_forward",
            "symbol": symbol,
            "lineage": lineage,
            "strategy_type": strategy_type,
            "mode": mode,
            "evaluation_start": parse_utc_datetime(
                history["history_start"]
            ),
            "evaluation_end": parse_utc_datetime(history["history_end"]),
            "train_days": settings.research_walk_forward_train_days,
            "test_days": settings.research_walk_forward_test_days,
            "purge_minutes": settings.research_walk_forward_purge_minutes,
            "embargo_days": settings.research_walk_forward_embargo_days,
            "benchmark_interval_minutes": 240,
            "benchmark_sma_lookback": 20,
            "structure_cache_mode": "off",
            "strategy_version": lineage,
            "config_snapshot": {
                **config,
                "experiment_fingerprint": fingerprint,
                "ai_provider_calls": 0,
            },
        }
    )
    experiment_id = UUID(str(experiment["id"]))
    summary = summarize_walk_forward(results)
    for stored in summary.get("windows") or []:
        await results_repository.upsert_window(
            experiment_id=experiment_id,
            result=stored,
        )
    await results_repository.mark_experiment_status(
        experiment_id=experiment_id,
        status="completed",
        summary={**summary, **extra_summary},
        error_metadata=None,
    )
    projected = await project_completed_historical_validation_knowledge(
        research_repository=results_repository,
        knowledge_repository=PostgresKnowledgeRepository(
            database_url=settings.database_url
        ),
        experiment_id=experiment_id,
    )
    return {
        "experiment_id": str(experiment_id),
        "experiment_created_now": created,
        "knowledge_item_count": projected.get("knowledge_item_count"),
        "projection_reused": bool(projected.get("reused")),
    }


DIAGNOSIS_SUMMARY_VERSION = "research-diagnosis-summary-v1"


def load_diagnosis(path: str | None) -> dict[str, Any] | None:
    """A ``diagnose --output`` file, or None when no file was given."""
    if not path:
        return None
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"Unreadable --diagnosis-file {path}: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(
        payload.get("trade_diagnosis"), list
    ):
        raise SystemExit(
            f"--diagnosis-file {path} is not a diagnose result"
        )
    return payload


def diagnosis_summary(
    diagnosis: dict[str, Any],
    *,
    label: str,
    symbol: str,
) -> dict[str, Any]:
    """The diagnose rows of one candidate and symbol for its experiment."""

    def rows(key: str) -> list[dict[str, Any]]:
        return [
            item
            for item in diagnosis.get(key) or []
            if isinstance(item, dict)
            and item.get("symbol") == symbol
            and item.get("label", label) == label
        ]

    return {
        "version": DIAGNOSIS_SUMMARY_VERSION,
        "trade_diagnosis": rows("trade_diagnosis"),
        "rule_pass_rates": rows("rule_pass_rates"),
        "no_history": rows("no_history"),
    }


async def cmd_persist(args, candidates) -> dict[str, Any]:
    diagnosis = load_diagnosis(getattr(args, "diagnosis_file", None))
    settings = get_settings()
    research_repository, _, results_repository = await _repositories(
        settings
    )
    persisted = []
    for spec in candidates:
        candidate = await _load_candidate(research_repository, spec)
        summary = candidate.get("validation_summary") or {}
        windows = await _checkpoint_windows(research_repository, candidate)
        per_symbol_metrics = {
            symbol: window_metrics(
                results,
                test_days=settings.research_walk_forward_test_days,
            )
            for symbol, results in windows.items()
        }
        label = evidence_label(per_symbol_metrics)
        quality = (
            "insufficient"
            if label["reason"] == "no_trades"
            else "weak"
        )
        for symbol, results in sorted(windows.items()):
            history = (summary.get("per_symbol") or {}).get(symbol) or {}
            outcome = await _persist_experiment(
                results_repository=results_repository,
                settings=settings,
                candidate_id=spec["id"],
                name=f"{spec['title']} {symbol} walk-forward",
                lineage=spec["lineage"],
                strategy_type=spec["strategy_type"],
                mode=BacktestMode.RESEARCH.value,
                symbol=symbol,
                history=history,
                results=results,
                config={
                    "genome": spec["genome"],
                    "provenance": spec["evidence"]["provenance"],
                    "validation_fingerprint": (
                        history.get("checkpoint_fingerprint")
                        or (summary.get("checkpointing") or {}).get(
                            "fingerprint"
                        )
                    ),
                    "source": "research_validation_checkpoints",
                },
                extra_summary={
                    "evidence_quality": quality,
                    "evidence_level": label["evidence_level"],
                    "evidence_level_detail": label,
                    "evidence_label_version": EVIDENCE_LABEL_VERSION,
                    "origin": "system_hypothesis",
                    "paper_promotion_allowed": False,
                    **(
                        {
                            "diagnosis": diagnosis_summary(
                                diagnosis, label=spec["label"], symbol=symbol
                            )
                        }
                        if diagnosis is not None
                        else {}
                    ),
                },
            )
            persisted.append(
                {"label": spec["label"], "symbol": symbol, **outcome}
            )
            print(
                f"candidate={spec['label']} symbol={symbol} "
                + " ".join(f"{k}={v}" for k, v in outcome.items()),
                flush=True,
            )
        summary[RUN_SUMMARY_KEY] = {
            **dict(summary.get(RUN_SUMMARY_KEY) or {}),
            "evidence_level": label,
            "evidence_label_version": EVIDENCE_LABEL_VERSION,
            "experiments": [
                item for item in persisted if item["label"] == spec["label"]
            ],
        }
        await _record_validation(
            research_repository,
            candidate_id=spec["id"],
            status=str(candidate["status"]),
            validation_summary=summary,
        )
    return {"persisted": persisted}


def _baseline_path(output_dir: str, symbol: str) -> Path:
    token = symbol.replace("/", "-").lower()
    return Path(output_dir) / f"baseline_momentum_day_faithful_{token}.json"


async def _candidate_history(research_repository, candidates):
    for spec in candidates:
        candidate = await research_repository.get_strategy_candidate(
            candidate_id=spec["id"]
        )
        if candidate is not None:
            candidate = _with_run_summary(dict(candidate))
        per_symbol = (
            (candidate or {}).get("validation_summary") or {}
        ).get("per_symbol") or {}
        if per_symbol:
            return per_symbol
    raise SystemExit("No validated candidate range; run `validate` first")


async def cmd_baseline(args, candidates) -> dict[str, Any]:
    from app.services.walk_forward_runner import (
        build_walk_forward_execution_protocol,
        execute_walk_forward,
    )

    settings = get_settings()
    research_repository, _, results_repository = await _repositories(
        settings
    )
    histories = await _candidate_history(research_repository, candidates)
    genome = _seed_genome(PROFILE_LINEAGE)
    protocol = build_walk_forward_execution_protocol(settings, genome=genome)
    outcomes = []
    for symbol, history in sorted(histories.items()):
        path = _baseline_path(args.output_dir, symbol)
        if path.exists() and not args.force:
            print(f"baseline symbol={symbol} reused={path}", flush=True)
            outcomes.append({"symbol": symbol, "path": str(path)})
            continue
        report = await execute_walk_forward(
            settings=settings,
            symbol=symbol,
            lineage=PROFILE_LINEAGE,
            genome=genome,
            evaluation_start=history["history_start"],
            evaluation_end=history["history_end"],
            train_days=settings.research_walk_forward_train_days,
            test_days=settings.research_walk_forward_test_days,
            purge_minutes=settings.research_walk_forward_purge_minutes,
            embargo_days=settings.research_walk_forward_embargo_days,
            benchmark_interval_minutes=240,
            benchmark_sma_lookback=20,
            structure_cache_mode="off",
            execution_protocol=dict(protocol),
            backtest_mode=BacktestMode.FAITHFUL,
            # RESEARCH_WALK_FORWARD_WORKERS is hard-capped at 3 by config.
            workers=max(1, int(settings.research_walk_forward_workers)),
            project_knowledge_on_completion=False,
        )
        results = list(report["summary"].get("windows") or [])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {"history": history, "results": results},
                default=str,
            ),
            encoding="utf-8",
        )
        metrics = window_metrics(
            results, test_days=settings.research_walk_forward_test_days
        )
        outcome = await _persist_experiment(
            results_repository=results_repository,
            settings=settings,
            candidate_id=None,
            name=f"momentum-day FAITHFUL baseline {symbol} (step 5b)",
            lineage=PROFILE_LINEAGE,
            strategy_type="weighted_signal_v1",
            mode=BacktestMode.FAITHFUL.value,
            symbol=symbol,
            history=history,
            results=results,
            config={
                "genome": genome,
                "execution_protocol": protocol,
                "role": "step-5b-baseline",
            },
            extra_summary={
                "evidence_quality": (
                    "insufficient" if metrics["trade_count"] == 0 else "weak"
                ),
                "role": "step-5b-baseline",
                "paper_promotion_allowed": False,
            },
        )
        outcomes.append({"symbol": symbol, "path": str(path), **outcome})
        print(
            f"baseline symbol={symbol} "
            + " ".join(f"{k}={v}" for k, v in outcome.items()),
            flush=True,
        )
    return {"baseline": outcomes}


def _parse_time(value: Any):
    from app.services.walk_forward_runner import parse_utc_datetime

    return parse_utc_datetime(str(value))


def trade_diagnostics(
    results: list[dict[str, Any]],
    *,
    candles: list[dict[str, Any]] | None = None,
    interval_minutes: int,
) -> dict[str, Any]:
    """Trade-level diagnosis from full walk-forward window results.

    With base candles, a losing trade "was in profit" when a candle high
    between entry and exit exceeded the entry fill (gross), or would have
    left a positive net PnL if sold at that high after the trade's own
    recorded fees and the exit slippage (net, approximate).
    """
    trades = []
    regime_windows: dict[str, dict[str, Any]] = {}
    for result in results:
        regime = str(
            (result.get("regime") or {}).get("trend_regime") or "unclassified"
        )
        strategy = result.get("strategy") or {}
        bucket = regime_windows.setdefault(
            regime, {"windows": 0, "trades": 0, "returns": []}
        )
        bucket["windows"] += 1
        bucket["trades"] += int(strategy.get("trade_count") or 0)
        window_return = _d(strategy.get("return_pct"))
        if window_return is not None:
            bucket["returns"].append(window_return)
        for trade in strategy.get("trade_audit") or []:
            trades.append({**trade, "_window_regime": regime})

    holds = sorted(
        int(trade.get("holding_minutes") or 0) for trade in trades
    )
    exit_reasons: dict[str, int] = {}
    entry_regimes: dict[str, int] = {}
    for trade in trades:
        reason = str(trade.get("exit_reason") or "unknown")
        exit_reasons[reason] = exit_reasons.get(reason, 0) + 1
        entry_regime = str(
            (trade.get("entry_market_regime") or {}).get("primary_regime")
            or "unknown"
        )
        entry_regimes[entry_regime] = entry_regimes.get(entry_regime, 0) + 1

    losers = [
        trade for trade in trades
        if (_d(trade.get("net_pnl_usd")) or ZERO) < ZERO
    ]
    profit_before_loss = None
    if candles is not None:
        ordered = sorted(candles, key=lambda row: _parse_time(row["open_time"]))
        opens = [_parse_time(row["open_time"]) for row in ordered]
        from bisect import bisect_left

        gross = net = 0
        step = timedelta(minutes=interval_minutes)
        for trade in losers:
            entry = _parse_time(trade["entry_time"])
            exit_time = _parse_time(trade["exit_time"])
            entry_fill = _d(trade.get("entry_fill_price_usd")) or ZERO
            quantity = _d(trade.get("quantity")) or ZERO
            fees = _d(trade.get("exchange_fee_usd")) or ZERO
            slip = _d(trade.get("slippage_cost_usd")) or ZERO
            high = None
            for index in range(bisect_left(opens, entry), len(ordered)):
                if opens[index] + step > exit_time:
                    break
                value = _d(ordered[index].get("high"))
                if value is not None and (high is None or value > high):
                    high = value
            if high is None or entry_fill <= ZERO:
                continue
            if high > entry_fill:
                gross += 1
            exit_slip_ratio = (
                slip / (2 * quantity * entry_fill)
                if quantity > ZERO
                else ZERO
            )
            if (
                (high * (1 - exit_slip_ratio) - entry_fill) * quantity - fees
                > ZERO
            ):
                net += 1
        profit_before_loss = {
            "losing_trades": len(losers),
            "gross_in_profit_before_loss": gross,
            "gross_share": gross / len(losers) if losers else None,
            "net_in_profit_before_loss": net,
            "net_share": net / len(losers) if losers else None,
        }

    def median(values: list[int]) -> float | None:
        if not values:
            return None
        middle = len(values) // 2
        if len(values) % 2:
            return float(values[middle])
        return (values[middle - 1] + values[middle]) / 2

    return {
        "trade_count": len(trades),
        "holding_minutes": {
            "mean": sum(holds) / len(holds) if holds else None,
            "median": median(holds),
            "min": holds[0] if holds else None,
            "max": holds[-1] if holds else None,
        },
        "exit_reasons": exit_reasons,
        "losing_trades": len(losers),
        "profit_before_loss": profit_before_loss,
        "window_regimes": {
            regime: {
                "windows": item["windows"],
                "trades": item["trades"],
                "mean_return_pct": (
                    float(sum(item["returns"]) / len(item["returns"]))
                    if item["returns"]
                    else None
                ),
            }
            for regime, item in sorted(regime_windows.items())
        },
        "entry_regimes": dict(sorted(entry_regimes.items())),
    }


async def _trade_diagnosis_for(
    *,
    research_repository,
    backtest_repository,
    settings,
    candidate: dict[str, Any],
    symbol: str,
    interval: int,
) -> dict[str, Any]:
    windows = await _checkpoint_windows(research_repository, candidate)
    results = windows.get(symbol) or []
    candles: list[dict[str, Any]] = []
    for result in results:
        window = result.get("window") or {}
        start = _parse_time(window["test_start"])
        end = _parse_time(window["test_end"]) + timedelta(days=4)
        candles.extend(
            await backtest_repository.get_historical_candles_between(
                exchange=settings.market_data_provider.lower(),
                symbol=symbol,
                interval_minutes=interval,
                start=start,
                end=end,
            )
        )
    unique = {str(row["open_time"]): row for row in candles}
    return {
        "candidate_id": str(candidate["id"]),
        "lineage": candidate.get("lineage"),
        "validation_fingerprint": (
            (candidate.get("validation_summary") or {}).get("checkpointing")
            or {}
        ).get("fingerprint"),
        "windows": len(results),
        **trade_diagnostics(
            results,
            candles=list(unique.values()),
            interval_minutes=interval,
        ),
        "research_analysis": await _research_analysis_for(
            backtest_repository=backtest_repository,
            settings=settings,
            candidate=candidate,
            symbol=symbol,
            results=results,
            candles=list(unique.values()),
            interval=interval,
        ),
    }


async def _research_analysis_for(
    *,
    backtest_repository,
    settings,
    candidate: dict[str, Any],
    symbol: str,
    results: list[dict[str, Any]],
    candles: list[dict[str, Any]],
    interval: int,
) -> dict[str, Any]:
    """CVaR, liquidity stress and decision-time regime performance of the
    checkpointed windows (app.services.research_risk_analysis). Reuses the
    stored results, never a new backtest; the candles are the backtest's
    base interval (its fills used that candle's volume). A failure is
    recorded, never raised: the test result stands without it."""
    from app.services.research_risk_analysis import (
        analyze_block,
        parse_stress_scenarios,
    )
    from app.services.research_timeframe_synthesis import (
        load_research_timeframe_candles,
    )

    try:
        scenarios = parse_stress_scenarios(
            settings.research_liquidity_stress_scenarios
        )
        per_symbol = (
            (candidate.get("validation_summary") or {}).get("per_symbol") or {}
        ).get(symbol) or {}
        base = int(per_symbol.get("base_interval_minutes") or interval)
        if base != interval:
            loaded: list[dict[str, Any]] = []
            for result in results:
                window = result.get("window") or {}
                rows = await load_research_timeframe_candles(
                    repository=backtest_repository,
                    exchange=settings.market_data_provider.lower(),
                    symbol=symbol,
                    target_interval_minutes=base,
                    start=_parse_time(window["test_start"]),
                    end=_parse_time(window["test_end"]),
                )
                loaded.extend(rows["rows"])
            candles = list({str(r["open_time"]): r for r in loaded}.values())
        return analyze_block(
            results,
            candles=candles,
            interval_minutes=base,
            scenarios=scenarios,
        )
    except Exception as exc:  # noqa: BLE001 - analysis only
        return {
            "status": "unavailable",
            "reason": f"{type(exc).__name__}: {exc}"[:300],
        }


def no_history_diagnosis(symbol: str, history: dict) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "status": "no_history",
        "reason": str(history.get("status") or "insufficient_history"),
        "windows": 0,
        "trades": 0,
    }


async def cmd_diagnose(args, candidates) -> dict[str, Any]:
    from app.services.research_validation import _load_candle_sets
    from app.services.walk_forward_runner import parse_utc_datetime

    settings = get_settings()
    research_repository, backtest_repository, _ = await _repositories(
        settings
    )
    histories = await _candidate_history(research_repository, candidates)
    if args.symbol:
        histories = {
            symbol: history
            for symbol, history in histories.items()
            if symbol == args.symbol
        }
        if not histories:
            raise SystemExit(f"No validated history for {args.symbol}")
    # A symbol validation found no candles for (``insufficient_history``)
    # has no history range: report it and diagnose only the others.
    no_history = []
    for symbol, history in sorted(histories.items()):
        if history.get("history_start") and history.get("history_end"):
            continue
        item = no_history_diagnosis(symbol, history)
        no_history.append(item)
        print(json.dumps(item, default=str), flush=True)
    histories = {
        symbol: history
        for symbol, history in histories.items()
        if history.get("history_start") and history.get("history_end")
    }
    diagnosis = []
    trades = []
    if not histories:
        return {
            "trade_diagnosis": trades,
            "rule_pass_rates": diagnosis,
            "no_history": no_history,
        }
    for spec in candidates:
        rules = spec["genome"]["rule_spec"]["entry_rules"]
        interval = rules[0]["timeframe_minutes"]
        candidate = await _load_candidate(research_repository, spec)
        for symbol in sorted(histories):
            item = {
                "label": spec["label"],
                "symbol": symbol,
                "run": "current",
                **await _trade_diagnosis_for(
                    research_repository=research_repository,
                    backtest_repository=backtest_repository,
                    settings=settings,
                    candidate=candidate,
                    symbol=symbol,
                    interval=interval,
                ),
            }
            trades.append(item)
            print(json.dumps(item, default=str), flush=True)
            if args.previous_candidate_id:
                previous = await research_repository.get_strategy_candidate(
                    candidate_id=UUID(args.previous_candidate_id)
                )
                if previous is None:
                    raise SystemExit("Unknown --previous-candidate-id")
                item = {
                    "label": spec["label"],
                    "symbol": symbol,
                    "run": "previous",
                    **await _trade_diagnosis_for(
                        research_repository=research_repository,
                        backtest_repository=backtest_repository,
                        settings=settings,
                        candidate=dict(previous),
                        symbol=symbol,
                        interval=interval,
                    ),
                }
                trades.append(item)
                print(json.dumps(item, default=str), flush=True)
        single_rule_genomes = []
        for rule in rules:
            single = deepcopy(spec["genome"])
            single["rule_spec"]["entry_rules"] = [rule]
            single_rule_genomes.append((rule["feature"], single))
        for symbol, history in sorted(histories.items()):
            end = parse_utc_datetime(history["history_end"])
            start = end - timedelta(days=args.days)
            candle_sets = await _load_candle_sets(
                repository=backtest_repository,
                exchange=settings.market_data_provider.lower(),
                symbol=symbol,
                timeframes={interval},
                start=start,
                end=end,
                settings=settings,
                history_candles=RESEARCH_HISTORY_CANDLES,
            )
            prepared = prepare_multitimeframe_backtest(
                candle_sets=candle_sets,
                symbol=symbol,
                base_interval_minutes=interval,
                # Same resolution as candidate validation: a genome without
                # the research field decides at the runtime cadence.
                evaluation_interval_minutes=(
                    research_evaluation_interval_for_genome(
                        spec["genome"],
                        default=max(
                            1, settings.intelligence_poll_seconds // 60
                        ),
                    )
                ),
                history_candles=RESEARCH_HISTORY_CANDLES,
                min_candles=settings.quant_min_candles,
                evaluation_start=start,
                evaluation_end=end,
            )
            counts = {feature: 0 for feature, _ in single_rule_genomes}
            joint = 0
            for _, _, snapshots in prepared.evaluation_points:
                passed_all = True
                for feature, single in single_rule_genomes:
                    signal = evaluate_registered_strategy(
                        genome=single, snapshots=snapshots
                    )
                    passed = (
                        signal is not None
                        and signal.action == TradeAction.BUY
                    )
                    counts[feature] += int(passed)
                    passed_all = passed_all and passed
                joint += int(passed_all)
            total = len(prepared.evaluation_points)
            item = {
                "label": spec["label"],
                "symbol": symbol,
                "window_start": start.isoformat(),
                "window_end": end.isoformat(),
                "evaluation_points": total,
                "rule_pass_rate": {
                    feature: (count / total if total else None)
                    for feature, count in counts.items()
                },
                "all_rules_pass_count": joint,
                "candle_count": len(candle_sets.get(interval) or []),
            }
            diagnosis.append(item)
            print(json.dumps(item, default=str), flush=True)
    return {
        "trade_diagnosis": trades,
        "rule_pass_rates": diagnosis,
        "no_history": no_history,
    }


def _comparison_rows(candidate: dict, baseline: dict) -> list[dict]:
    keys = (
        ("trade_count", "Antal trades"),
        ("win_rate_pct", "Win rate %"),
        ("average_r", "Genomsnittlig R"),
        ("max_window_drawdown_pct", "Max drawdown % (värsta fönster)"),
        ("window_sharpe_annualized", "Sharpe (fönsterbaserad, approx.)"),
        ("positive_windows", "Fönster med positivt resultat"),
        ("compound_return_pct", "Sammansatt avkastning %"),
    )
    rows = []
    for key, title in keys:
        value = candidate.get(key)
        base = baseline.get(key)
        delta = (
            value - base
            if isinstance(value, (int, float))
            and isinstance(base, (int, float))
            else None
        )
        rows.append(
            {"metric": title, "candidate": value, "baseline": base,
             "difference": delta}
        )
    return rows


async def cmd_report(args, candidates) -> dict[str, Any]:
    settings = get_settings()
    research_repository, _, _ = await _repositories(settings)
    test_days = settings.research_walk_forward_test_days
    baseline: dict[str, dict[str, Any]] = {}
    for symbol in settings.market_data_symbol_list:
        path = _baseline_path(args.output_dir, symbol)
        if path.exists():
            stored = json.loads(path.read_text(encoding="utf-8"))
            baseline[symbol] = window_metrics(
                stored["results"], test_days=test_days
            )
    report = {"spec_version": SPEC_VERSION, "baseline": baseline,
              "candidates": []}
    for spec in candidates:
        candidate = await _load_candidate(research_repository, spec)
        summary = candidate.get("validation_summary") or {}
        windows = await _checkpoint_windows(research_repository, candidate)
        per_symbol = {
            symbol: window_metrics(results, test_days=test_days)
            for symbol, results in sorted(windows.items())
        }
        eligibility = summary.get("challenger_eligibility") or {}
        positive_symbols = [
            symbol
            for symbol, metrics in per_symbol.items()
            if metrics["compound_return_pct"] > 0
        ]
        report["candidates"].append(
            {
                "label": spec["label"],
                "id": str(spec["id"]),
                "lineage": spec["lineage"],
                "status": candidate.get("status"),
                "rejection_reason": summary.get("rejection_reason"),
                "evidence_level": evidence_label(per_symbol),
                "per_symbol": per_symbol,
                "comparison": {
                    symbol: _comparison_rows(
                        metrics, baseline.get(symbol) or {}
                    )
                    for symbol, metrics in per_symbol.items()
                },
                "pooled_challenger_eligibility": {
                    "version": summary.get("challenger_eligibility_version")
                    or "challenger-eligibility-v1",
                    "eligible": eligibility.get("eligible"),
                    "reason": eligibility.get("reason"),
                    "paths": eligibility.get("paths"),
                    "checks": eligibility.get("checks"),
                    "risk_adjusted_checks": eligibility.get(
                        "risk_adjusted_checks"
                    ),
                    "symbols": sorted(
                        (summary.get("per_symbol") or {}).keys()
                    ),
                    "carried_over_symbols": (
                        summary.get("checkpointing") or {}
                    ).get("carried_over_symbols", []),
                },
                "per_symbol_vs_pooled_flag": (
                    bool(eligibility.get("eligible"))
                    and len(positive_symbols) < len(per_symbol)
                ),
                "checkpointing": summary.get("checkpointing"),
            }
        )
    return report


COMMANDS = {
    "plan": cmd_plan,
    "create": cmd_create,
    "validate": cmd_validate,
    "persist": cmd_persist,
    "baseline": cmd_baseline,
    "diagnose": cmd_diagnose,
    "report": cmd_report,
}


def main() -> None:
    global SPEC_VERSION
    parser = argparse.ArgumentParser(
        description=(
            "Step 5b: run breakout_trend as four research_rule_spec_v1 "
            "candidates through the existing validation chain. "
            "Research-only; zero PAPER/LIVE authority."
        )
    )
    parser.add_argument("command", choices=sorted(COMMANDS))
    parser.add_argument(
        "--only",
        help="Comma-separated candidate labels (A,B,C,D).",
    )
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument(
        "--output-dir",
        default="/var/lib/tradingcenter/step5b",
        help="Baseline window results and reports.",
    )
    parser.add_argument("--output", help="Write the command result as JSON.")
    parser.add_argument(
        "--diagnosis-file",
        help=(
            "persist: a `diagnose --output` file whose rows are stored in "
            "each experiment summary under `diagnosis`."
        ),
    )
    parser.add_argument(
        "--days",
        type=int,
        default=90,
        help="diagnose: trailing days of the validation range.",
    )
    parser.add_argument(
        "--candidate",
        help="diagnose: one candidate label (same as --only with one label).",
    )
    parser.add_argument(
        "--symbol",
        help="diagnose: restrict to one symbol, e.g. BTC/USD.",
    )
    parser.add_argument(
        "--previous-candidate-id",
        help=(
            "diagnose: also analyze an earlier (e.g. archived) candidate's "
            "checkpointed trades for comparison."
        ),
    )
    parser.add_argument(
        "--spec",
        choices=sorted(
            name.rsplit("-", 1)[-1] for name in SPEC_VERSIONS
        ),
        default=SPEC_VERSION.rsplit("-", 1)[-1],
        help="Frozen candidate spec version (default: latest).",
    )
    args = parser.parse_args()

    SPEC_VERSION = f"breakout-trend-candidates-{args.spec}"
    candidates = _selected(build_candidates(), args.candidate or args.only)
    payload = asyncio.run(COMMANDS[args.command](args, candidates))
    text = json.dumps(payload, indent=2, sort_keys=True, default=str)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
        print(f"output={args.output}")
    if args.command in {"plan", "report"}:
        print(text)


if __name__ == "__main__":
    main()
