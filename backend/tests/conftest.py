import pytest


@pytest.fixture(autouse=True)
def _clear_advisor_report_cache():
    """Keep the process-local advisor report cache from leaking across tests."""

    from app import main as main_module

    main_module._invalidate_advisor_report_cache()
    yield
    main_module._invalidate_advisor_report_cache()


@pytest.fixture(autouse=True, scope="module")
def _close_leftover_futures_positions(request):
    """Futures test modules share TEST_DATABASE_URL with every other module.

    After a futures module, close the FUTURES PAPER positions it left open so
    colony-wide readers in later modules (exposure, equity) start from the
    state they expect. SPOT rows are never touched.
    """
    yield
    import os

    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url or not request.module.__name__.rsplit(".", 1)[-1].startswith(
        "test_futures"
    ):
        return
    import psycopg

    with psycopg.connect(database_url) as conn:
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
