import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.services.historical_data import (
    HistoricalDataError,
    SupabaseHistoricalDataRepository,
    iter_kraken_ohlcvt_rows,
    parse_kraken_ohlcvt_row,
)


def test_parse_kraken_ohlcvt_row() -> None:
    candle = parse_kraken_ohlcvt_row(
        [
            "1767225600",
            "100",
            "110",
            "90",
            "105",
            "12.5",
            "123",
        ],
        exchange="kraken",
        symbol="BTC/USD",
        interval_minutes=1,
    )

    assert candle["symbol"] == "BTC/USD"
    assert candle["interval_minutes"] == 1
    assert candle["trade_count"] == 123
    assert candle["volume_base"] == "12.5"
    assert candle["source"] == "kraken_ohlcvt_csv"
    assert candle["open_time"] == datetime.fromtimestamp(
        1767225600,
        tz=timezone.utc,
    ).isoformat()


def test_parse_kraken_ohlcvt_rejects_bad_prices() -> None:
    with pytest.raises(HistoricalDataError):
        parse_kraken_ohlcvt_row(
            [
                "1767225600",
                "0",
                "110",
                "90",
                "105",
                "12.5",
                "123",
            ],
            exchange="kraken",
            symbol="BTC/USD",
            interval_minutes=1,
        )



def test_iter_kraken_ohlcvt_rows_filters_window() -> None:
    rows = [
        [
            "1774915140",
            "100",
            "101",
            "99",
            "100",
            "1",
            "10",
        ],
        [
            "1774915200",
            "101",
            "102",
            "100",
            "101",
            "1",
            "11",
        ],
        [
            "1774915260",
            "102",
            "103",
            "101",
            "102",
            "1",
            "12",
        ],
    ]

    start = datetime(
        2026,
        3,
        31,
        0,
        0,
        tzinfo=timezone.utc,
    )
    end = datetime(
        2026,
        3,
        31,
        0,
        1,
        tzinfo=timezone.utc,
    )
    candles = list(
        iter_kraken_ohlcvt_rows(
            rows,
            exchange="kraken",
            symbol="BTC/USD",
            interval_minutes=1,
            start=start,
            end=end,
        )
    )

    assert len(candles) == 1
    assert candles[0]["open_time"] == start.isoformat()


def test_iter_kraken_ohlcvt_rows_rejects_bad_window() -> None:
    point = datetime(
        2026,
        3,
        31,
        tzinfo=timezone.utc,
    )

    with pytest.raises(
        HistoricalDataError,
        match="end must be after start",
    ):
        list(
            iter_kraken_ohlcvt_rows(
                [],
                exchange="kraken",
                symbol="BTC/USD",
                interval_minutes=1,
                start=point,
                end=point,
            )
        )



def test_macro_history_import_targets_q1_q2_and_4h_1d() -> None:
    from scripts.import_kraken_macro_history import (
        ARCHIVE_SPECS,
        TARGET_FILES,
        _parse_quarters,
    )

    assert _parse_quarters("2026q1,2026Q2,2026Q1") == [
        "2026Q1",
        "2026Q2",
    ]
    assert set(ARCHIVE_SPECS) == {"2026Q1", "2026Q2"}
    assert {
        (symbol, interval, filename)
        for symbol, interval, filename in TARGET_FILES
    } == {
        ("BTC/USD", 240, "XBTUSD_240.csv"),
        ("BTC/USD", 1440, "XBTUSD_1440.csv"),
        ("ETH/USD", 240, "ETHUSD_240.csv"),
        ("ETH/USD", 1440, "ETHUSD_1440.csv"),
    }


def test_full_history_import_defaults_target_structure_timeframes() -> None:
    from scripts.import_kraken_full_history import (
        DEFAULT_INTERVALS,
        DEFAULT_START,
        DEFAULT_SYMBOLS,
        FULL_ARCHIVE_PART_URLS,
        FULL_ARCHIVE_SHA256,
        target_basename,
    )

    assert DEFAULT_SYMBOLS == ("BTC/USD", "ETH/USD")
    assert DEFAULT_INTERVALS == (5, 15, 60, 240, 1440)
    assert DEFAULT_START.isoformat().startswith("2019-01-01")
    assert len(FULL_ARCHIVE_PART_URLS) == 5
    assert len(FULL_ARCHIVE_SHA256) == 64
    assert target_basename(
        symbol="BTC/USD",
        interval_minutes=240,
    ) == "XBTUSD_240.csv"
    assert target_basename(
        symbol="ETH/USD",
        interval_minutes=15,
    ) == "ETHUSD_15.csv"


