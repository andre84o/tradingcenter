"""S0b: continuous OKX candle archive into the P7 tables.

docs/self-improving-system-plan.md, "S0b. OKX-candlearkiv". The archive is
``import_okx_history.py --archive``: it resumes after the newest stored row,
reads closed candles only, never fills a gap, refuses a catch-up over 31 days
without the owner's decision, keeps going when one target fails, and touches
nothing but the P7 tables.
"""
import asyncio
import os
import sys
from argparse import Namespace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.services import okx_candle_archive as archive
from app.services.market_data.okx_futures import OKXFuturesError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import import_okx_history as importer  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 10, 27, 12, 33, 20, tzinfo=timezone.utc)
SPEC = SimpleNamespace(
    instrument_id="BTC-USD_UM_XPERP-310404",
    instrument_family="BTC-USD_UM",
    price_currency="USD",
)


# Windows --------------------------------------------------------------------------

def test_closed_end_floors_to_the_interval():
    assert archive.closed_end(NOW, 1) == datetime(2026, 10, 27, 12, 33, tzinfo=timezone.utc)
    assert archive.closed_end(NOW, 15) == datetime(2026, 10, 27, 12, 30, tzinfo=timezone.utc)
    assert archive.closed_end(NOW, 240) == datetime(2026, 10, 27, 12, 0, tzinfo=timezone.utc)
    assert archive.closed_end(NOW, 1440) == datetime(2026, 10, 27, tzinfo=timezone.utc)
    with pytest.raises(ValueError):
        archive.closed_end(NOW.replace(tzinfo=None), 1)


def test_window_resumes_after_the_newest_stored_candle():
    last = datetime(2026, 10, 27, 10, 0, tzinfo=timezone.utc)
    window = archive.candle_window(last_open_time=last, interval_minutes=60, now=NOW)
    assert window.status == archive.STATUS_FETCH
    assert window.start == last + timedelta(hours=1)
    assert window.end == datetime(2026, 10, 27, 12, 0, tzinfo=timezone.utc)


def test_window_is_up_to_date_when_nothing_closed_since():
    last = datetime(2026, 10, 27, 11, 0, tzinfo=timezone.utc)
    window = archive.candle_window(
        last_open_time=last, interval_minutes=60, now=NOW.replace(hour=11, minute=59),
    )
    assert window.status == archive.STATUS_UP_TO_DATE and window.start is None


def test_empty_target_bootstraps_two_days_only():
    window = archive.candle_window(last_open_time=None, interval_minutes=5, now=NOW)
    assert window.status == archive.STATUS_FETCH
    assert window.end - window.start == timedelta(days=archive.BOOTSTRAP_DAYS)


def test_long_catch_up_needs_the_owners_decision():
    last = NOW - timedelta(days=40)
    refused = archive.candle_window(last_open_time=last, interval_minutes=60, now=NOW)
    assert refused.status == archive.STATUS_NEEDS_APPROVAL and "long-range" in refused.reason
    allowed = archive.candle_window(
        last_open_time=last, interval_minutes=60, now=NOW, long_range_approved=True,
    )
    assert allowed.status == archive.STATUS_FETCH
    funding = archive.funding_window(last_funding_time=last, now=NOW)
    assert funding.status == archive.STATUS_NEEDS_APPROVAL


def test_funding_window_resumes_after_the_newest_rate():
    last = datetime(2026, 10, 27, 8, 0, tzinfo=timezone.utc)
    window = archive.funding_window(last_funding_time=last, now=NOW)
    assert window.status == archive.STATUS_FETCH
    assert window.start == last + timedelta(seconds=1) and window.end == NOW


# Targets --------------------------------------------------------------------------

def test_targets_cover_spot_trade_and_futures_trade_mark_index():
    spot = archive.spot_targets({"BTC/USDC": "BTC-USDC", "ETH/USDC": "ETH-USDC"})
    assert len(spot) == 2 * len(archive.INTERVALS)
    assert {t.price_kind for t in spot} == {"trade"}
    assert {t.price_currency for t in spot} == {"USDC"}
    futures = archive.futures_targets("BTC/USD:XPERP", SPEC)
    assert len(futures) == 3 * len(archive.INTERVALS)
    index = [t for t in futures if t.price_kind == "index"]
    assert {t.instrument_id for t in index} == {"BTC-USD"}
    assert {t.instrument_id for t in futures if t.price_kind != "index"} == {SPEC.instrument_id}
    assert {t.market_type for t in futures} == {"FUTURES"}


