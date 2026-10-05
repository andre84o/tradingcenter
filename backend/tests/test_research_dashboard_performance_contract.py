from pathlib import Path


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def test_research_tabs_lazy_load_and_preserve_mounted_state() -> None:
    source = (
        _repo_root()
        / "app/dashboard/research-section.tsx"
    ).read_text(encoding="utf-8")

    assert (
        "experimentsLoadedRef" in source
        or "experimentsListCache" in source
    )
    assert 'if (area !== "experiments") return;' in source
    assert "experimentCacheRef" in source
    assert "Date.now() - cached.loadedAt < 60_000" in source
    assert "visitedAreas.has" in source
    assert "window.history.replaceState" in source
    assert "router.replace" not in source
    assert 'active={area === "learning"}' in source


def test_hidden_research_learning_stops_polling() -> None:
    source = (
        _repo_root()
        / "app/dashboard/research-learning-section.tsx"
    ).read_text(encoding="utf-8")

    assert "active = true" in source
    assert "if (!active || !activeJob)" in source
    assert "[active, activeJob?.id, activeJob?.status, apiUrl]" in source
