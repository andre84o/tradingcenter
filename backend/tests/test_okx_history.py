"""P7: OKX history import for research (migration 111).

docs/multi-venue-inventory.md, "OKX-historik (P7)". Closed OKX candles and
published funding go to new tables; ``historical_candles`` (Kraken) is never
touched; Kraken research checkpoints stay byte-identical; the import is
dry-run by default and bounded to 31 days without the owner's decision.
"""
import asyncio
import os
import sys
from argparse import Namespace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from app.config import Settings
from app.services.market_data.okx_futures import OKXFuturesError
from app.services.market_data.okx_history import (
    HISTORY_PATHS,
    HistoryTarget,
    OKXHistoryClient,
    iter_pages_backwards,
    parse_funding_history,
    parse_history_candles,
)
from app.services.research_validation_checkpoint import (
    validation_checkpoint_fingerprint,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import import_okx_history as importer  # noqa: E402

D = Decimal
MIGRATION = Path("postgres/migrations/111_okx_history.sql")
T0 = datetime(2026, 9, 1, tzinfo=timezone.utc)
SPOT = HistoryTarget(
    market_type="SPOT", internal_symbol="BTC/USDC", instrument_id="BTC-USDC",
    price_kind="trade", price_currency="USDC", interval_minutes=60,
)
FUT = HistoryTarget(
    market_type="FUTURES", internal_symbol="BTC/USD:XPERP",
    instrument_id="BTC-USD_UM_XPERP-310404", price_kind="trade",
    price_currency="USD", interval_minutes=60,
)
MARK = HistoryTarget(
    market_type="FUTURES", internal_symbol="BTC/USD:XPERP",
    instrument_id="BTC-USD_UM_XPERP-310404", price_kind="mark",
    price_currency="USD", interval_minutes=60,
)


def ms(at: datetime) -> str:
    return str(int(at.timestamp() * 1000))


def trade_row(at, o="100", h="110", l="90", c="105", vol="2", ccy="0.2", quote="210", confirm="1"):
    return [ms(at), o, h, l, c, vol, ccy, quote, confirm]


def ok(rows):
    return {"code": "0", "msg": "", "data": rows}


# Migration ------------------------------------------------------------------------

def test_migration_111_adds_tables_and_leaves_kraken_history_alone():
    sql = MIGRATION.read_text()
    manifest = Path("postgres/migrations/manifest.txt").read_text().split()
    assert manifest.index("111_okx_history.sql") == manifest.index("110_futures_protective_exits.sql") + 1
    assert "create table if not exists public.venue_historical_candles" in sql
    assert "create table if not exists public.venue_funding_history" in sql
    lowered = sql.lower()
    for forbidden in ("alter table public.historical_candles", "update public.", "drop "):
        assert forbidden not in lowered


# Parsing --------------------------------------------------------------------------

def test_spot_trade_candles_keep_closed_bars_only():
    rows, skipped = parse_history_candles(SPOT, ok([
        trade_row(T0 + timedelta(hours=1)),
        trade_row(T0 + timedelta(hours=2), confirm="0"),  # unfinished
        trade_row(T0, h="99"),  # high below open/close
    ]))
    assert skipped == 2 and len(rows) == 1
    row = rows[0]
    assert row["open_time"] == T0 + timedelta(hours=1)
    assert row["volume_base"] == D("2") and row["volume_quote"] == D("210")
    assert row["volume_contracts"] is None
    assert row["price_currency"] == "USDC" and row["market_type"] == "SPOT"


def test_futures_trade_volume_is_contracts_and_base():
    rows, _ = parse_history_candles(FUT, ok([trade_row(T0)]))
    assert rows[0]["volume_contracts"] == D("2")
    assert rows[0]["volume_base"] == D("0.2")


def test_mark_candles_carry_no_volume():
    rows, _ = parse_history_candles(MARK, ok([[ms(T0), "100", "101", "99", "100", "1"]]))
    assert rows[0]["price_kind"] == "mark"
    assert rows[0]["volume_base"] is None and rows[0]["volume_contracts"] is None


def test_refused_or_malformed_pages_fail():
    with pytest.raises(OKXFuturesError):
        parse_history_candles(SPOT, {"code": "51001", "data": []})
    with pytest.raises(OKXFuturesError):
        parse_history_candles(SPOT, ok([["1", "2"]]))


def test_funding_rows_must_be_this_instrument_and_have_a_rate():
    row = {"instId": FUT.instrument_id, "fundingRate": "0.0001",
           "realizedRate": "0.00009", "fundingTime": ms(T0), "method": "current_period"}
    parsed = parse_funding_history(
        instrument_id=FUT.instrument_id, internal_symbol=FUT.internal_symbol, payload=ok([row]),
    )
    assert parsed[0]["funding_rate"] == D("0.0001")
    with pytest.raises(OKXFuturesError):
        parse_funding_history(
            instrument_id="OTHER", internal_symbol=FUT.internal_symbol, payload=ok([row]),
        )
    with pytest.raises(OKXFuturesError):
        parse_funding_history(
            instrument_id=FUT.instrument_id, internal_symbol=FUT.internal_symbol,
            payload=ok([{**row, "fundingRate": ""}]),
        )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"market_type": "SPOT", "price_kind": "mark", "internal_symbol": "BTC/USDC"},
        {"market_type": "SPOT", "internal_symbol": "BTC/USD:XPERP"},
        {"market_type": "FUTURES", "internal_symbol": "BTC/USD"},
        {"interval_minutes": 7},
    ],
)
def test_history_target_refuses_mixed_identities(kwargs):
    values = dict(
        market_type="SPOT", internal_symbol="BTC/USDC", instrument_id="BTC-USDC",
        price_kind="trade", price_currency="USDC", interval_minutes=60,
    )
    values.update(kwargs)
    with pytest.raises(ValueError):
        HistoryTarget(**values)


