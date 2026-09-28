import asyncio

import httpx

from scripts.migrate_supabase_to_postgres import (
    TABLES,
    _get_page,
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


def test_scan_source_count_avoids_exact_count_header() -> None:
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
            offset = int(params["offset"])
            if offset == 0:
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
    assert calls[0]["params"]["select"] == (
        "exchange,symbol,interval_minutes,open_time"
    )
