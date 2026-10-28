"""Two S7 option A findings (2026-10-28): stored OKX times are read in UTC,
and the script reports a two-sided candidate instead of crashing.

The VPS session's time zone is local: aware times that share one zone
subtract and step by wall clock, so funding 8 hours apart across the DST
change of 2026-10-25 read 7 hours (``funding_interval_inconsistent``).
"""
import asyncio
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.services.futures_research_validation import _funding_interval_minutes
from tests.test_futures_research_validation import args, run_script
from tests.test_futures_two_sided import two_sided

DATABASE_URL = os.getenv("TEST_DATABASE_URL")
HOUR = timedelta(hours=1)


def _local_session_url(url):
    from psycopg.conninfo import make_conninfo

    return make_conninfo(url, options="-c timezone=Europe/Stockholm")


@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_funding_across_a_dst_change_reads_in_utc_and_evenly_spaced():
    from app.services.postgres_repositories import PostgresVenueHistoryRepository

    repo = PostgresVenueHistoryRepository(database_url=_local_session_url(DATABASE_URL))
    symbol = "DST/USD:XPERP"
    first = datetime(2026, 10, 24, 16, tzinfo=timezone.utc)  # DST ends 2026-10-25 01:00Z

    async def go():
        await repo.save_funding([{
            "venue": "okx", "instrument_id": "DST-USD_UM_XPERP", "internal_symbol": symbol,
            "funding_time": first + 8 * HOUR * i, "funding_rate": Decimal("0.0001"),
            "realized_rate": None, "method": None, "source": "pytest"} for i in range(6)])
        await repo.save_candles([{
            "venue": "okx", "market_type": "FUTURES", "instrument_id": "DST-USD_UM_XPERP",
            "internal_symbol": symbol, "price_kind": "trade", "price_currency": "USD",
            "interval_minutes": 240, "open_time": first + 4 * HOUR * i, "open": Decimal("1"),
            "high": Decimal("2"), "low": Decimal("1"), "close": Decimal("2"),
            "volume_base": Decimal("1"), "volume_quote": None, "volume_contracts": None,
            "source": "pytest"} for i in range(8)])
        funding = await repo.get_funding_between(
            internal_symbol=symbol, start=first, end=first + 48 * HOUR)
        candles = await repo.get_candles_between(
            internal_symbol=symbol, price_kind="trade", interval_minutes=240,
            start=first, end=first + 48 * HOUR)
        return funding, candles

    funding, candles = asyncio.run(go())
    times = [row["funding_time"] for row in funding]
    assert times == [first + 8 * HOUR * i for i in range(6)]
    assert all(at.utcoffset() == timedelta(0) for at in times)
    assert _funding_interval_minutes({at: Decimal("0.0001") for at in times}) == 480
    opens = [row["open_time"] for row in candles]
    assert [later - earlier for earlier, later in zip(opens, opens[1:])] == [4 * HOUR] * 7


def test_the_script_reports_a_two_sided_candidate_instead_of_crashing(monkeypatch):
    import tests.test_futures_research_validation as base

    class Research:
        async def get_strategy_candidate(self, *, candidate_id):
            return two_sided()

    monkeypatch.setattr(base, "Research", Research)
    report = run_script(args())
    assert report["direction"] == "both" and "refused" not in report
