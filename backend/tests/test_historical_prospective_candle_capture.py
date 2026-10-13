from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.services.historical_prospective_candle_capture import (
    SOURCE,
    MAX_ROWS_PER_SYMBOL,
    capture_independent_candles_once,
    eligible_finalized_rows,
    plan_prospective_capture,
)
from app.services.historical_independent_validation import (
    build_independent_validation_preflight,
)
from app.services.historical_prospective_validation_contract import (
    build_source_pinned_validation_contract,
)
from tests.test_historical_independent_validation import fixture
from tests.test_historical_prospective_validation_contract import settings


def eligible_protocol(symbol="BTC/USD"):
    f = fixture()
    f["hypothesis"]["symbol"] = symbol
    f["source_experiment"]["symbol"] = symbol
    f["precommit"]["symbol"] = symbol
    # The precommit fingerprint includes the source symbol; rebuild if needed.
    if symbol != "BTC/USD":
        from app.services.historical_candidate_precommit import (
            build_historical_candidate_precommit,
        )
        p = build_historical_candidate_precommit(
            hypothesis=f["hypothesis"], parameter="entry_threshold",
            direction="increase", child_value="0.30",
        )
        p["id"] = 100
        p["committed_at"] = f["precommit"]["committed_at"]
        f["precommit"] = p
    preflight = build_independent_validation_preflight(**f)
    preflight["source_pinned_contract"] = build_source_pinned_validation_contract(
        preflight=preflight, precommit=f["precommit"], settings=settings(),
    )
    assert preflight["source_pinned_contract"]["status"] == (
        "prospective_contract_frozen_not_admitted"
    )
    return preflight


def source_row(*, opened=None, interval=1, stamp=None):
    opened = opened or datetime(2026, 10, 13, 12, 0, tzinfo=timezone.utc)
    observed = opened + timedelta(minutes=interval+3)
    return {
        "source_table": "market_candles",
        "exchange": "kraken", "symbol": "BTC/USD",
        "interval_minutes": interval, "open_time": opened,
        "source_observed_at": observed,
        "recorded_at": stamp or observed + timedelta(seconds=1),
        "open": Decimal("100"), "high": Decimal("102"),
        "low": Decimal("99"), "close": Decimal("101"),
        "volume_base": Decimal("2.5"), "trade_count": 4,
    }


def test_capture_targets_require_frozen_verified_contract_and_future_start():
    protocol = eligible_protocol()
    now = datetime(2026, 10, 12, 12, 10, tzinfo=timezone.utc)
    assert plan_prospective_capture(protocols=[protocol], now=now) == {}
    now = datetime(2026, 10, 14, 12, 10, tzinfo=timezone.utc)
    assert plan_prospective_capture(
        protocols=[protocol], now=now,
    ) == {"BTC/USD": datetime(2026, 10, 13, tzinfo=timezone.utc)}
    for mutation in ("candidate_precommit_fingerprint",
                     "source_window_reuse_forbidden", "reason"):
        broken = deepcopy(protocol)
        broken[mutation] = None
        assert plan_prospective_capture(protocols=[broken], now=now) == {}
    broken = deepcopy(protocol)
    broken["source_pinned_contract"]["can_queue"] = True
    assert plan_prospective_capture(protocols=[broken], now=now) == {}


def test_finalized_bar_sanitizes_only_settled_recent_kraken_rows():
    now = datetime(2026, 10, 13, 12, 10, tzinfo=timezone.utc)
    records = [source_row()]
    rows = eligible_finalized_rows(
        rows=records, symbol="BTC/USD",
        independent_start=datetime(2026, 10, 13, tzinfo=timezone.utc), now=now,
    )
    assert len(rows) == 1
    assert rows[0]["close"] == Decimal("101")
    assert rows[0]["symbol"] == "BTC/USD"
    assert SOURCE == "kraken_market_finalized_prospective_v1"