# One pass -------------------------------------------------------------------------

class FakeClient:
    def __init__(self, fail_kind=None):
        self.fail_kind = fail_kind
        self.candle_calls = []
        self.funding_calls = []

    async def candles(self, target, *, start, end, stats):
        self.candle_calls.append((target, start, end))
        if target.price_kind == self.fail_kind:
            raise OKXFuturesError("okx_code_51000", "refused")
        stats["skipped"] = 0
        yield [{"open_time": start}]

    async def funding(self, *, instrument_id, internal_symbol, start, end):
        self.funding_calls.append((instrument_id, internal_symbol, start, end))
        yield [{"funding_time": start}]


class FakeRepository:
    def __init__(self, last=None, last_funding=None):
        self.last = last or {}
        self.last_funding = last_funding
        self.candles = []
        self.funding = []

    async def candle_coverage(self, *, internal_symbol, price_kind, interval_minutes):
        return {"last_open_time": self.last.get((internal_symbol, price_kind, interval_minutes))}

    async def funding_coverage(self, *, internal_symbol):
        return {"last_funding_time": self.last_funding}

    async def save_candles(self, rows):
        self.candles.extend(rows)
        return len(rows)

    async def save_funding(self, rows):
        self.funding.extend(rows)
        return len(rows)


async def _resolve(symbol):
    if symbol == "ETH/USD:XPERP":
        raise OKXFuturesError("instrument_not_found", "no contract")
    return SPEC


def _run(client, repository, *, apply=True, symbols=("BTC/USD:XPERP",), **kwargs):
    return asyncio.run(archive.run_archive(
        spot_instruments={"BTC/USDC": "BTC-USDC", "ETH/USDC": "ETH-USDC"},
        futures_symbols=list(symbols),
        resolve_futures=_resolve,
        client=client, repository=repository, now=NOW, apply=apply, **kwargs,
    ))


def test_one_pass_reads_every_target_and_writes_on_apply():
    client, repository = FakeClient(), FakeRepository()
    report = _run(client, repository)
    targets = (2 + 3) * len(archive.INTERVALS)
    assert len(client.candle_calls) == targets and len(repository.candles) == targets
    assert len(client.funding_calls) == 1 and len(repository.funding) == 1
    assert report["ok"] is True and report["inserted"] == targets + 1
    assert report["archive_version"] == archive.ARCHIVE_VERSION


def test_dry_run_reads_and_writes_nothing():
    client, repository = FakeClient(), FakeRepository()
    report = _run(client, repository, apply=False)
    assert report["read"] > 0 and report["inserted"] == 0
    assert repository.candles == [] and repository.funding == []


def test_a_failing_target_or_contract_does_not_stop_the_others():
    client, repository = FakeClient(fail_kind="mark"), FakeRepository()
    report = _run(client, repository, symbols=("BTC/USD:XPERP", "ETH/USD:XPERP"))
    assert report["ok"] is False
    statuses = {(t["symbol"], t["kind"]): t["status"] for t in report["targets"]}
    assert statuses[("ETH/USD:XPERP", "futures_contract")] == archive.STATUS_ERROR
    assert statuses[("BTC/USD:XPERP", "mark")] == archive.STATUS_ERROR
    assert statuses[("BTC/USD:XPERP", "index")] == archive.STATUS_FETCH
    assert statuses[("BTC/USDC", "trade")] == archive.STATUS_FETCH
    assert len(repository.funding) == 1


