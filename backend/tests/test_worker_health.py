from app.services.worker_health import (
    _parse_systemctl_show,
    _worker_status,
)


def test_parse_systemctl_show() -> None:
    values = _parse_systemctl_show(
        """
Id=tradingcenter-quant.service
ActiveState=active
SubState=running
MainPID=92152
NRestarts=0
ExecMainStartTimestamp=Tue 2026-09-29 05:01:23 CEST
Result=success
ExecMainStatus=0
"""
    )

    assert values["Id"] == "tradingcenter-quant.service"
    assert values["ActiveState"] == "active"
    assert values["MainPID"] == "92152"


def test_worker_status_requires_running_process() -> None:
    assert _worker_status(
        {
            "ActiveState": "active",
            "SubState": "running",
            "MainPID": "123",
        }
    ) == "healthy"

    assert _worker_status(
        {
            "ActiveState": "active",
            "SubState": "running",
            "MainPID": "0",
        }
    ) == "degraded"

    assert _worker_status(
        {
            "ActiveState": "activating",
            "SubState": "auto-restart",
            "MainPID": "0",
        }
    ) == "recovering"

    assert _worker_status(
        {
            "ActiveState": "failed",
            "SubState": "failed",
            "MainPID": "0",
        }
    ) == "failed"
