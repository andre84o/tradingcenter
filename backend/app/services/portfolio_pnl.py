"""Dashboard-only colony figures over a chosen period.

Measures the colony's PAPER result, loss, exposure and AI cost between two
dates from persisted rows only:

- equity and loss from the start-of-day baselines in ``colony_daily_risk``
  (the rows the daily loss guard reads) plus live equity when the period
  ends today;
- exposure by replaying the PAPER ``trades`` ledger (every fill is written
  there) into open quantity at entry cost;
- AI cost by summing ``ai_usage`` rows in the period.

Nothing here estimates or extrapolates. A missing source is reported as
unavailable with its reason. Purely descriptive: no Risk Guard, PAPER or
LIVE effect.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any

from app.services.clock import utc_now
from app.services.colony_repository import ColonyRepositoryError

PORTFOLIO_PNL_VERSION = "portfolio-period-pnl-v2"
MAX_PERIOD_DAYS = 366
ZERO = Decimal("0")
ONE_HUNDRED = Decimal("100")


class PortfolioPeriodError(ValueError):
    """The requested period is invalid."""


def validate_period(start_date: date, end_date: date) -> None:
    if end_date < start_date:
        raise PortfolioPeriodError("end must not be before start")
    if (end_date - start_date).days + 1 > MAX_PERIOD_DAYS:
        raise PortfolioPeriodError(
            f"period must cover at most {MAX_PERIOD_DAYS} days"
        )


def _d(value: Any, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal(default)


def _as_utc(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _serialize(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def _json_ready(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _json_ready(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_ready(item) for item in value]
    return _serialize(value)


def _unavailable(reason: str) -> dict[str, Any]:
    return {"available": False, "reason": reason[:300]}


# --------------------------------------------------------------------------
# Loss: worst day and max drawdown from the persisted equity series
# --------------------------------------------------------------------------


def summarize_loss(
    *,
    series: list[dict[str, Any]],
    max_daily_loss_pct: Decimal,
) -> dict[str, Any]:
    """Worst single day and peak-to-trough drawdown over equity points.

    ``series`` holds ``day_start`` points (one per persisted baseline) and
    optionally one trailing ``live`` point. A day's result is the next
    day-start minus its own; today's result is live minus today's start.
    Only consecutive days count as a day; a gap is reported, not bridged.
    """

    points = [p for p in series if p.get("equity_usd") is not None]
    if not points:
        return {
            "available": False,
            "reason": "no_equity_points",
            "max_daily_loss_pct": max_daily_loss_pct * ONE_HUNDRED,
        }

    worst: dict[str, Any] | None = None
    days_measured = 0
    gaps = 0
    for current, nxt in zip(points, points[1:]):
        if current["kind"] != "day_start":
            continue
        day = current["date"]
        if nxt["kind"] == "day_start" and nxt["date"] != day + timedelta(days=1):
            gaps += 1
            continue
        if nxt["kind"] == "live" and nxt["date"] != day:
            gaps += 1
            continue
        change = _d(nxt["equity_usd"]) - _d(current["equity_usd"])
        days_measured += 1
        if worst is None or change < worst["change_usd"]:
            start_equity = _d(current["equity_usd"])
            cap = start_equity * max_daily_loss_pct if max_daily_loss_pct > ZERO else ZERO
            loss = max(ZERO, -change)
            worst = {
                "date": day,
                "change_usd": change,
                "loss_usd": loss,
                "start_equity_usd": start_equity,
                "cap_usd": cap,
                "cap_utilization_pct": (loss / cap * ONE_HUNDRED) if cap > ZERO else None,
                "is_live": nxt["kind"] == "live",
            }

    peak = _d(points[0]["equity_usd"])
    peak_at = points[0]["date"]
    max_dd = ZERO
    max_dd_pct: Decimal | None = ZERO
    dd_peak_at = peak_at
    dd_trough_at = peak_at
    for point in points:
        equity = _d(point["equity_usd"])
        if equity > peak:
            peak = equity
            peak_at = point["date"]
        drawdown = peak - equity
        if drawdown > max_dd:
            max_dd = drawdown
            max_dd_pct = (drawdown / peak * ONE_HUNDRED) if peak > ZERO else None
            dd_peak_at = peak_at
            dd_trough_at = point["date"]

    return {
        "available": True,
        "days_measured": days_measured,
        "gaps": gaps,
        "max_daily_loss_pct": max_daily_loss_pct * ONE_HUNDRED,
        "worst_day": worst,
        "max_drawdown_usd": max_dd,
        "max_drawdown_pct": max_dd_pct,
        "max_drawdown_peak_at": dd_peak_at,
        "max_drawdown_trough_at": dd_trough_at,
    }


# --------------------------------------------------------------------------
# Exposure: replay the PAPER trades ledger into open notional at entry cost
# --------------------------------------------------------------------------


def replay_exposure(
    *,
    trades: list[dict[str, Any]],
    start_at: datetime,
    end_at: datetime,
) -> dict[str, Any]:
    """Peak open PAPER notional at entry cost inside ``[start_at, end_at]``.

    Every fill is replayed in time order per agent and symbol: a buy adds
    quantity at its fill price to the lot's average cost, a sell removes
    quantity at that average cost. Exposure after each fill is the sum of
    open quantity times average entry price. Fills before ``start_at`` seed
    the state so positions opened earlier count from the period start.
    """

    lots: dict[tuple[str, str], tuple[Decimal, Decimal]] = {}  # qty, avg cost
    total = ZERO
    peak = ZERO
    peak_at: datetime | None = None
    considered = 0
    in_period = 0
    first_fill_at: datetime | None = None

    ordered = sorted(
        (
            (ts, row)
            for row in trades
            if (ts := _as_utc(row.get("opened_at") or row.get("filled_at"))) is not None
        ),
        key=lambda item: item[0],
    )

    def note(ts: datetime) -> None:
        nonlocal peak, peak_at
        if ts < start_at or ts > end_at:
            return
        if total > peak or peak_at is None:
            peak = total
            peak_at = ts

    started = False
    for ts, row in ordered:
        if ts > end_at:
            break
        if not started and ts >= start_at:
            # exposure carried into the period counts from its first instant
            started = True
            if total > ZERO:
                peak, peak_at = total, start_at
        considered += 1
        first_fill_at = first_fill_at or ts
        key = (str(row.get("agent_id")), str(row.get("symbol")))
        side = str(row.get("side") or "").lower()
        qty = _d(row.get("quantity"))
        if qty <= ZERO:
            continue
        price = _d(row.get("average_price"), "0")
        if price <= ZERO and qty > ZERO:
            price = _d(row.get("gross_notional_usd")) / qty
        open_qty, avg_cost = lots.get(key, (ZERO, ZERO))
        total -= open_qty * avg_cost
        if side == "buy":
            new_qty = open_qty + qty
            avg_cost = (open_qty * avg_cost + qty * price) / new_qty if new_qty > ZERO else ZERO
            open_qty = new_qty
        elif side == "sell":
            open_qty = max(ZERO, open_qty - qty)
            if open_qty == ZERO:
                avg_cost = ZERO
        else:
            total += open_qty * avg_cost
            continue
        lots[key] = (open_qty, avg_cost)
        total += open_qty * avg_cost
        if ts >= start_at:
            in_period += 1
        note(ts)

    if not started and total > ZERO:
        peak, peak_at = total, start_at

    return {
        "available": True,
        "basis": "entry_cost",
        "peak_usd": peak,
        "peak_at": peak_at,
        "end_usd": total,
        "fills_considered": considered,
        "fills_in_period": in_period,
        "first_fill_at": first_fill_at,
        "open_lots_at_end": sum(1 for qty, _ in lots.values() if qty > ZERO),
    }


# --------------------------------------------------------------------------
# Period summary
# --------------------------------------------------------------------------


async def build_portfolio_period_pnl(
    *,
    colony: Any,
    start_date: date,
    end_date: date,
    now: datetime | None = None,
    max_daily_loss_pct: Decimal = ZERO,
    max_exposure_pct: Decimal = ZERO,
    exchange: str = "kraken",
) -> dict[str, Any]:
    """Colony equity change, loss, exposure and AI cost over a period.

    Start equity is the first persisted baseline on or after ``start_date``.
    End equity is the live colony net equity when ``end_date`` is today or
    later; otherwise the baseline of the day after ``end_date`` (the equity
    the colony closed that day with). Missing rows make the result
    ``insufficient_history`` instead of inventing a number.
    """

    validate_period(start_date, end_date)
    current_time = now or utc_now()
    today = current_time.date()
    requested_end = end_date
    end_date = min(end_date, today)
    if end_date < start_date:
        start_date = end_date

    end_is_live = end_date >= today
    start_at = datetime.combine(start_date, time.min, tzinfo=timezone.utc)
    end_at = (
        current_time
        if end_is_live
        else datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=timezone.utc)
    )

    rows = await colony.list_colony_daily_baselines(
        start_date=start_date,
        end_date=end_date + timedelta(days=1),
    )
    baselines = sorted(
        (row for row in rows if isinstance(row, dict)),
        key=lambda row: row["risk_date"],
    )

    series: list[dict[str, Any]] = [
        {
            "date": row["risk_date"],
            "equity_usd": row["starting_net_equity_usd"],
            "kind": "day_start",
        }
        for row in baselines
        if row["risk_date"] <= end_date
    ]

    start_row = next(
        (row for row in baselines if row["risk_date"] >= start_date),
        None,
    )

    end_equity: Decimal | None = None
    end_date_used: date | None = None
    live_equity: Decimal | None = None
    if end_is_live:
        live_equity = Decimal(
            str(await colony.get_colony_risk_net_equity(risk_date=today))
        )
        end_equity = live_equity
        end_date_used = today
        series.append(
            {"date": today, "equity_usd": live_equity, "kind": "live"}
        )
    else:
        close_row = next(
            (
                row
                for row in reversed(baselines)
                if row["risk_date"] <= end_date + timedelta(days=1)
                and (
                    start_row is None
                    or row["risk_date"] > start_row["risk_date"]
                )
            ),
            None,
        )
        if close_row is not None:
            end_equity = close_row["starting_net_equity_usd"]
            end_date_used = close_row["risk_date"] - timedelta(days=1)

    # --- loss -------------------------------------------------------------
    period_series = [
        p for p in series if start_row is None or p["date"] >= start_row["risk_date"]
    ]
    loss = summarize_loss(series=period_series, max_daily_loss_pct=max_daily_loss_pct)

    # --- exposure ---------------------------------------------------------
    try:
        trades = await colony.list_paper_trades_until(end_at=end_at)
        exposure = replay_exposure(trades=trades, start_at=start_at, end_at=end_at)
        if end_is_live:
            current = Decimal(
                str(await colony.get_colony_total_exposure_usd(exchange=exchange))
            )
            exposure["current_usd"] = current
            exposure["current_basis"] = "marked_to_latest_price"
            if live_equity is not None and max_exposure_pct > ZERO:
                exposure["limit_usd"] = live_equity * max_exposure_pct
        exposure["max_exposure_pct"] = max_exposure_pct * ONE_HUNDRED
    except ColonyRepositoryError as exc:
        exposure = _unavailable(f"trades ledger unavailable: {exc}")
    except AttributeError as exc:
        exposure = _unavailable(f"repository lacks trades listing: {exc}")

    # --- AI cost ----------------------------------------------------------
    try:
        cost = Decimal(
            str(await colony.get_ai_cost_usd_between(start_at=start_at, end_at=end_at))
        )
        ai_cost = {"available": True, "cost_usd": cost, "from": start_at, "to": end_at}
    except ColonyRepositoryError as exc:
        ai_cost = _unavailable(f"ai_usage unavailable: {exc}")
    except AttributeError as exc:
        ai_cost = _unavailable(f"repository lacks AI usage sum: {exc}")

    result: dict[str, Any] = {
        "version": PORTFOLIO_PNL_VERSION,
        "authority": {"observational_only": True, "risk_guard_effect": False},
        "requested": {"start": start_date, "end": requested_end},
        "used": {
            "start": start_row["risk_date"] if start_row else None,
            "end": end_date_used,
            "end_is_live": end_is_live,
        },
        "baseline_days": len(baselines),
        "series": series,
        "loss": loss,
        "exposure": exposure,
        "ai_cost": ai_cost,
        "generated_at": current_time,
    }

    if start_row is None or end_equity is None:
        result.update(
            {
                "status": "insufficient_history",
                "reason": (
                    "no_baseline_on_or_after_start"
                    if start_row is None
                    else "no_baseline_after_end"
                ),
                "start_equity_usd": (
                    start_row["starting_net_equity_usd"] if start_row else None
                ),
                "end_equity_usd": end_equity,
                "pnl_usd": None,
                "pnl_pct": None,
            }
        )
        return _json_ready(result)

    start_equity = start_row["starting_net_equity_usd"]
    pnl = end_equity - start_equity
    result.update(
        {
            "status": "ok",
            "reason": None,
            "start_equity_usd": start_equity,
            "end_equity_usd": end_equity,
            "pnl_usd": pnl,
            "pnl_pct": (
                pnl / start_equity * ONE_HUNDRED if start_equity > ZERO else None
            ),
        }
    )
    return _json_ready(result)