def test_up_to_date_targets_make_no_request_and_long_gaps_wait_for_approval():
    last = {
        ("BTC/USDC", "trade", 1440): datetime(2026, 10, 26, tzinfo=timezone.utc),
        ("BTC/USDC", "trade", 60): NOW - timedelta(days=40),
    }
    client = FakeClient()
    report = _run(client, FakeRepository(last=last), symbols=())
    by_interval = {
        t["interval_minutes"]: t for t in report["targets"] if t["symbol"] == "BTC/USDC"
    }
    assert by_interval[1440]["status"] == archive.STATUS_UP_TO_DATE
    assert by_interval[60]["status"] == archive.STATUS_NEEDS_APPROVAL
    assert report["ok"] is False and "BTC/USDC:trade:60" in report["blocked"]
    called = {(t.internal_symbol, t.interval_minutes) for t, _, _ in client.candle_calls}
    assert ("BTC/USDC", 1440) not in called and ("BTC/USDC", 60) not in called


# Script ---------------------------------------------------------------------------

def _args(**overrides):
    values = dict(
        archive=True, symbol=None, kind=None, interval=None, start=None, end=None,
        apply=False, long_range_approved=False, backfill_days=None,
    )
    values.update(overrides)
    return Namespace(**values)


def test_script_archive_mode_uses_the_configured_contracts():
    settings = SimpleNamespace(okx_futures_symbol_list=["BTC/USD:XPERP"])
    report = asyncio.run(importer.archive(
        _args(apply=True), settings=settings, client=FakeClient(),
        repository=FakeRepository(), resolve_futures=_resolve, now=NOW,
    ))
    assert {t["symbol"] for t in report["targets"]} == {"BTC/USDC", "ETH/USDC", "BTC/USD:XPERP"}
    with pytest.raises(SystemExit):
        asyncio.run(importer.archive(
            _args(symbol="BTC/USDC"), settings=settings, client=FakeClient(),
            repository=FakeRepository(), resolve_futures=_resolve, now=NOW,
        ))


def test_owner_backfill_reaches_further_only_with_approval():
    settings = SimpleNamespace(okx_futures_symbol_list=[])

    def run(**overrides):
        return asyncio.run(importer.archive(
            _args(**overrides), settings=settings, client=FakeClient(),
            repository=FakeRepository(), resolve_futures=_resolve, now=NOW,
        ))

    refused = run(backfill_days=120)
    assert refused["bootstrap_days"] == 120 and refused["ok"] is False
    assert {t["status"] for t in refused["targets"]} == {archive.STATUS_NEEDS_APPROVAL}
    approved = run(backfill_days=120, long_range_approved=True, apply=True)
    assert approved["ok"] is True
    assert {t["start"] for t in approved["targets"] if t["interval_minutes"] == 1440} == {
        (archive.closed_end(NOW, 1440) - timedelta(days=120)).isoformat()
    }
    assert run()["bootstrap_days"] == archive.BOOTSTRAP_DAYS
    with pytest.raises(SystemExit):
        run(backfill_days=0)


def test_backfill_rereads_stored_targets_so_order_with_the_timer_does_not_matter():
    stored = {("BTC/USDC", "trade", 60): NOW - timedelta(hours=2)}
    client = FakeClient()
    report = asyncio.run(archive.run_archive(
        spot_instruments={"BTC/USDC": "BTC-USDC", "ETH/USDC": "ETH-USDC"},
        futures_symbols=[], resolve_futures=_resolve, client=client,
        repository=FakeRepository(last=stored), now=NOW, apply=True,
        long_range_approved=True, backfill_days=90,
    ))
    target = next(t for t in report["targets"] if (t["symbol"], t["interval_minutes"]) == ("BTC/USDC", 60))
    assert report["backfill"] is True and target["status"] == archive.STATUS_FETCH
    assert target["start"] == (archive.closed_end(NOW, 60) - timedelta(days=90)).isoformat()
    with pytest.raises(SystemExit):
        asyncio.run(importer.run(
            _args(archive=False, symbol="BTC/USDC", kind="trade", interval=60,
                  start="2026-10-01", end="2026-10-02", backfill_days=5),
            settings=None, client=FakeClient(), repository=FakeRepository(),
        ))


def test_script_single_import_still_needs_its_arguments():
    parsed = importer.parser().parse_args(["--archive"])
    assert parsed.archive is True and parsed.symbol is None
    with pytest.raises(SystemExit):
        asyncio.run(importer.run(
            _args(archive=False), settings=None, client=FakeClient(), repository=FakeRepository(),
        ))


# Deployment -----------------------------------------------------------------------