def test_full_history_import_parsers_reject_unknown_values() -> None:
    from scripts.import_kraken_full_history import (
        _parse_csv_list,
        _parse_intervals,
    )

    assert _parse_intervals("5,15,5,60") == [
        5,
        15,
        60,
    ]
    assert _parse_csv_list(
        "btc/usd,ETH/USD,BTC/USD",
        allowed=("BTC/USD", "ETH/USD"),
    ) == ["BTC/USD", "ETH/USD"]

    with pytest.raises(ValueError):
        _parse_intervals("5,7")
    with pytest.raises(ValueError):
        _parse_csv_list(
            "SOL/USD",
            allowed=("BTC/USD", "ETH/USD"),
        )

def test_historical_structure_precompute_defaults() -> None:
    from scripts.precompute_historical_market_structure import (
        DEFAULT_HISTORY_CANDLES,
        DEFAULT_INTERVALS,
        DEFAULT_START,
        DEFAULT_SYMBOLS,
        _parse_intervals,
        _parse_symbols,
    )

    assert DEFAULT_SYMBOLS == ("BTC/USD", "ETH/USD")
    assert DEFAULT_INTERVALS == (15, 60, 240, 1440)
    assert DEFAULT_HISTORY_CANDLES == 120
    assert DEFAULT_START.isoformat().startswith("2019-01-01")
    assert _parse_intervals("15,60,15") == [15, 60]
    assert _parse_symbols(
        "btc/usd,ETH/USD,BTC/USD"
    ) == ["BTC/USD", "ETH/USD"]




def test_market_structure_range_reader_filters_version_and_paginates(
    monkeypatch,
) -> None:
    calls = []

    class FakeResponse:
        status_code = 200
        text = ""

        def __init__(self, rows):
            self._rows = rows

        def json(self):
            return self._rows

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(
            self,
            exc_type,
            exc,
            traceback,
        ):
            return False

        async def get(
            self,
            url,
            *,
            headers,
            params,
        ):
            calls.append(
                {
                    "url": url,
                    "headers": headers,
                    "params": dict(params),
                }
            )
            if params["offset"] == "0":
                return FakeResponse(
                    [
                        {
                            "source_candle_open_time": (
                                "2026-01-01T00:00:00+00:00"
                            )
                        }
                    ]
                    * 1000
                )
            return FakeResponse(
                [
                    {
                        "source_candle_open_time": (
                            "2026-01-02T00:00:00+00:00"
                        )
                    }
                ]
            )

    monkeypatch.setattr(
        "app.services.historical_data.httpx.AsyncClient",
        FakeClient,
    )

    repository = SupabaseHistoricalDataRepository(
        supabase_url="https://example.supabase.co",
        secret_key="secret",
    )
    start = datetime(
        2026,
        1,
        1,
        tzinfo=timezone.utc,
    )
    end = start + timedelta(days=2)

    rows = asyncio.run(
        repository.get_market_structure_between(
            exchange="Kraken",
            symbol="btc/usd",
            interval_minutes=15,
            start=start,
            end=end,
            market_structure_version=(
                "pivot-cluster-v1"
            ),
            history_candles=120,
        )
    )

    assert len(rows) == 1001
    assert len(calls) == 2
    first = calls[0]["params"]
    assert first["exchange"] == "eq.kraken"
    assert first["symbol"] == "eq.BTC/USD"
    assert first["interval_minutes"] == "eq.15"
    assert first["market_structure_version"] == (
        "eq.pivot-cluster-v1"
    )
    assert first["history_candles"] == "eq.120"
    assert first["offset"] == "0"
    assert calls[1]["params"]["offset"] == "1000"
    assert "source_candle_open_time.gte." in first["and"]
    assert "source_candle_open_time.lt." in first["and"]


def test_market_structure_range_reader_rejects_empty_window() -> None:
    repository = SupabaseHistoricalDataRepository(
        supabase_url="https://example.supabase.co",
        secret_key="secret",
    )
    point = datetime(
        2026,
        1,
        1,
        tzinfo=timezone.utc,
    )

    with pytest.raises(
        ValueError,
        match="range end must be after start",
    ):
        asyncio.run(
            repository.get_market_structure_between(
                exchange="kraken",
                symbol="BTC/USD",
                interval_minutes=15,
                start=point,
                end=point,
                market_structure_version=(
                    "pivot-cluster-v1"
                ),
                history_candles=120,
            )
        )
