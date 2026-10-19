"""Dashboard-only colony P&L over a chosen period.

Measures the change in colony PAPER net equity between two points using the
persisted start-of-day baselines in ``colony_daily_risk`` (the same rows the
daily loss guard reads) and, when the period ends today, the live colony
net equity. Purely descriptive: no Risk Guard, PAPER or LIVE effect.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from app.services.clock import utc_now

PORTFOLIO_PNL_VERSION = "portfolio-period-pnl-v1"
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


def _serialize(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


async def build_portfolio_period_pnl(
    *,
    colony: Any,
    start_date: date,
    end_date: date,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Colony equity change from the start of ``start_date`` to ``end_date``.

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
    if end_is_live:
        end_equity = Decimal(
            str(await colony.get_colony_risk_net_equity(risk_date=today))
        )
        end_date_used = today
        series.append(
            {"date": today, "equity_usd": end_equity, "kind": "live"}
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


def _json_ready(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _json_ready(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_ready(item) for item in value]
    return _serialize(value)
