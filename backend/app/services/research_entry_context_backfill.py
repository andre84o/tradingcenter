from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from typing import Any, Iterable

import pandas as pd

from app.services.entry_failure_analyzer import (
    ANALYZER_VERSION,
    FAILURE_FAMILIES,
    build_entry_failure_family_context,
)
from app.services.loss_path_analyzer import estimate_break_even_mfe_pct
from app.services.market_structure import MARKET_STRUCTURE_VERSION
from app.services.quant import (
    QuantComputationError,
    compute_quant_snapshot_from_prepared_frame,
    prepare_quant_frame,
)
from app.services.research_entry_failure_adapter import (
    classify_research_source_failure,
)
from app.services.research_feature_engine import FEATURE_ENGINE_VERSION


BACKFILL_VERSION = "research-entry-context-backfill-v1"
COVERAGE_POLICY_VERSION = "research-entry-family-coverage-v1"
SOURCE = "historical_candles"
REQUIRED_TIMEFRAMES = (1, 5, 15, 60, 240, 1440)
FEATURE_METRICS = (
    "score",
    "rsi_14",
    "momentum_10_pct",
    "macd_histogram_pct",
    "vwap_distance_pct",
    "atr_pct",
    "nearest_support_strength",
    "nearest_support_distance_pct",
    "nearest_resistance_strength",
    "nearest_resistance_distance_pct",
)
ZERO = Decimal("0")
ONE = Decimal("1")


class ResearchEntryContextBackfillError(RuntimeError):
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
    return format(value.quantize(Decimal("0.00000001")), "f")