# Pagination -----------------------------------------------------------------------

def test_pages_walk_back_to_start_and_never_stall():
    hours = [T0 + timedelta(hours=h) for h in range(10)]

    async def fetch(after):
        older = [at for at in hours if int(at.timestamp() * 1000) < after]
        page = sorted(older, reverse=True)[:3]
        return [(at, at) for at in page]

    async def collect(start, end, fetch_fn):
        return [row async for page in iter_pages_backwards(start=start, end=end, fetch=fetch_fn) for row in page]

    got = asyncio.run(collect(hours[2], hours[9], fetch))
    assert sorted(got) == hours[2:9]

    async def stuck(after):
        return [(hours[9], hours[9])]

    with pytest.raises(OKXFuturesError):
        asyncio.run(collect(hours[0], hours[9], stuck))


def test_client_reads_only_allow_listed_public_paths():
    seen = []
    first, second = T0 + timedelta(hours=2), T0 + timedelta(hours=1)

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert request.url.path in HISTORY_PATHS
        assert "OK-ACCESS-KEY" not in request.headers
        after = int(request.url.params["after"])
        rows = [trade_row(at) for at in (first, second, T0) if int(ms(at)) < after][:2]
        return httpx.Response(200, json=ok(rows))

    async def noop(_):
        return None

    client = OKXHistoryClient(
        base_url="https://eea.okx.com", user_agent="test",
        transport=httpx.MockTransport(handler), sleep=noop,
    )

    async def collect():
        stats = {}
        rows = [row async for page in client.candles(SPOT, start=T0, end=T0 + timedelta(hours=3), stats=stats) for row in page]
        return rows, stats

    rows, stats = asyncio.run(collect())
    assert [row["open_time"] for row in rows] == [first, second, T0]
    assert stats["skipped"] == 0
    assert seen[0].url.params["bar"] == "1H" and seen[0].url.params["instId"] == "BTC-USDC"


# Import script --------------------------------------------------------------------

def args(**overrides):
    values = dict(
        symbol="BTC/USDC", kind="trade", interval=60,
        start="2026-09-01", end="2026-09-02", apply=False, long_range_approved=False,
    )
    values.update(overrides)
    return Namespace(**values)


class FakeClient:
    async def candles(self, target, *, start, end, stats):
        stats["skipped"] = 1
        yield [{"internal_symbol": target.internal_symbol}]

    async def funding(self, **_):
        yield [{"x": 1}]


class FakeRepository:
    def __init__(self):
        self.saved = []

    async def save_candles(self, rows):
        self.saved.extend(rows)
        return len(rows)

    async def save_funding(self, rows):
        self.saved.extend(rows)
        return len(rows)

    async def candle_coverage(self, **_):
        return {"candles": 1}


def test_dry_run_reads_and_writes_nothing():
    repository = FakeRepository()
    report = asyncio.run(importer.run(args(), settings=None, client=FakeClient(), repository=repository))
    assert report["read"] == 1 and report["inserted"] == 0
    assert report["skipped_unfinished_or_invalid"] == 1
    assert repository.saved == []


def test_apply_writes_and_reports_coverage():
    repository = FakeRepository()
    report = asyncio.run(importer.run(args(apply=True), settings=None, client=FakeClient(), repository=repository))
    assert report["inserted"] == 1 and report["coverage"] == {"candles": 1}


def test_long_ranges_need_the_owners_decision():
    with pytest.raises(SystemExit):
        asyncio.run(importer.run(
            args(start="2025-01-01", end="2026-01-01"),
            settings=None, client=FakeClient(), repository=FakeRepository(),
        ))
    importer.check_range(
        datetime(2025, 1, 1, tzinfo=timezone.utc),
        datetime(2026, 1, 1, tzinfo=timezone.utc),
        long_range_approved=True,
    )
    with pytest.raises(SystemExit):
        importer.check_range(
            datetime.now(timezone.utc), datetime.now(timezone.utc) + timedelta(days=2),
            long_range_approved=True,
        )


