import pytest


@pytest.fixture(autouse=True)
def _clear_advisor_report_cache():
    """Keep the process-local advisor report cache from leaking across tests."""

    from app import main as main_module

    main_module._invalidate_advisor_report_cache()
    yield
    main_module._invalidate_advisor_report_cache()
