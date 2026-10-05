from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from typing import Any, Iterable

import pandas as pd

from app.services.entry_counterfactual_research import (
    DISTANCE_THRESHOLDS,
    _evaluate_variant,
)
from app.services.entry_failure_analyzer import (
    build_entry_failure_family_context,
)
from app.services.loss_path_analyzer import estimate_break_even_mfe_pct
from app.services.market_structure import MARKET_STRUCTURE_VERSION
from app.services.quant import (
    QuantComputationError,
    compute_quant_snapshot_from_prepared_frame,
    prepare_quant_frame,
)
from app.services.research_entry_context_backfill import (
    REQUIRED_TIMEFRAMES,
    _canonical_candle_rows,
    _time,
)
from app.services.research_feature_engine import FEATURE_ENGINE_VERSION


ANALYZER_VERSION = "research-candidate-entry-counterfactual-v1"
POLICY_VERSION = "single-resistance-room-frozen-grid-v1"
RULE_FAMILY = "resistance_room_gate"
SOURCE_FAILURE_FAMILY = "POOR_RESISTANCE_ROOM"
ZERO = Decimal("0")
ONE_HUNDRED = Decimal("100")


class ResearchCandidateEntryCounterfactualError(RuntimeError):
    pass


def _d(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _metric(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return str(value.quantize(Decimal("0.00000001")))


def _fingerprint(value: Any) -> str:
    return sha256(
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    ).hexdigest()


def _trade_return_pct(raw: dict[str, Any]) -> Decimal | None:
    pnl = _d(raw.get("net_pnl_usd"))
    entry = _d(raw.get("entry_fill_price_usd"))
    quantity = _d(raw.get("quantity"))
    if (
        pnl is None
        or entry is None
        or quantity is None
        or entry <= ZERO
        or quantity <= ZERO
    ):
        return None
    return pnl / (entry * quantity) * ONE_HUNDRED


def _checkpoint_trades(
    checkpoint_rows: Iterable[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    trades: list[dict[str, Any]] = []
    skipped_missing_entry = 0
    skipped_missing_return = 0

    for row in checkpoint_rows:
        if str(row.get("checkpoint_kind") or "") != "walk_forward":
            continue
        payload = (
            row.get("payload")
            if isinstance(row.get("payload"), dict)
            else {}
        )
        result = (
            payload.get("result")
            if isinstance(payload.get("result"), dict)
            else {}
        )
        strategy = (
            result.get("strategy")
            if isinstance(result.get("strategy"), dict)
            else {}
        )
        audit = (
            strategy.get("trade_audit")
            if isinstance(strategy.get("trade_audit"), list)
            else []
        )
        symbol = str(row.get("symbol") or strategy.get("symbol") or "")
        window_index = int(row.get("window_index") or 0)

        for trade_index, raw in enumerate(audit):
            if not isinstance(raw, dict) or not raw.get("entry_time"):
                skipped_missing_entry += 1
                continue
            net_return = _trade_return_pct(raw)
            if net_return is None:
                skipped_missing_return += 1
                continue
            pnl = _d(raw.get("net_pnl_usd")) or ZERO
            entry_at = _time(raw["entry_time"])
            trade_key = _fingerprint(
                {
                    "symbol": symbol,
                    "window_index": window_index,
                    "trade_index": trade_index,
                    "entry_time": entry_at.isoformat(),
                    "exit_time": raw.get("exit_time"),
                    "entry_fill_price_usd": raw.get(
                        "entry_fill_price_usd"
                    ),
                    "quantity": raw.get("quantity"),
                }
            )[:32]
            trades.append(
                {
                    "trade_key": trade_key,
                    "symbol": symbol,
                    "window_index": window_index,
                    "trade_index": trade_index,
                    "entry_at": entry_at,
                    "actual_outcome": (
                        "win"
                        if pnl > ZERO
                        else "loss"
                        if pnl < ZERO
                        else "flat"
                    ),
                    "actual_net_return_pct": _metric(net_return),
                    "entry_strategy_snapshot": (
                        raw.get("entry_strategy_snapshot")
                        if isinstance(
                            raw.get("entry_strategy_snapshot"),
                            dict,
                        )
                        else {}
                    ),
                }
            )

    return trades, {
        "skipped_missing_entry": skipped_missing_entry,
        "skipped_missing_return": skipped_missing_return,
    }


def _distance_only_variants() -> list[dict[str, Any]]:
    return [
        {
            "variant_id": (
                f"distance_only:X={format(value, 'f')}"
            ),
            "family": "distance_only",
            "distance_threshold_pct": _metric(value),
            "strength_threshold": None,
        }
        for value in DISTANCE_THRESHOLDS
    ]


def _validate_ranking(ranking: dict[str, Any]) -> dict[str, Any]:
    if str(ranking.get("status") or "completed") != "completed":
        raise ResearchCandidateEntryCounterfactualError(
            "Entry Failure Hypothesis Ranking is not completed"
        )
    if (
        str(ranking.get("selected_failure_family") or "")
        != SOURCE_FAILURE_FAMILY
    ):
        raise ResearchCandidateEntryCounterfactualError(
            "Counterfactual v1 requires POOR_RESISTANCE_ROOM to be "
            "the selected ranking hypothesis"
        )

    selected = None
    for row in ranking.get("rankings") or []:
        if (
            isinstance(row, dict)
            and str(row.get("failure_family") or "")
            == SOURCE_FAILURE_FAMILY
            and int(row.get("rank") or 0) == 1
        ):
            selected = row
            break
    if selected is None:
        raise ResearchCandidateEntryCounterfactualError(
            "Selected ranking item is missing or is not rank 1"
        )
    if not bool(selected.get("coverage_gate_passed", True)):
        raise ResearchCandidateEntryCounterfactualError(
            "Selected ranking item did not pass its coverage gate"
        )
    if not bool(selected.get("hypothesis_eligible", True)):
        raise ResearchCandidateEntryCounterfactualError(
            "Selected ranking item is not hypothesis eligible"
        )

    proposed = (
        selected.get("proposed_test")
        if isinstance(selected.get("proposed_test"), dict)
        else {}
    )
    if (
        str(proposed.get("test_design") or "")
        != "single_rule_counterfactual"
    ):
        raise ResearchCandidateEntryCounterfactualError(
            "Selected ranking item does not request a "
            "single-rule counterfactual"
        )
    if str(proposed.get("rule_family") or "") != RULE_FAMILY:
        raise ResearchCandidateEntryCounterfactualError(
            "Selected ranking hypothesis is not resistance_room_gate"
        )
    if (
        str(proposed.get("threshold_selection") or "")
        != "frozen_grid_required"
    ):
        raise ResearchCandidateEntryCounterfactualError(
            "Selected ranking hypothesis does not require a frozen grid"
        )
    if bool(proposed.get("parameter_selected")):
        raise ResearchCandidateEntryCounterfactualError(
            "Ranking must not preselect a counterfactual threshold"
        )
    if (
        str(proposed.get("causal_evidence_strength") or "")
        != "not_tested"
    ):
        raise ResearchCandidateEntryCounterfactualError(
            "Ranking hypothesis must still be "
            "causal_evidence_strength=not_tested"
        )
    return selected


def _distance_monotonicity(
    variants: list[dict[str, Any]],
) -> dict[str, Any]:
    by_threshold = sorted(
        variants,
        key=lambda row: _d(
            row["distance_threshold_pct"]
        )
        or ZERO,
    )
    checks: list[dict[str, Any]] = []
    previous = -1
    for row in by_threshold:
        blocked = int(row["blocked_entries"])
        passed = blocked >= previous
        checks.append(
            {
                "variant_id": row["variant_id"],
                "blocked_entries": blocked,
                "passed": passed,
            }
        )
        if not passed:
            raise ResearchCandidateEntryCounterfactualError(
                "Distance-only monotonicity check failed"
            )
        previous = blocked
    return {
        "status": "passed",
        "checks_performed": len(checks),
        "failed_checks": 0,
        "checks": checks,
    }


def evaluate_resistance_room_entries(
    entries: list[dict[str, Any]],
) -> dict[str, Any]:
    eligible_count = len(entries)
    context_count = sum(
        1 for row in entries if row["context_available"]
    )
    excluded_missing_context = eligible_count - context_count
    variants = [
        _evaluate_variant(
            definition=definition,
            entries=entries,
            eligible_entry_universe=eligible_count,
            excluded_missing_context=excluded_missing_context,
        )
        for definition in _distance_only_variants()
    ]
    integrity = _distance_monotonicity(variants)
    status_counts = Counter(
        str(row["rule_evidence_status"])
        for row in variants
    )
    return {
        "eligible_count": eligible_count,
        "context_count": context_count,
        "excluded_missing_context": excluded_missing_context,
        "variants": variants,
        "rule_evidence_status_counts": dict(
            sorted(status_counts.items())
        ),
        "integrity_checks": integrity,
    }


async def _reconstruct_entries(
    *,
    trades: list[dict[str, Any]],
    genome: dict[str, Any],
    backtest_repository: Any,
    exchange: str,
    history_candles: int,
    min_candles: int,
    break_even_mfe_pct: Decimal,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    grouped: dict[
        tuple[str, int],
        list[dict[str, Any]],
    ] = defaultdict(list)
    for trade in trades:
        grouped[
            (
                str(trade["symbol"]),
                int(trade["window_index"]),
            )
        ].append(trade)

    entries: list[dict[str, Any]] = []
    invalid_count = 0
    unavailable_count = 0

    for (symbol, window_index), group in sorted(grouped.items()):
        group = sorted(
            group,
            key=lambda row: (
                row["entry_at"],
                row["trade_index"],
            ),
        )
        earliest_entry = group[0]["entry_at"]
        latest_entry = group[-1]["entry_at"]

        frames: dict[int, pd.DataFrame] = {}
        for interval in REQUIRED_TIMEFRAMES:
            warmup_minutes = interval * (history_candles + 5)
            if interval == 1:
                warmup_minutes = max(warmup_minutes, 65)
            candle_rows = (
                await backtest_repository
                .get_historical_candles_between(
                    exchange=exchange,
                    symbol=symbol,
                    interval_minutes=interval,
                    start=earliest_entry
                    - timedelta(minutes=warmup_minutes),
                    end=latest_entry,
                )
            )
            if not candle_rows:
                continue
            try:
                frames[interval] = prepare_quant_frame(
                    candle_rows
                )
            except QuantComputationError:
                continue

        for trade in group:
            entry_at = trade["entry_at"]
            quant_context: dict[str, Any] = {symbol: {}}
            lookahead_passed = True

            for interval in REQUIRED_TIMEFRAMES:
                frame = frames.get(interval)
                if frame is None or frame.empty:
                    continue
                cutoff = pd.Timestamp(
                    entry_at - timedelta(minutes=interval)
                )
                selected = frame[
                    frame["open_time"] <= cutoff
                ].tail(history_candles)
                if len(selected) < min_candles:
                    continue
                try:
                    snapshot = (
                        compute_quant_snapshot_from_prepared_frame(
                            frame=selected,
                            order_book_imbalance=0.0,
                            exchange=exchange,
                            symbol=symbol,
                            interval_minutes=interval,
                            min_candles=min_candles,
                            include_market_structure=True,
                            include_price_action=True,
                        )
                    )
                except (QuantComputationError, ValueError):
                    continue
                source_open = _time(
                    snapshot["source_candle_open_time"]
                )
                if (
                    source_open + timedelta(minutes=interval)
                    > entry_at
                ):
                    lookahead_passed = False
                    continue
                quant_context[symbol][str(interval)] = snapshot

            pre_entry_candles: list[dict[str, Any]] = []
            one_frame = frames.get(1)
            if one_frame is not None and not one_frame.empty:
                pre_entry_frame = one_frame[
                    one_frame["open_time"]
                    <= pd.Timestamp(
                        entry_at - timedelta(minutes=1)
                    )
                ].tail(max(history_candles, 65))
                pre_entry_candles = _canonical_candle_rows(
                    pre_entry_frame
                )

            context_available = False
            minimum_room = None
            primary_regime = "unknown"
            status = "unavailable"
            try:
                context = build_entry_failure_family_context(
                    symbol=symbol,
                    entry_at=entry_at,
                    quant_context=quant_context,
                    strategy_snapshot=trade[
                        "entry_strategy_snapshot"
                    ],
                    genome=genome,
                    pre_entry_candles=pre_entry_candles,
                    break_even_mfe_pct=break_even_mfe_pct,
                    signal_history=None,
                    late_entry_supported=False,
                )
                validation = (
                    context.get("point_in_time_validation")
                    or {}
                )
                family_flags = (
                    context.get("family_flags")
                    or {}
                )
                features = (
                    context.get("entry_features")
                    or {}
                )
                point_in_time_verified = (
                    lookahead_passed
                    and int(
                        validation.get("future_snapshots")
                        or 0
                    )
                    == 0
                    and int(
                        validation.get("snapshots_checked")
                        or 0
                    )
                    > 0
                )
                family_testable = (
                    family_flags.get(
                        SOURCE_FAILURE_FAMILY
                    )
                    is not None
                )
                context_available = (
                    point_in_time_verified
                    and family_testable
                )
                minimum_room = features.get(
                    "minimum_resistance_room_pct"
                )
                primary_regime = str(
                    features.get("primary_regime")
                    or "unknown"
                )
                status = (
                    "reconstructed"
                    if context_available
                    else "unavailable"
                )
            except ValueError:
                status = "invalid"

            if status == "invalid":
                invalid_count += 1
            elif status == "unavailable":
                unavailable_count += 1

            entries.append(
                {
                    "trade_key": trade["trade_key"],
                    "symbol": symbol,
                    "window_index": window_index,
                    "opened_at": entry_at.isoformat(),
                    "calendar_period": (
                        entry_at.strftime("%Y-%m")
                    ),
                    "primary_regime": primary_regime,
                    "actual_outcome": trade[
                        "actual_outcome"
                    ],
                    "actual_net_return_pct": trade[
                        "actual_net_return_pct"
                    ],
                    "context_available": context_available,
                    "resistance_present": (
                        minimum_room is not None
                    ),
                    "resistance_room_pct": minimum_room,
                    "resistance_strength": None,
                    "reconstruction_status": status,
                    "lookahead_check_passed": (
                        lookahead_passed
                    ),
                }
            )

    return entries, {
        "invalid_contexts": invalid_count,
        "unavailable_contexts": unavailable_count,
    }


async def run_research_candidate_entry_counterfactual(
    *,
    candidate: dict[str, Any],
    checkpoint_rows: list[dict[str, Any]],
    ranking: dict[str, Any],
    backtest_repository: Any,
    exchange: str,
    history_candles: int,
    min_candles: int,
    fee_bps: Decimal,
    slippage_bps: Decimal,
) -> dict[str, Any]:
    if str(candidate.get("status") or "") != "rejected":
        raise ResearchCandidateEntryCounterfactualError(
            "Counterfactual v1 only accepts rejected "
            "Research candidates"
        )
    if history_candles < min_candles:
        raise ResearchCandidateEntryCounterfactualError(
            "history_candles must be >= min_candles"
        )

    selected = _validate_ranking(ranking)
    candidate_id = str(candidate.get("id") or "")
    ranking_candidate_id = str(
        ranking.get("candidate_id") or candidate_id
    )
    if ranking_candidate_id != candidate_id:
        raise ResearchCandidateEntryCounterfactualError(
            "Ranking candidate does not match requested candidate"
        )
    validation = (
        candidate.get("validation_summary")
        if isinstance(
            candidate.get("validation_summary"),
            dict,
        )
        else {}
    )
    checkpointing = (
        validation.get("checkpointing")
        if isinstance(
            validation.get("checkpointing"),
            dict,
        )
        else {}
    )
    validation_fingerprint = str(
        checkpointing.get("fingerprint") or ""
    )
    if not validation_fingerprint:
        raise ResearchCandidateEntryCounterfactualError(
            "Candidate has no validation checkpoint fingerprint"
        )

    trades, source_counts = _checkpoint_trades(
        checkpoint_rows
    )
    if not trades:
        raise ResearchCandidateEntryCounterfactualError(
            "Candidate checkpoints contain no comparable "
            "completed trades"
        )

    genome = (
        candidate.get("genome")
        if isinstance(candidate.get("genome"), dict)
        else {}
    )
    break_even_mfe_pct = estimate_break_even_mfe_pct(
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
    )
    entries, reconstruction = await _reconstruct_entries(
        trades=trades,
        genome=genome,
        backtest_repository=backtest_repository,
        exchange=exchange,
        history_candles=history_candles,
        min_candles=min_candles,
        break_even_mfe_pct=break_even_mfe_pct,
    )

    evaluation = evaluate_resistance_room_entries(
        entries
    )
    eligible_count = evaluation["eligible_count"]
    context_count = evaluation["context_count"]
    excluded_missing_context = evaluation[
        "excluded_missing_context"
    ]
    variants = evaluation["variants"]
    integrity = evaluation["integrity_checks"]
    status_counts = Counter(
        {
            key: int(value)
            for key, value in evaluation[
                "rule_evidence_status_counts"
            ].items()
        }
    )

    winner_count = sum(
        1
        for row in entries
        if row["actual_outcome"] == "win"
    )
    loser_count = sum(
        1
        for row in entries
        if row["actual_outcome"] == "loss"
    )
    flat_count = sum(
        1
        for row in entries
        if row["actual_outcome"] == "flat"
    )

    source_result_fingerprint = str(
        ranking.get("result_fingerprint")
        or ranking.get("source_input_fingerprint")
        or ""
    )
    input_fingerprint = _fingerprint(
        {
            "candidate_id": candidate_id,
            "validation_fingerprint": (
                validation_fingerprint
            ),
            "ranking_run_id": str(
                ranking.get("id") or ""
            ),
            "source_result_fingerprint": (
                source_result_fingerprint
            ),
            "analyzer_version": ANALYZER_VERSION,
            "policy_version": POLICY_VERSION,
            "rule_family": RULE_FAMILY,
            "grid": _distance_only_variants(),
            "trade_keys": sorted(
                row["trade_key"]
                for row in entries
            ),
        }
    )

    return {
        "analyzer_version": ANALYZER_VERSION,
        "policy_version": POLICY_VERSION,
        "candidate_id": candidate_id,
        "validation_fingerprint": (
            validation_fingerprint
        ),
        "ranking_run_id": str(
            ranking.get("id") or ""
        ),
        "source_ranking_result_fingerprint": (
            source_result_fingerprint
        ),
        "selected_failure_family": (
            SOURCE_FAILURE_FAMILY
        ),
        "rule_family": RULE_FAMILY,
        "input_fingerprint": input_fingerprint,
        "feature_engine_version": (
            FEATURE_ENGINE_VERSION
        ),
        "market_structure_version": (
            MARKET_STRUCTURE_VERSION
        ),
        "data_source": (
            "research_validation_checkpoints"
        ),
        "sample_size": eligible_count,
        "winner_count": winner_count,
        "loser_count": loser_count,
        "flat_count": flat_count,
        "universe": {
            "checkpoint_trades": eligible_count,
            **source_counts,
            "trades_with_resistance_context": (
                context_count
            ),
            "excluded_missing_context": (
                excluded_missing_context
            ),
            "context_coverage_rate": (
                _metric(
                    Decimal(context_count)
                    / Decimal(eligible_count)
                )
                if eligible_count
                else None
            ),
            **reconstruction,
        },
        "hypothesis": selected.get("hypothesis"),
        "baseline": {
            "candidate_id": candidate_id,
            "validation_fingerprint": (
                validation_fingerprint
            ),
            "trade_outcomes_unchanged": True,
            "exit_logic_unchanged": True,
            "only_counterfactual_change": (
                RULE_FAMILY
            ),
        },
        "frozen_grid": {
            "distance_thresholds_pct": [
                _metric(value)
                for value in DISTANCE_THRESHOLDS
            ],
            "variant_count": len(variants),
            "strength_dimension_enabled": False,
            "reason": (
                "Single-rule v1 tests only "
                "resistance-room distance. Adding "
                "resistance strength would introduce "
                "a second rule."
            ),
        },
        "variants": variants,
        "rule_evidence_status_counts": dict(
            sorted(status_counts.items())
        ),
        "integrity_checks": integrity,
        "entries": entries,
        "authority": {
            "execution_authority": False,
            "paper_mutation_allowed": False,
            "candidate_creation_allowed": False,
            "production_threshold_selection_allowed": False,
            "automatic_experiment_start_allowed": False,
            "promotion_allowed": False,
            "live_execution_allowed": False,
        },
        "next_stage": "counterfactual_result_review",
        "warnings": [
            (
                "This run tests only "
                "resistance_room_gate; no second "
                "rule or strength condition is "
                "introduced."
            ),
            (
                "The threshold grid was frozen "
                "before this candidate "
                "counterfactual result is observed."
            ),
            (
                "Winner and loser outcomes are "
                "scored only after the point-in-time "
                "accept/block decision."
            ),
            (
                "Overall variant status is not "
                "BTC/ETH or walk-forward-window "
                "robustness proof; replication "
                "review remains a separate next "
                "stage."
            ),
            (
                "No threshold is selected "
                "automatically and no candidate, "
                "PAPER, Risk Guard, promotion or "
                "LIVE state is changed."
            ),
        ],
    }
