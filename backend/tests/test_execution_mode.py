import pytest

from app.domain.models import ExecutionMode
from app.services.execution import ExecutionModeError, require_paper_mode


def test_paper_mode_is_allowed() -> None:
    require_paper_mode(ExecutionMode.PAPER)


def test_live_mode_cannot_use_paper_endpoint() -> None:
    with pytest.raises(ExecutionModeError):
        require_paper_mode(ExecutionMode.LIVE)