def test_units_run_the_archive_every_15_minutes_and_bootstrap_never_enables_it():
    service = (ROOT / "deploy/systemd/tradingcenter-okx-candle-archive.service").read_text()
    timer = (ROOT / "deploy/systemd/tradingcenter-okx-candle-archive.timer").read_text()
    assert "Type=oneshot" in service
    assert "scripts/import_okx_history.py --archive --apply" in service
    assert "--long-range-approved" not in service.split("ExecStart=", 1)[1].splitlines()[0]
    assert "OnCalendar=*-*-* *:02/15:00" in timer and "Persistent=true" in timer
    bootstrap = (ROOT / "deploy/bootstrap-vps.sh").read_text()
    assert "tradingcenter-okx-candle-archive.timer" in bootstrap
    assert "enabled_services+=(tradingcenter-okx-candle-archive" not in bootstrap
    setup = (ROOT / "deploy/setup-okx-candle-archive.sh").read_text()
    assert 'ROOT="/opt/tradingcenter/releases/$SHA"' in setup
    assert "/opt/tradingcenter/app/deploy" not in setup
    assert 'systemctl enable --now "$UNIT.timer"' in setup
    assert "--archive --apply" in setup and "--long-range-approved" not in setup.split("CONF", 2)[1]
    for forbidden in ("apply-postgres-migrations", ".env", "tc-env-set", "agent_trading_permissions"):
        assert forbidden not in setup.split("set -euo pipefail", 1)[1], forbidden


def test_archive_module_has_no_sql_and_no_trading_imports():
    """It writes only through the P7 repository methods it is given."""
    import ast

    source = Path(archive.__file__).read_text()
    lowered = source.lower()
    for forbidden in ("insert into", "update public", "delete from", "historical_candles ("):
        assert forbidden not in lowered, forbidden
    imported = {
        node.module for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.ImportFrom) and node.module
    }
    assert imported == {
        "__future__", "dataclasses", "datetime", "typing",
        "app.services.market_data.okx_futures", "app.services.market_data.okx_history",
    }


# PostgreSQL -----------------------------------------------------------------------

DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_postgres_funding_coverage_and_resume():
    from app.services.postgres_repositories import PostgresVenueHistoryRepository

    repository = PostgresVenueHistoryRepository(database_url=DATABASE_URL)
    symbol = f"T{uuid4().hex[:6].upper()}/USD:XPERP"
    first = datetime(2026, 10, 26, 0, tzinfo=timezone.utc)
    rows = [
        {"venue": "okx", "instrument_id": f"{symbol}-X", "internal_symbol": symbol,
         "funding_time": first + timedelta(hours=8 * i), "funding_rate": "0.0001",
         "realized_rate": None, "method": None, "source": "test"}
        for i in range(3)
    ]

    async def scenario():
        empty = await repository.funding_coverage(internal_symbol=symbol)
        inserted = await repository.save_funding(rows)
        again = await repository.save_funding(rows)
        coverage = await repository.funding_coverage(internal_symbol=symbol)
        return empty, inserted, again, coverage

    empty, inserted, again, coverage = asyncio.run(scenario())
    assert empty["rates"] == 0 and empty["last_funding_time"] is None
    assert inserted == 3 and again == 0
    assert coverage["rates"] == 3
    assert coverage["last_funding_time"] == first + timedelta(hours=16)
    window = archive.funding_window(
        last_funding_time=coverage["last_funding_time"], now=first + timedelta(days=1),
    )
    assert window.start == first + timedelta(hours=16, seconds=1)


