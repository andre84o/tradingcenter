import pytest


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
