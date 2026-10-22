import asyncio
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

import scripts.agent_trading_permissions as script
from app.services.trading_permissions import default_permissions

AGENT = uuid4()
ENABLE = [
    "set", str(AGENT), "--futures-enabled",
    "--market-type", "SPOT", "--market-type", "FUTURES",
    "--direction", "LONG", "--direction", "SHORT",
    "--futures-symbol", "BTC/USD:XPERP", "--max-leverage", "1",
    "--max-position-notional-usd", "25", "--max-margin-utilization-pct", "0.25",
    "--expected-version", "0", "--reason", "test",
]


class FakeRepository:
    def __init__(self, *, database_url):
        self.writes = []

    async def get_agent(self, agent_id):
        return {"id": agent_id, "agent_number": 7, "full_name": "Test Agent", "lineage": "momentum-day"}

    async def get_agent_trading_permissions(self, agent_id):
        return default_permissions(agent_id)

    async def set_agent_trading_permissions(self, **kwargs):
        self.writes.append(kwargs)
        FakeRepository.last = self
        return {"version": 1}

    async def list_agent_trading_permissions(self):
        return []


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setattr(script, "PostgresColonyRepository", FakeRepository)
    monkeypatch.setattr(
        script, "get_settings",
        lambda: SimpleNamespace(database_backend="postgres", database_url="postgresql://x"),
    )
    FakeRepository.last = None
    return FakeRepository


def test_set_is_a_dry_run_without_operator_approval(fake, capsys):
    assert asyncio.run(script.main(ENABLE)) == 0
    out = capsys.readouterr().out
    assert "dry run: nothing written" in out
    assert '"futures_enabled": true' in out
    assert fake.last is None


def test_operator_approved_set_writes_one_version(fake, capsys):
    assert asyncio.run(script.main(ENABLE + ["--operator-approved"])) == 0
    write = fake.last.writes[0]
    assert write["expected_version"] == 0
    assert write["actor"] == "operator:agent_trading_permissions.py"
    assert write["permissions"].futures_enabled is True


def test_invalid_or_stale_requests_are_refused(fake, capsys):
    over_cap = [*ENABLE]
    over_cap[over_cap.index("--max-leverage") + 1] = "5"
    assert asyncio.run(script.main(over_cap + ["--operator-approved"])) == 2
    stale = [*ENABLE]
    stale[stale.index("--expected-version") + 1] = "3"
    assert asyncio.run(script.main(stale + ["--operator-approved"])) == 2
    no_caps = [item for item in ENABLE if item not in {"--max-position-notional-usd", "25"}]
    assert asyncio.run(script.main(no_caps + ["--operator-approved"])) == 2
    assert fake.last is None


def test_no_runtime_code_writes_permissions_or_reaches_order_endpoints():
    app = Path("app")
    writers = []
    order_paths = []
    for path in app.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "insert into public.agent_trading_permissions" in text or (
            "update public.agent_trading_permissions" in text
        ):
            writers.append(str(path))
        if "/api/v5/trade" in text or "x-simulated-trading" in text.lower():
            order_paths.append(str(path))
    # Only the repository method the operator script calls writes the table.
    assert writers == ["app/services/postgres_repositories.py"]
    assert order_paths == []
    main = (app / "main.py").read_text(encoding="utf-8")
    assert "set_agent_trading_permissions" not in main
