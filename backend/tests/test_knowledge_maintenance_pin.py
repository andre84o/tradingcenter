"""deploy/setup-knowledge-maintenance.sh pins the two Knowledge Bank
maintenance services to a staged release and changes nothing else."""
import re
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "setup-knowledge-maintenance.sh"


def _code() -> str:
    return "\n".join(
        line for line in SCRIPT.read_text().splitlines()
        if not line.lstrip().startswith("#")
    )


def test_pins_both_modes_from_the_release():
    code = _code()
    assert "for MODE in daily weekly" in code
    assert "90-tradingcenter-release.conf" in code
    assert "-m app.workers.knowledge_maintenance --mode $MODE" in code
    assert "WorkingDirectory=$RELEASE" in code
    assert "systemctl daemon-reload" in code


def test_refuses_an_unstaged_release_or_a_running_unit():
    code = _code()
    assert 'is not staged' in code
    assert "systemctl is-active --quiet" in code
    assert re.search(r"\^\[0-9a-f\]\{40\}\$", code)


def test_changes_no_timer_env_database_or_trading_state():
    code = _code()
    assert not re.search(
        r"systemctl\s+(enable|disable|start|restart|stop)\b|--now\b", code
    )
    for forbidden in ("psql", ".env", "migrations", "sed -i", "PAPER_", "LIVE"):
        assert forbidden not in code, forbidden
