import asyncio

import httpx

from scripts.migrate_supabase_to_postgres import (
    TABLES,
    _cursor_filter,
    _get_page,
    _page_params,
    _partition_page_params,
    _scan_source_count,
)


class FakeResponse:
    def __init__(self, status_code, rows):
        self.status_code = status_code
        self._rows = rows
        self.request = httpx.Request(
            "GET",
            "https://example.supabase.co/rest/v1/table",
        )

    def json(self):
        return self._rows

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                "error",
                request=self.request,
                response=httpx.Response(
                    self.status_code,
                    request=self.request,
                ),
            )


def test_get_page_retries_transient_server_error(monkeypatch) -> None:
    calls = []

    class FakeClient:
        async def get(self, url, *, headers, params):
            calls.append((url, dict(params)))
            if len(calls) == 1:
                return FakeResponse(500, [])
            return FakeResponse(200, [{"id": 1}])

    async def no_sleep(_delay):
        return None

    monkeypatch.setattr(
        "scripts.migrate_supabase_to_postgres.asyncio.sleep",
        no_sleep,
    )

    rows = asyncio.run(
        _get_page(
            FakeClient(),
            url="https://example.supabase.co/rest/v1/table",
            headers={"apikey": "secret"},
            params={"select": "id"},
        )
    )

    assert rows == [{"id": 1}]
    assert len(calls) == 2


def test_cursor_filter_builds_lexicographic_keyset_filter() -> None:
    value = _cursor_filter(
        ("exchange", "symbol", "interval_minutes", "open_time"),
        {
            "exchange": "kraken",
            "symbol": "BTC/USD",
            "interval_minutes": 15,
            "open_time": "2026-01-01T00:00:00+00:00",
        },
    )

    assert value == (
        '(exchange.gt."kraken",'
        'and(exchange.eq."kraken",symbol.gt."BTC/USD"),'
        'and(exchange.eq."kraken",symbol.eq."BTC/USD",'
        "interval_minutes.gt.15),"
        'and(exchange.eq."kraken",symbol.eq."BTC/USD",'
        'interval_minutes.eq.15,'
        'open_time.gt."2026-01-01T00:00:00+00:00"))'
    )


def test_page_params_never_use_offset() -> None:
    spec = next(
        item for item in TABLES
        if item.name == "historical_candles"
    )
    params = _page_params(
        spec=spec,
        select="*",
        page_size=1000,
        cursor={
            "exchange": "kraken",
            "symbol": "BTC/USD",
            "interval_minutes": 15,
            "open_time": "2026-01-01T00:00:00+00:00",
        },
    )

    assert "offset" not in params
    assert params["limit"] == "1000"
    assert params["order"] == (
        "exchange.asc,symbol.asc,interval_minutes.asc,open_time.asc"
    )
    assert params["or"].startswith("(exchange.gt.")


def test_partition_page_params_use_exact_market_and_time_cursor() -> None:
    spec = next(
        item for item in TABLES
        if item.name == "historical_candles"
    )
    params = _partition_page_params(
        spec=spec,
        partition=("kraken", "BTC/USD", 15),
        select="*",
        page_size=1000,
        cursor={
            "open_time": "2019-04-29T21:30:00+00:00",
        },
    )

    assert "offset" not in params
    assert "or" not in params
    assert params["order"] == "open_time.asc"
    assert params["exchange"] == "eq.kraken"
    assert params["symbol"] == "eq.BTC/USD"
    assert params["interval_minutes"] == "eq.15"
    assert params["open_time"] == (
        "gt.2019-04-29T21:30:00+00:00"
    )


def test_historical_candles_have_expected_partitions() -> None:
    spec = next(
        item for item in TABLES
        if item.name == "historical_candles"
    )

    assert spec.partition_columns == (
        "exchange",
        "symbol",
        "interval_minutes",
    )
    assert len(spec.partitions) == 12
    assert ("kraken", "BTC/USD", 15) in spec.partitions
    assert ("kraken", "ETH/USD", 1440) in spec.partitions


def test_historical_market_structure_uses_simple_partition_cursor() -> None:
    spec = next(
        item for item in TABLES
        if item.name == "historical_market_structure"
    )

    assert spec.partition_columns == (
        "exchange",
        "symbol",
        "interval_minutes",
        "market_structure_version",
        "history_candles",
    )
    assert len(spec.partitions) == 12
    assert (
        "kraken",
        "BTC/USD",
        15,
        "pivot-cluster-v1",
        120,
    ) in spec.partitions

    params = _partition_page_params(
        spec=spec,
        partition=(
            "kraken",
            "BTC/USD",
            15,
            "pivot-cluster-v1",
            120,
        ),
        select="*",
        page_size=1000,
        cursor={
            "source_candle_open_time": "2022-07-28T13:45:00+00:00",
        },
    )

    assert "offset" not in params
    assert "or" not in params
    assert params["order"] == "source_candle_open_time.asc"
    assert params["exchange"] == "eq.kraken"
    assert params["symbol"] == "eq.BTC/USD"
    assert params["interval_minutes"] == "eq.15"
    assert params["market_structure_version"] == "eq.pivot-cluster-v1"
    assert params["history_candles"] == "eq.120"
    assert params["source_candle_open_time"] == (
        "gt.2022-07-28T13:45:00+00:00"
    )


def test_scan_source_count_uses_partitioned_keyset_pagination() -> None:
    spec = next(
        item for item in TABLES
        if item.name == "historical_candles"
    )
    calls = []

    class FakeClient:
        async def get(self, url, *, headers, params):
            calls.append(
                {
                    "headers": dict(headers),
                    "params": dict(params),
                }
            )
            symbol = params["symbol"]
            interval = params["interval_minutes"]

            if symbol == "eq.BTC/USD" and interval == "eq.1":
                if "open_time" not in params:
                    return FakeResponse(
                        200,
                        [
                            {
                                "exchange": "kraken",
                                "symbol": "BTC/USD",
                                "interval_minutes": 1,
                                "open_time": "2026-01-01T00:00:00Z",
                            },
                            {
                                "exchange": "kraken",
                                "symbol": "BTC/USD",
                                "interval_minutes": 1,
                                "open_time": "2026-01-01T00:01:00Z",
                            },
                        ],
                    )
                return FakeResponse(
                    200,
                    [
                        {
                            "exchange": "kraken",
                            "symbol": "BTC/USD",
                            "interval_minutes": 1,
                            "open_time": "2026-01-01T00:02:00Z",
                        }
                    ],
                )

            return FakeResponse(200, [])

    count = asyncio.run(
        _scan_source_count(
            FakeClient(),
            "https://example.supabase.co/rest/v1",
            {"apikey": "secret"},
            spec,
            2,
        )
    )

    assert count == 3
    assert len(calls) == 13
    assert all("Prefer" not in call["headers"] for call in calls)
    assert all(
        "offset" not in call["params"]
        for call in calls
    )
    assert all(
        "or" not in call["params"]
        for call in calls
    )
    assert calls[0]["params"]["order"] == "open_time.asc"