@pytest.mark.parametrize("case", [
    "old_source", "early_observation", "old_open_time", "other_exchange",
    "other_symbol", "future_observation", "future_record", "negative_volume",
    "invalid_prices", "zero_trades_negative", "naive_datetime",
    "unaligned", "open_before_freeze",
])
def test_prospective_capture_rejects_provenance_or_quality_drift(case):
    now = datetime(2026, 10, 13, 12, 10, tzinfo=timezone.utc)
    row = source_row()
    start = datetime(2026, 10, 13, tzinfo=timezone.utc)
    if case == "old_source":
        row["source_table"] = "historical_candles"
    elif case == "early_observation":
        row["source_observed_at"] = row["open_time"] + timedelta(seconds=20)
    elif case == "old_open_time":
        row["open_time"] -= timedelta(minutes=30)
    elif case == "other_exchange":
        row["exchange"] = "okx"
    elif case == "other_symbol":
        row["symbol"] = "ETH/USD"
    elif case == "future_observation":
        row["source_observed_at"] = now + timedelta(minutes=1)
    elif case == "future_record":
        row["recorded_at"] = now + timedelta(minutes=2)
    elif case == "negative_volume":
        row["volume_base"] = Decimal("-1")
    elif case == "invalid_prices":
        row["low"] = Decimal("150")
    elif case == "zero_trades_negative":
        row["trade_count"] = -1
    elif case == "naive_datetime":
        row["open_time"] = row["open_time"].replace(tzinfo=None)
    elif case == "unaligned":
        row["open_time"] += timedelta(seconds=5)
    elif case == "open_before_freeze":
        start = datetime(2026, 10, 13, 12, 1, tzinfo=timezone.utc)
    with pytest.raises(ValueError):
        eligible_finalized_rows(
            rows=[row], symbol="BTC/USD",
            independent_start=start, now=now,
        )


def test_row_cap_and_duplicate_identity_fail_closed():
    now = datetime(2026, 10, 13, 12, 10, tzinfo=timezone.utc)
    start = datetime(2026, 10, 13, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match="unbounded"):
        eligible_finalized_rows(
            rows=[source_row()] * (MAX_ROWS_PER_SYMBOL+1),
            symbol="BTC/USD", independent_start=start, now=now,
        )
    with pytest.raises(ValueError, match="duplicated"):
        eligible_finalized_rows(
            rows=[source_row(), source_row()],
            symbol="BTC/USD", independent_start=start, now=now,
        )


def test_zero_authority_worker_is_opt_in_and_isolates_failures(capsys):
    one = eligible_protocol()
    two = eligible_protocol("ETH/USD")
    now = datetime(2026, 10, 14, 12, tzinfo=timezone.utc)

    class Repo:
        def __init__(self):
            self.calls = []

        async def capture_recent(self, *, symbol, independent_start, now):
            self.calls.append(symbol)
            if symbol == "ETH/USD":
                raise ValueError("source_correction_conflict")
            return {"seen": 3, "inserted": 2, "existing": 1}

    repo = Repo()
    disabled = asyncio.run(capture_independent_candles_once(
        enabled=False, protocols=[one, two], repository=repo, now=now,
    ))
    assert repo.calls == []
    assert disabled["jobs_started"] == 0
    result = asyncio.run(capture_independent_candles_once(
        enabled=True, protocols=[one, two], repository=repo, now=now,
    ))
    assert repo.calls == ["BTC/USD", "ETH/USD"]
    assert result == {
        "symbols": 1, "seen": 3, "inserted": 2,
        "existing": 1, "errors": 1, "jobs_started": 0,
    }
    assert "source_correction_conflict" in capsys.readouterr().out


def test_unknown_source_symbol_is_not_admitted():
    protocol = eligible_protocol()
    protocol["symbol"] = "SOL/USD"
    assert plan_prospective_capture(
        protocols=[protocol],
        now=datetime(2027, 1, 1, tzinfo=timezone.utc),
    ) == {}