def _fake_okx(floor: datetime, now: datetime):
    """A public OKX that serves closed candles from ``floor`` and leaves the
    candle forming at ``now`` unconfirmed, plus 8-hourly funding."""
    import httpx

    from app.services.market_data.okx import BARS

    minutes_for = {bar: minutes for minutes, bar in BARS.items()}

    def handler(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        after = datetime.fromtimestamp(int(params["after"]) / 1000, tz=timezone.utc)
        if request.url.path == "/api/v5/public/funding-rate-history":
            times, at = [], floor
            while at < min(after, now):
                times.append(at)
                at += timedelta(hours=8)
            rows = [
                {"instId": params["instId"], "fundingTime": str(int(t.timestamp() * 1000)),
                 "fundingRate": "0.0001", "realizedRate": "0.0001", "method": "current_period"}
                for t in sorted(times, reverse=True)[:100]
            ]
            return httpx.Response(200, json={"code": "0", "msg": "", "data": rows})
        step = timedelta(minutes=minutes_for[params["bar"]])
        forming = archive.closed_end(now, minutes_for[params["bar"]])
        rows, at = [], forming
        while at >= floor and len(rows) < 100:
            if at < after:
                ts = str(int(at.timestamp() * 1000))
                confirm = "0" if at == forming else "1"
                if request.url.path == "/api/v5/market/history-candles":
                    rows.append([ts, "100", "110", "90", "105", "2", "0.2", "210", confirm])
                else:
                    rows.append([ts, "100", "110", "90", "105", confirm])
            at -= step
        return httpx.Response(200, json={"code": "0", "msg": "", "data": rows})

    return httpx.MockTransport(handler)


@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_postgres_archive_end_to_end_resumes_without_duplicates():
    """Real OKX history client (simulated OKX) and real P7 repository: the
    first run bootstraps two days, the next stores only the new candles."""
    from app.services.market_data.okx_history import OKXHistoryClient
    from app.services.postgres_repositories import PostgresVenueHistoryRepository

    repository = PostgresVenueHistoryRepository(database_url=DATABASE_URL)
    tag = uuid4().hex[:6].upper()
    spot = {f"T{tag}/USDC": f"T{tag}-USDC"}
    futures_symbol = f"T{tag}/USD:XPERP"
    spec = SimpleNamespace(
        instrument_id=f"T{tag}-USD_UM_XPERP", instrument_family=f"T{tag}-USD_UM",
        price_currency="USD",
    )

    async def resolve(_symbol):
        return spec

    async def no_sleep(_):
        return None

    async def one_pass(now):
        client = OKXHistoryClient(
            base_url="https://eea.okx.com", user_agent="test",
            transport=_fake_okx(NOW - timedelta(days=5), now), sleep=no_sleep,
        )
        return await archive.run_archive(
            spot_instruments=spot, futures_symbols=[futures_symbol],
            resolve_futures=resolve, client=client, repository=repository,
            now=now, apply=True, intervals=(60, 1440), spot_symbols=list(spot),
        )

    first = asyncio.run(one_pass(NOW))
    second = asyncio.run(one_pass(NOW + timedelta(hours=1)))
    again = asyncio.run(one_pass(NOW + timedelta(hours=1)))

    assert first["ok"] and second["ok"] and again["ok"]
    by = {(t["symbol"], t["kind"], t["interval_minutes"]): t for t in first["targets"]}
    # 2 days of closed 60m candles up to 12:00 (the 12:00 candle is forming).
    assert by[(f"T{tag}/USDC", "trade", 60)]["inserted"] == 48
    assert by[(futures_symbol, "mark", 60)]["inserted"] == 48
    assert by[(futures_symbol, "index", 1440)]["inserted"] == 2
    later = {(t["symbol"], t["kind"], t["interval_minutes"]): t for t in second["targets"]}
    assert later[(f"T{tag}/USDC", "trade", 60)]["inserted"] == 1
    assert later[(futures_symbol, "index", 1440)]["status"] == archive.STATUS_UP_TO_DATE
    assert again["inserted"] == 0
    # 8-hourly rates from 12:33:20: six in the first two days, then the one
    # published at 12:33:20 on the last day, which the next run picks up.
    assert first["funding"][0]["inserted"] == 6 and second["funding"][0]["inserted"] == 1
    assert again["funding"][0]["inserted"] == 0

    coverage = asyncio.run(repository.candle_coverage(
        internal_symbol=futures_symbol, price_kind="index", interval_minutes=60,
    ))
    assert coverage["candles"] == 49
    assert coverage["last_open_time"] == datetime(2026, 10, 27, 12, tzinfo=timezone.utc)
    rows = asyncio.run(repository.get_candles_between(
        internal_symbol=futures_symbol, price_kind="index", interval_minutes=60,
        start=NOW - timedelta(days=3), end=NOW + timedelta(days=1),
    ))
    assert {row["instrument_id"] for row in rows} == {f"T{tag}-USD"}
