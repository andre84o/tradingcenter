from app.domain.models import ExecutionMode


class ExecutionModeError(RuntimeError):
    pass


def require_paper_mode(mode: ExecutionMode) -> None:
    if mode != ExecutionMode.PAPER:
        raise ExecutionModeError(
            f"Paper execution is unavailable while execution mode is {mode.value}"
        )
