from pathlib import Path


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def test_closed_fullscreen_panel_cannot_intercept_header_clicks() -> None:
    slide_over = (
        _repo_root()
        / "app/dashboard/slide-over-panel.tsx"
    ).read_text(encoding="utf-8")
    combined = (
        _repo_root()
        / "app/dashboard/combined-panels-card.tsx"
    ).read_text(encoding="utf-8")

    assert (
        '"invisible opacity-0 translate-y-3 pointer-events-none"'
        in slide_over
    )
    assert 'aria-hidden={!isOpen}' in slide_over
    assert (
        'className={isOpen ? "pointer-events-auto" : "pointer-events-none"}'
        in combined
    )