def _time(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _fingerprint(value: Any) -> str:
    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return sha256(encoded).hexdigest()


def _trade_cost_pct(trade: dict[str, Any]) -> Decimal | None:
    entry = _d(trade.get("entry_fill_price_usd"))
    quantity = _d(trade.get("quantity"))
    fee = _d(trade.get("exchange_fee_usd")) or ZERO
    slippage = _d(trade.get("slippage_cost_usd")) or ZERO
    if (
        entry is None
        or quantity is None
        or entry <= ZERO
        or quantity <= ZERO
    ):
        return None
    return (fee + slippage) / (entry * quantity) * Decimal("100")


def _normalized_trade(
    *,
    raw: dict[str, Any],
    symbol: str,
    window_index: int,
    trade_index: int,
) -> dict[str, Any]:
    pnl = _d(raw.get("net_pnl_usd"))
    path = (
        raw.get("path_metrics")
        if isinstance(raw.get("path_metrics"), dict)
        else {}
    )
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
    return {
        "trade_key": trade_key,
        "symbol": symbol,
        "window_index": window_index,
        "trade_index": trade_index,
        "entry_at": entry_at,
        "outcome": (
            "winner"
            if pnl is not None and pnl > ZERO
            else "loser"
        ),
        "exit_reason": raw.get("exit_reason"),
        "mfe_pct": path.get("mfe_pct"),
        "mae_pct": path.get("mae_pct"),
        "total_cost_pct": _metric(_trade_cost_pct(raw)),
        "entry_strategy_snapshot": (
            raw.get("entry_strategy_snapshot")
            if isinstance(
                raw.get("entry_strategy_snapshot"),
                dict,
            )
            else {}
        ),
    }


def _eligible_trades(
    checkpoint_rows: Iterable[dict[str, Any]],
) -> list[dict[str, Any]]:
    outputs: list[dict[str, Any]] = []
    for row in checkpoint_rows:
        if str(row.get("checkpoint_kind")) != "walk_forward":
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
        trades = (
            strategy.get("trade_audit")
            if isinstance(strategy.get("trade_audit"), list)
            else []
        )
        symbol = str(
            row.get("symbol")
            or strategy.get("symbol")
            or ""
        )
        window_index = int(row.get("window_index") or 0)
        for trade_index, raw in enumerate(trades):
            if not isinstance(raw, dict) or not raw.get("entry_time"):
                continue
            normalized = _normalized_trade(
                raw=raw,
                symbol=symbol,
                window_index=window_index,
                trade_index=trade_index,
            )
            source = classify_research_source_failure(normalized)
            if source["entry_failure_eligible"]:
                normalized["source_failure"] = source
                outputs.append(normalized)
    return outputs


def _canonical_candle_rows(
    frame: pd.DataFrame,
) -> list[dict[str, Any]]:
    columns = [
        name
        for name in (
            "open_time",
            "open",
            "high",
            "low",
            "close",
            "vwap",
            "volume_base",
        )
        if name in frame.columns
    ]
    rows: list[dict[str, Any]] = []
    for item in frame[columns].to_dict("records"):
        row = dict(item)
        if "open_time" in row:
            row["open_time"] = pd.Timestamp(
                row["open_time"]
            ).isoformat()
        rows.append(row)
    return rows


def _feature_rows(
    *,
    context: dict[str, Any],
    point_in_time_verified: bool,
    lookahead_check_passed: bool,
) -> list[dict[str, Any]]:
    features = (
        context.get("entry_features")
        if isinstance(context.get("entry_features"), dict)
        else {}
    )
    outputs: list[dict[str, Any]] = []

    def add(
        name: str,
        value: Any,
        *,
        reason: str | None = None,
        status: str | None = None,
    ) -> None:
        resolved_status = status or (
            "reconstructed" if value is not None else "unavailable"
        )
        outputs.append(
            {
                "feature_name": name,
                "value": value,
                "source": SOURCE,
                "algorithm_version": BACKFILL_VERSION,
                "point_in_time_verified": point_in_time_verified,
                "lookahead_check_passed": lookahead_check_passed,
                "reconstruction_status": resolved_status,
                "unavailable_reason": (
                    reason
                    if value is None
                    or resolved_status != "reconstructed"
                    else None
                ),
            }
        )

    add(
        "pre_entry_runup_60m_pct",
        features.get("pre_entry_runup_60m_pct"),
        reason=features.get("pre_entry_runup_status"),
    )
    add("primary_regime", features.get("primary_regime"))
    add("volatility_state", features.get("volatility_state"))
    add(
        "minimum_resistance_room_pct",
        features.get("minimum_resistance_room_pct"),
        reason="insufficient_market_structure_levels",
    )

    confirmation = (
        features.get("weighted_confirmation")
        if isinstance(
            features.get("weighted_confirmation"),
            dict,
        )
        else {}
    )
    add(
        "positive_weighted_timeframe_count",
        confirmation.get("positive_weighted_timeframe_count"),
        reason="timeframe_weights_or_scores_unavailable",
    )
    add(
        "nonpositive_weighted_timeframe_count",
        confirmation.get("nonpositive_weighted_timeframe_count"),
        reason="timeframe_weights_or_scores_unavailable",
    )

    timeframes = (
        features.get("timeframes")
        if isinstance(features.get("timeframes"), dict)
        else {}
    )
    for interval in REQUIRED_TIMEFRAMES:
        row = (
            timeframes.get(str(interval))
            if isinstance(timeframes.get(str(interval)), dict)
            else {}
        )
        for metric in FEATURE_METRICS:
            add(
                f"{interval}m.{metric}",
                row.get(metric),
                reason="historical_snapshot_or_feature_unavailable",
            )

    add(
        "late_entry",
        None,
        reason="requires_point_in_time_signal_history",
        status="unsupported",
    )
    return outputs


def _family_coverage(
    *,
    contexts: list[dict[str, Any]],
    minimum_family_coverage: Decimal,
) -> list[dict[str, Any]]:
    eligible = len(contexts)
    outputs: list[dict[str, Any]] = []
    for family in FAILURE_FAMILIES:
        covered = 0
        tagged = 0
        for row in contexts:
            payload = (
                row.get("context")
                if isinstance(row.get("context"), dict)
                else {}
            )
            flags = (
                payload.get("family_flags")
                if isinstance(payload.get("family_flags"), dict)
                else {}
            )
            value = flags.get(family)
            if value is None:
                continue
            covered += 1
            if value is True:
                tagged += 1
        rate = (
            Decimal(covered) / Decimal(eligible)
            if eligible
            else ZERO
        )
        gate = (
            family != "LATE_ENTRY"
            and rate >= minimum_family_coverage
        )
        outputs.append(
            {
                "failure_family": family,
                "eligible_trades": eligible,
                "covered_trades": covered,
                "tagged_trades": tagged,
                "coverage_rate": _metric(rate),
                "coverage_gate_passed": gate,
                "hypothesis_eligible": gate and tagged > 0,
                "policy_version": COVERAGE_POLICY_VERSION,
            }
        )
    return outputs


async def build_research_entry_context_backfill(
    *,
    candidate: dict[str, Any],
    checkpoint_rows: list[dict[str, Any]],
    backtest_repository: Any,
    exchange: str,
    history_candles: int,
    min_candles: int,
    fee_bps: Decimal,
    slippage_bps: Decimal,
    minimum_family_coverage: Decimal,
) -> dict[str, Any]:
    if str(candidate.get("status") or "") != "rejected":
        raise ResearchEntryContextBackfillError(
            "Entry Context Backfill only accepts rejected candidates"
        )
    if history_candles < min_candles:
        raise ResearchEntryContextBackfillError(
            "history_candles must be >= min_candles"
        )
    if (
        minimum_family_coverage < ZERO
        or minimum_family_coverage > ONE
    ):
        raise ResearchEntryContextBackfillError(
            "minimum_family_coverage must be between 0 and 1"
        )

    validation = (
        candidate.get("validation_summary")
        if isinstance(candidate.get("validation_summary"), dict)
        else {}
    )
    checkpointing = (
        validation.get("checkpointing")
        if isinstance(validation.get("checkpointing"), dict)
        else {}
    )
    validation_fingerprint = str(
        checkpointing.get("fingerprint") or ""
    )
    if not validation_fingerprint:
        raise ResearchEntryContextBackfillError(
            "Candidate has no validation checkpoint fingerprint"
        )

    candidate_id = str(candidate.get("id") or "")
    genome = (
        candidate.get("genome")
        if isinstance(candidate.get("genome"), dict)
        else {}
    )
    eligible = _eligible_trades(checkpoint_rows)
    if not eligible:
        raise ResearchEntryContextBackfillError(
            "No NO_OPPORTUNITY_LOSS-like trades are available for backfill"
        )

    break_even_mfe_pct = estimate_break_even_mfe_pct(
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
    )
    request_fingerprint = _fingerprint(
        {
            "candidate_id": candidate_id,
            "validation_fingerprint": validation_fingerprint,
            "backfill_version": BACKFILL_VERSION,
            "analyzer_version": ANALYZER_VERSION,
            "feature_engine_version": FEATURE_ENGINE_VERSION,
            "market_structure_version": MARKET_STRUCTURE_VERSION,
            "exchange": exchange,
            "history_candles": history_candles,
            "min_candles": min_candles,
            "fee_bps": str(fee_bps),
            "slippage_bps": str(slippage_bps),
            "minimum_family_coverage": str(
                minimum_family_coverage
            ),
        }
    )

    grouped: dict[
        tuple[str, int],
        list[dict[str, Any]],
    ] = defaultdict(list)
    for trade in eligible:
        grouped[
            (
                str(trade["symbol"]),
                int(trade["window_index"]),
            )
        ].append(trade)

    contexts: list[dict[str, Any]] = []
    invalid_count = 0
    unavailable_count = 0

    for (symbol, window_index), trades in sorted(grouped.items()):
        trades = sorted(
            trades,
            key=lambda row: (
                row["entry_at"],
                row["trade_index"],
            ),
        )
        earliest_entry = trades[0]["entry_at"]
        latest_entry = trades[-1]["entry_at"]

        frames: dict[int, pd.DataFrame] = {}
        for interval in REQUIRED_TIMEFRAMES:
            warmup_minutes = interval * (history_candles + 5)
            if interval == 1:
                warmup_minutes = max(warmup_minutes, 65)
            rows = (
                await backtest_repository.get_historical_candles_between(
                    exchange=exchange,
                    symbol=symbol,
                    interval_minutes=interval,
                    start=earliest_entry
                    - timedelta(minutes=warmup_minutes),
                    end=latest_entry,
                )
            )
            if not rows:
                continue
            try:
                frames[interval] = prepare_quant_frame(rows)
            except QuantComputationError:
                continue

        for trade in trades:
            entry_at = trade["entry_at"]
            quant_context: dict[str, Any] = {symbol: {}}
            snapshot_input_fingerprints: dict[str, str] = {}
            source_starts: list[datetime] = []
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
                if source_open + timedelta(minutes=interval) > entry_at:
                    lookahead_passed = False
                    continue

                quant_context[symbol][str(interval)] = snapshot
                first_open = pd.Timestamp(
                    selected["open_time"].iloc[0]
                ).to_pydatetime()
                source_starts.append(_time(first_open))
                snapshot_input_fingerprints[str(interval)] = (
                    _fingerprint(_canonical_candle_rows(selected))
                )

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

            point_in_time_verified = False
            reconstruction_status = "unavailable"
            try:
                context_payload = build_entry_failure_family_context(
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
                context_payload["source_failure"] = trade[
                    "source_failure"
                ]
                validation_result = context_payload[
                    "point_in_time_validation"
                ]
                point_in_time_verified = (
                    lookahead_passed
                    and int(
                        validation_result.get("future_snapshots")
                        or 0
                    )
                    == 0
                    and int(
                        validation_result.get("snapshots_checked")
                        or 0
                    )
                    > 0
                )
                if point_in_time_verified:
                    reconstruction_status = (
                        "reconstructed"
                        if any(
                            value is not None
                            for value in context_payload[
                                "family_flags"
                            ].values()
                        )
                        else "unavailable"
                    )
                else:
                    reconstruction_status = "invalid"
            except ValueError as exc:
                lookahead_passed = False
                reconstruction_status = "invalid"
                context_payload = {
                    "error": str(exc),
                    "family_flags": {
                        family: None
                        for family in FAILURE_FAMILIES
                    },
                    "missing_features": [
                        {
                            "feature": "point_in_time_context",
                            "reason": "invalid_reconstruction",
                            "detail": str(exc),
                        }
                    ],
                    "late_entry": {
                        "supported": False,
                        "status": "unsupported_in_backfill_v1",
                    },
                    "source_failure": trade[
                        "source_failure"
                    ],
                }

            if reconstruction_status == "invalid":
                invalid_count += 1
            elif reconstruction_status == "unavailable":
                unavailable_count += 1

            context_fingerprint = _fingerprint(
                {
                    "candidate_id": candidate_id,
                    "trade_key": trade["trade_key"],
                    "entry_at": entry_at.isoformat(),
                    "snapshot_inputs": snapshot_input_fingerprints,
                    "backfill_version": BACKFILL_VERSION,
                    "feature_engine_version": FEATURE_ENGINE_VERSION,
                    "market_structure_version": (
                        MARKET_STRUCTURE_VERSION
                    ),
                    "point_in_time_verified": (
                        point_in_time_verified
                    ),
                    "lookahead_check_passed": lookahead_passed,
                }
            )

            contexts.append(
                {
                    "trade_key": trade["trade_key"],
                    "symbol": symbol,
                    "window_index": window_index,
                    "entry_at": entry_at.isoformat(),
                    "source_start_at": (
                        min(source_starts).isoformat()
                        if source_starts
                        else None
                    ),
                    "source_cutoff_at": entry_at.isoformat(),
                    "context_fingerprint": context_fingerprint,
                    "point_in_time_verified": (
                        point_in_time_verified
                    ),
                    "lookahead_check_passed": lookahead_passed,
                    "reconstruction_status": reconstruction_status,
                    "context": context_payload,
                    "features": _feature_rows(
                        context=context_payload,
                        point_in_time_verified=(
                            point_in_time_verified
                        ),
                        lookahead_check_passed=(
                            lookahead_passed
                        ),
                    ),
                }
            )

    input_fingerprint = _fingerprint(
        {
            "request_fingerprint": request_fingerprint,
            "contexts": [
                {
                    "trade_key": row["trade_key"],
                    "context_fingerprint": (
                        row["context_fingerprint"]
                    ),
                }
                for row in sorted(
                    contexts,
                    key=lambda item: item["trade_key"],
                )
            ],
        }
    )
    coverage = _family_coverage(
        contexts=contexts,
        minimum_family_coverage=minimum_family_coverage,
    )

    primary_counts = Counter()
    tag_counts = Counter()
    for row in contexts:
        payload = row["context"]
        classification = (
            payload.get("classification")
            if isinstance(
                payload.get("classification"),
                dict,
            )
            else {}
        )
        primary_counts[
            str(
                classification.get(
                    "primary_entry_failure"
                )
                or "INSUFFICIENT_ENTRY_FEATURES"
            )
        ] += 1
        for tag in classification.get("diagnostic_tags") or []:
            tag_counts[str(tag)] += 1

    summary = {
        "backfill_version": BACKFILL_VERSION,
        "coverage_policy_version": COVERAGE_POLICY_VERSION,
        "candidate_id": candidate_id,
        "validation_fingerprint": validation_fingerprint,
        "eligible_no_opportunity_losses": len(eligible),
        "trade_context_count": len(contexts),
        "reconstructed_count": sum(
            1
            for row in contexts
            if row["reconstruction_status"] == "reconstructed"
        ),
        "unavailable_count": unavailable_count,
        "invalid_count": invalid_count,
        "point_in_time_verified_count": sum(
            1
            for row in contexts
            if row["point_in_time_verified"]
        ),
        "lookahead_check_passed_count": sum(
            1
            for row in contexts
            if row["lookahead_check_passed"]
        ),
        "primary_entry_failure_counts": dict(
            sorted(primary_counts.items())
        ),
        "diagnostic_tag_counts": dict(
            sorted(tag_counts.items())
        ),
        "minimum_family_coverage": _metric(
            minimum_family_coverage
        ),
        "failure_family_coverage": coverage,
        "late_entry": {
            "status": "unsupported_in_backfill_v1",
            "reason": "requires_point_in_time_signal_history",
            "future_stage": "point_in_time_signal_replay",
        },
        "authority": {
            "execution_authority": False,
            "paper_mutation_allowed": False,
            "candidate_creation_allowed": False,
            "automatic_counterfactual_start_allowed": False,
            "promotion_allowed": False,
        },
        "next_stage": (
            "entry_failure_hypothesis_ranking"
            if any(
                row["hypothesis_eligible"]
                for row in coverage
            )
            else "insufficient_family_coverage"
        ),
    }
    return {
        "run": {
            "candidate_id": candidate_id,
            "validation_fingerprint": validation_fingerprint,
            "backfill_version": BACKFILL_VERSION,
            "analyzer_version": ANALYZER_VERSION,
            "feature_engine_version": FEATURE_ENGINE_VERSION,
            "market_structure_version": MARKET_STRUCTURE_VERSION,
            "source": SOURCE,
            "request_fingerprint": request_fingerprint,
            "input_fingerprint": input_fingerprint,
            "minimum_family_coverage": _metric(
                minimum_family_coverage
            ),
            "coverage_policy_version": COVERAGE_POLICY_VERSION,
        },
        "summary": summary,
        "trade_contexts": contexts,
        "failure_family_coverage": coverage,
    }
