import asyncio

import httpx

from scripts.migrate_supabase_to_postgres import (
    TABLES,
    _cursor_filter,
    _get_page,
    _page_params,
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


def test_scan_source_count_uses_keyset_pagination() -> None:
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
            if "or" not in params:
                return FakeResponse(
                    200,
                    [
                        {
                            "exchange": "kraken",
                            "symbol": "BTC/USD",
                            "interval_minutes": 5,
                            "open_time": f"2026-01-01T00:{i:02d}:00Z",
                        }
                        for i in range(2)
                    ],
                )
            return FakeResponse(
                200,
                [
                    {
                        "exchange": "kraken",
                        "symbol": "BTC/USD",
                        "interval_minutes": 5,
                        "open_time": "2026-01-01T00:02:00Z",
                    }
                ],
            )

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
    assert len(calls) == 2
    assert all("Prefer" not in call["headers"] for call in calls)
    assert all(
        "offset" not in call["params"]
        for call in calls
    )
    assert calls[0]["params"]["select"] == (
        "exchange,symbol,interval_minutes,open_time"
    )
    assert "or" in calls[1]["params"]
