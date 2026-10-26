import os

import pytest


def pytest_configure(config):
    """Give each pytest-xdist worker its own copy of the migrated test DB.

    Test modules read ``TEST_DATABASE_URL`` at import time, which happens
    after this hook, so pointing the variable at a per-worker clone keeps
    the database-backed modules isolated from each other when ``pytest -n``
    runs them in parallel. Without xdist (or without a test database) this
    does nothing and the suite runs against ``TEST_DATABASE_URL`` as before.
    """

    worker = getattr(config, "workerinput", {}).get("workerid")
    url = os.getenv("TEST_DATABASE_URL")
    if not worker or not url:
        return
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    template = conninfo_to_dict(url)["dbname"]
    clone = f"{template}_{worker}"
    with psycopg.connect(
        make_conninfo(url, dbname="postgres"), autocommit=True
    ) as conn:
        conn.execute(
            sql.SQL("drop database if exists {} with (force)").format(
                sql.Identifier(clone)
            )
        )
        conn.execute(
            sql.SQL("create database {} template {}").format(
                sql.Identifier(clone), sql.Identifier(template)
            )
        )
    os.environ["TEST_DATABASE_URL"] = make_conninfo(url, dbname=clone)


# Approximate CPU seconds of the heaviest shard units (CI, 2026-10-24
# durations). Only the balance between CI shards depends on these; an
# outdated value never skips or duplicates a test.
_SHARD_UNIT_SECONDS = {
    "group:robustness_walk_forward": 75.0,
    "group:prepared_replay_series": 70.0,
    "tests/test_backtest.py": 60.0,
    "tests/test_strategy_lab_spec.py": 40.0,
    "tests/test_breakout_trend_v2_candidates.py": 25.0,
    "tests/test_research_risk_analysis.py": 15.0,
    "tests/test_research_evaluation_interval.py": 12.0,
    # Kraken-proxy signal runs with 4h + 1d candles (2026-10-26), including
    # the pullback v2 volume/bearish-candle run.
    "tests/test_futures_short_strategies.py": 42.0,
    "tests/test_futures_mft_health_short_v2.py": 9.0,
    "tests/test_futures_bear_rally.py": 10.0,
}
_SHARD_SECONDS_PER_TEST = 0.005


def _shard_unit(item) -> str:
    """Tests that must run together: one xdist_group, else one module."""

    mark = item.get_closest_marker("xdist_group")
    if mark is not None:
        name = mark.args[0] if mark.args else mark.kwargs.get("name")
        return f"group:{name}"
    return item.nodeid.split("::", 1)[0]


def pytest_collection_modifyitems(config, items):
    """Keep only this CI shard's tests when ``PYTEST_SHARD=<i>/<n>``.

    Units (an xdist_group or a module) are assigned greedily, heaviest
    first, to the least loaded of the ``n`` shards; ties break on the unit
    name, so every shard and every xdist worker computes the same split
    from the same collection and each test runs in exactly one shard.
    """

    spec = os.getenv("PYTEST_SHARD", "").strip()
    if not spec:
        return
    index_text, _, total_text = spec.partition("/")
    index, total = int(index_text), int(total_text)
    if not 1 <= index <= total:
        raise pytest.UsageError(f"PYTEST_SHARD must be i/n with 1 <= i <= n: {spec}")

    units: dict[str, list] = {}
    for item in items:
        units.setdefault(_shard_unit(item), []).append(item)

    def weight(unit: str) -> float:
        return _SHARD_UNIT_SECONDS.get(
            unit, len(units[unit]) * _SHARD_SECONDS_PER_TEST
        )

    loads = [0.0] * total
    selected, deselected = [], []
    for unit in sorted(units, key=lambda name: (-weight(name), name)):
        shard = min(range(total), key=lambda i: (loads[i], i))
        loads[shard] += weight(unit)
        (selected if shard == index - 1 else deselected).extend(units[unit])
    if deselected:
        config.hook.pytest_deselected(items=deselected)
        keep = {id(item) for item in selected}
        items[:] = [item for item in items if id(item) in keep]


@pytest.fixture(autouse=True)
def _clear_advisor_report_cache():
    """Keep the process-local advisor report cache from leaking across tests."""

    from app import main as main_module

    main_module._invalidate_advisor_report_cache()
    yield
    main_module._invalidate_advisor_report_cache()


@pytest.fixture(autouse=True, scope="module")
def _flatten_futures_test_positions(request):
    """Futures DB tests leave open FUTURES positions behind (their append-only
    ledgers cannot be cleaned). Colony-wide readers such as
    ``get_colony_total_exposure_usd`` rightly count them, so later modules
    that assume an empty colony would see them. Flatten them after each
    ``test_futures_*`` module, on the test database only."""

    yield
    import os

    url = os.getenv("TEST_DATABASE_URL")
    if not url or not request.module.__name__.rsplit(".", 1)[-1].startswith(
        "test_futures_"
    ):
        return
    import psycopg

    with psycopg.connect(url, autocommit=False) as conn:
        conn.execute(
            """
            update public.position_episodes e
               set closed_at = now()
              from public.paper_positions p
             where p.position_episode_id = e.id
               and p.market_type = 'FUTURES'
               and e.closed_at is null
            """
        )
        conn.execute(
            """
            update public.paper_accounts a
               set reserved_margin_usd = 0
             where exists (
               select 1 from public.paper_positions p
                where p.agent_id = a.agent_id and p.market_type = 'FUTURES'
             )
            """
        )
        conn.execute(
            "delete from public.paper_positions where market_type = 'FUTURES'"
        )
        conn.commit()
