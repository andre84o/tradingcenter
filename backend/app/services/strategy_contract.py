"""The strategy contract: what a validated strategy promised (S4).

docs/self-improving-system-plan.md, S4 ("Kontraktet"), and
docs/architecture.md, "Strategy contract and the Shadow ledger gate". When a
strategy is validated, its expectation is frozen from the validation's own
walk-forward windows: how often it trades, what a window returned and how
deep a window fell. PAPER Shadow's gate (S4 step B) and the PAPER probation
(S4 step C) measure the strategy against this promise, never against a
number chosen afterwards.

Pure: the input is the immutable ``candidate_validation_summary`` frozen in
the strategy version's provenance; the output is stored append-only in
``strategy_contracts`` (migration 121). Missing evidence gives no contract
(fail closed), never a guessed one.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Mapping

CONTRACT_VERSION = "strategy-contract-v1"
ZERO = Decimal("0")


def _d(value: Any) -> Decimal | None:
    try:
        if value is None:
            return None
        return Decimal(str(value))
    except Exception:
        return None


def _when(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _metric(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.00000001")))


def build_strategy_contract(
    validation_summary: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    """The contract of one validation, or None without window evidence.

    Per symbol: the test days of its walk-forward windows (from each
    window's ``test_start``/``test_end``), its trades and window returns.
    ``expected_trades_per_day`` is the sum over symbols (a Shadow side or
    PAPER agent trades all of them); returns and drawdowns are per window.
    A symbol whose windows carry no dates is skipped, and no symbol with
    dated windows gives None.
    """
    per_symbol = (validation_summary or {}).get("per_symbol")
    if not isinstance(per_symbol, Mapping):
        return None
    symbols: dict[str, Any] = {}
    window_returns: list[Decimal] = []
    window_drawdowns: list[Decimal] = []
    trades_per_day = ZERO
    for symbol, payload in sorted(per_symbol.items()):
        walk_forward = (payload or {}).get("walk_forward") if isinstance(payload, Mapping) else None
        if not isinstance(walk_forward, Mapping):
            continue
        days = ZERO
        trades = 0
        returns: list[Decimal] = []
        for window in walk_forward.get("windows") or []:
            if not isinstance(window, Mapping):
                continue
            bounds = window.get("window") if isinstance(window.get("window"), Mapping) else {}
            start = _when(bounds.get("test_start"))
            end = _when(bounds.get("test_end"))
            if start is None or end is None or end <= start:
                continue
            strategy = window.get("strategy") if isinstance(window.get("strategy"), Mapping) else {}
            days += Decimal((end - start).total_seconds()) / Decimal("86400")
            trades += int(strategy.get("trade_count") or 0)
            window_return = _d(strategy.get("return_pct"))
            if window_return is not None:
                returns.append(window_return)
            drawdown = _d(strategy.get("max_drawdown_pct"))
            if drawdown is not None:
                window_drawdowns.append(abs(drawdown))
        if days <= ZERO:
            continue
        rate = Decimal(trades) / days
        trades_per_day += rate
        window_returns.extend(returns)
        symbols[str(symbol)] = {
            "test_days": _metric(days),
            "trades": trades,
            "trades_per_day": _metric(rate),
            "windows": len(returns),
            "mean_window_return_pct": (
                _metric(sum(returns) / Decimal(len(returns))) if returns else None
            ),
        }
    if not symbols:
        return None
    return {
        "contract_version": CONTRACT_VERSION,
        "expected_trades_per_day": _metric(trades_per_day),
        "expected_trades_per_30_days": _metric(trades_per_day * Decimal("30")),
        "mean_window_return_pct": (
            _metric(sum(window_returns) / Decimal(len(window_returns)))
            if window_returns
            else None
        ),
        "worst_window_return_pct": (
            _metric(min(window_returns)) if window_returns else None
        ),
        "max_window_drawdown_pct": (
            _metric(max(window_drawdowns)) if window_drawdowns else None
        ),
        "per_symbol": symbols,
        "source": "strategy_versions.provenance.candidate_validation_summary",
        "validation_version": (validation_summary or {}).get("validation_version"),
    }


def source_fingerprint(validation_summary: Mapping[str, Any]) -> str:
    import hashlib
    import json

    encoded = json.dumps(
        validation_summary, sort_keys=True, separators=(",", ":"), default=str
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


async def ensure_strategy_contract(cur: Any, strategy_version_id: Any) -> dict[str, Any] | None:
    """The frozen contract of a strategy version (migration 121), written
    on first use from its immutable validation summary; None when the
    version has no window evidence. Runs on the caller's cursor (dict rows)."""
    from psycopg.types.json import Jsonb

    await cur.execute(
        "select contract from public.strategy_contracts where strategy_version_id = %s",
        (strategy_version_id,),
    )
    row = await cur.fetchone()
    if row is not None:
        return dict(row["contract"])
    await cur.execute(
        "select provenance, source_candidate_id from public.strategy_versions where id = %s",
        (strategy_version_id,),
    )
    version = await cur.fetchone()
    provenance = (version or {}).get("provenance") or {}
    summary = provenance.get("candidate_validation_summary")
    source = "strategy_versions.provenance.candidate_validation_summary"
    if not isinstance(summary, dict) and (version or {}).get("source_candidate_id"):
        # An operator- or system-assigned version (migration 114) points at
        # its validated candidate; its summary is frozen here on first use.
        await cur.execute(
            """
            select validation_summary from public.strategy_candidates
             where id = %s and status in ('validated', 'challenger', 'promoted')
            """,
            (version["source_candidate_id"],),
        )
        candidate = await cur.fetchone()
        summary = (candidate or {}).get("validation_summary")
        source = "strategy_candidates.validation_summary"
    if not isinstance(summary, dict):
        return None
    contract = build_strategy_contract(summary)
    if contract is None:
        return None
    contract = {
        **contract,
        "strategy_version_id": str(strategy_version_id),
        "source": source,
    }
    await cur.execute(
        """
        insert into public.strategy_contracts (
          strategy_version_id, contract_version, expected_trades_per_day,
          mean_window_return_pct, worst_window_return_pct,
          max_window_drawdown_pct, contract, source_fingerprint
        )
        values (%s, %s, %s, %s, %s, %s, %s, %s)
        on conflict (strategy_version_id) do nothing
        returning contract
        """,
        (
            strategy_version_id,
            contract["contract_version"],
            contract["expected_trades_per_day"],
            contract["mean_window_return_pct"],
            contract["worst_window_return_pct"],
            contract["max_window_drawdown_pct"],
            Jsonb(contract),
            source_fingerprint(summary),
        ),
    )
    inserted = await cur.fetchone()
    if inserted is not None:
        return dict(inserted["contract"])
    await cur.execute(
        "select contract from public.strategy_contracts where strategy_version_id = %s",
        (strategy_version_id,),
    )
    row = await cur.fetchone()
    return dict(row["contract"]) if row is not None else None