def test_spot_has_trade_candles_only_and_known_symbols():
    for kwargs in ({"kind": "mark"}, {"symbol": "DOGE/USDC"}):
        with pytest.raises(SystemExit):
            asyncio.run(importer.run(
                args(**kwargs), settings=None, client=FakeClient(), repository=FakeRepository(),
            ))


# Research checkpoints -------------------------------------------------------------

GOLDEN = {
    # Computed with the code before P7: Kraken checkpoints must stay identical.
    ("weighted", 240): "36a677f2b92fbce1a257285f23ef88f837837e0abfc21831b8378edc52455d01",
    ("weighted", 60): "5cb200002d45c339d3c5e20c3b7bec9762c653201b53edc23c76f24eb85e77cd",
    ("rule", 240): "b8b725b879dc4ac7ad73959909e6d99d0430610dc7902ab2a4b220f08b7d1d4c",
    ("rule", 60): "c341575ea9ab9282ee2d8d80444403ecc32f9cf0ea6bff7b21798f31923bf317",
}
CANDIDATES = {
    "weighted": {"id": "00000000-0000-0000-0000-0000000000c1", "lineage": "golden",
                 "strategy_type": "weighted_signal_v1",
                 "genome": {"strategy_type": "weighted_signal_v1", "min_confidence": 0.3}},
    "rule": {"id": "00000000-0000-0000-0000-0000000000c2", "lineage": "golden-rule",
             "strategy_type": "research_rule_spec_v1",
             "genome": {"strategy_type": "research_rule_spec_v1", "rule_spec": {"entry": "x"}}},
}


@pytest.mark.parametrize("name, interval", list(GOLDEN))
def test_kraken_checkpoints_are_byte_identical(name, interval):
    settings = Settings(_env_file=None)
    candidate = CANDIDATES[name]
    for source in (None, {"venue": "kraken", "market_type": "SPOT"}):
        assert validation_checkpoint_fingerprint(
            candidate=candidate, settings=settings, benchmark_interval=interval,
            history_source=source,
        ) == GOLDEN[(name, interval)]


def test_okx_history_never_matches_a_kraken_checkpoint():
    # OKX needs verified fees since P8b (an unset rate refuses).
    settings = Settings(
        _env_file=None,
        research_okx_spot_taker_fee_rate="0.001",
        paper_futures_taker_fee_rate="0.0005",
    )
    candidate = CANDIDATES["weighted"]
    fingerprints = {
        validation_checkpoint_fingerprint(candidate=candidate, settings=settings, history_source=source)
        for source in (
            None,
            {"venue": "okx", "market_type": "SPOT"},
            {"venue": "okx", "market_type": "FUTURES"},
            {"venue": "okx", "market_type": "FUTURES", "price_kind": "mark"},
        )
    }
    assert len(fingerprints) == 4
    with pytest.raises(ValueError):
        validation_checkpoint_fingerprint(
            candidate=candidate, settings=settings, history_source={"venue": "okx"},
        )


# PostgreSQL -----------------------------------------------------------------------

DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_postgres_history_is_idempotent_and_checked():
    from psycopg import AsyncConnection
    from psycopg.errors import CheckViolation

    from app.services.postgres_repositories import PostgresVenueHistoryRepository

    async def run():
        repository = PostgresVenueHistoryRepository(database_url=DATABASE_URL)
        tag = uuid4().hex[:8].upper()
        target = HistoryTarget(
            market_type="SPOT", internal_symbol="BTC/USDC", instrument_id=f"T{tag}-USDC",
            price_kind="trade", price_currency="USDC", interval_minutes=60,
        )
        rows, _ = parse_history_candles(target, ok([trade_row(T0), trade_row(T0 + timedelta(hours=1))]))
        async with await AsyncConnection.connect(DATABASE_URL) as conn:
            before = (await (await conn.execute("select count(*) from public.historical_candles")).fetchone())[0]
        assert await repository.save_candles(rows) == 2
        assert await repository.save_candles(rows) == 0  # idempotent
        funding = parse_funding_history(
            instrument_id=f"F{tag}", internal_symbol="BTC/USD:XPERP",
            payload=ok([{"instId": f"F{tag}", "fundingRate": "0.0001", "fundingTime": ms(T0)}]),
        )
        assert await repository.save_funding(funding) == 1
        assert await repository.save_funding(funding) == 0
        async with await AsyncConnection.connect(DATABASE_URL) as conn:
            after = (await (await conn.execute("select count(*) from public.historical_candles")).fetchone())[0]
            assert after == before  # Kraken history untouched
            with pytest.raises(CheckViolation):
                await conn.execute(
                    """
                    insert into public.venue_historical_candles (
                      venue, market_type, instrument_id, internal_symbol, price_kind,
                      price_currency, interval_minutes, open_time, open, high, low,
                      close, volume_base, source
                    ) values ('okx', 'FUTURES', %s, 'BTC/USD:XPERP', 'mark', 'USD',
                              60, %s, 1, 1, 1, 1, 5, 'test')
                    """,
                    (f"M{tag}", T0),
                )

    asyncio.run(run())
