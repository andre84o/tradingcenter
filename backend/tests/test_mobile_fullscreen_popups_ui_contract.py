from pathlib import Path


def _read(path: str) -> str:
    root = Path(__file__).resolve().parents[2]
    return (root / path).read_text(encoding="utf-8")


def test_agent_modal_is_fullscreen_and_square_below_md() -> None:
    tiles = _read("app/dashboard/sage-live-tiles.tsx")
    modal = tiles.split("export function AgentModal", 1)[1].split(
        "function ColonyAgentDetail", 1
    )[0]

    assert "fixed inset-0 z-[1000] flex items-center justify-center md:p-4" in modal
    assert "h-[100dvh] w-full" in modal
    assert "fullScreenOnMobile" not in modal
    assert "md:h-[min(85vh,760px)] md:max-w-2xl md:rounded-2xl md:border" in modal
    # Rounded corners and the size cap only apply from md up.
    assert " rounded-2xl" not in modal
    assert " max-w-2xl" not in modal


def test_overview_agent_dialog_is_fullscreen_and_square_below_md() -> None:
    overview = _read("app/dashboard/overview-content.tsx")

    assert "bg-slate-900/40 backdrop-blur-sm md:p-4" in overview
    assert (
        "flex h-full w-full flex-col overflow-hidden pt-[env(safe-area-inset-top)] "
        "shadow-2xl md:block md:h-auto md:max-w-3xl md:rounded-2xl md:border"
    ) in overview
    assert "w-full max-w-3xl overflow-hidden rounded-2xl border" not in overview


def test_period_calendar_popover_is_fullscreen_and_square_below_md() -> None:
    period = _read("app/dashboard/portfolio-period.tsx")
    popover = _read("components/ui/popover.tsx")

    assert "positionerClassName?: string" in popover
    assert 'cn("isolate z-50", positionerClassName)' in popover
    assert "max-md:fixed! max-md:inset-0! max-md:transform-none!" in period
    assert "max-md:h-full max-md:w-full max-md:rounded-none max-md:border-0" in period


def test_mobile_drawers_are_fullscreen_with_square_edges() -> None:
    drawer = _read("app/dashboard/mobile-drawer.tsx")

    assert "absolute top-0 flex h-full w-full flex-col bg-white" in drawer
    for removed in ("w-[86%]", "max-w-sm", "rounded-r-3xl", "rounded-l-3xl"):
        assert removed not in drawer
