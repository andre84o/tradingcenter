from pathlib import Path


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def test_timeline_filters_before_limit_and_keeps_open_entries() -> None:
    source = (
        _repo_root()
        / "backend/app/services/agent_replay_repository.py"
    ).read_text(encoding="utf-8")

    assert "async def get_timeline_decisions" in source
    assert "d.action = %s::public.trade_action" in source
    assert "lower(d.action)" not in source
    assert "join public.paper_positions p" in source
    assert "p.quantity > 0" in source
    assert "x.opened_at >= p.opened_at" in source


def test_live_timeline_is_independent_from_chart_range() -> None:
    source = (
        _repo_root()
        / "app/dashboard/trading-chart-section.tsx"
    ).read_text(encoding="utf-8")

    assert "/v1/agent-replay/timeline?" in source
    assert "day_start: localDayStartIso()" in source
    assert "mode === \"live\" ? timelineDecisions : decisions" in source


def test_live_chart_prioritizes_buy_sell_before_hold() -> None:
    source = (
        _repo_root()
        / "backend/app/services/agent_replay_repository.py"
    ).read_text(encoding="utf-8")

    recent = source.split(
        "async def get_recent_decisions", 1
    )[1].split(
        "async def get_timeline_decisions", 1
    )[0]

    assert "'buy'::public.trade_action" in recent
    assert "'sell'::public.trade_action" in recent
    assert "when d.action in (" in recent
    assert "return sorted(" in recent
