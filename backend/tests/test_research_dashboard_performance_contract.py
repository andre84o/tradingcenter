from pathlib import Path


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def test_research_tabs_lazy_load_and_cache_navigation_state() -> None:
    # Keep this contract behavioral: implementation names changed when the
    # experiments view moved to module-level list/detail caches.
    source = (
        _repo_root()
        / "app/dashboard/research-section.tsx"
    ).read_text(encoding="utf-8")

    assert (
        "expHistCache" in source
        or "experimentsLoadedRef" in source
        or "experimentsListCache" in source
    )
    assert '{area === "experiments" && (' in source
    assert "fetchPage(0, !!expHistCache)" in source
    assert (
        "detailCacheRef" in source
        or "experimentCacheRef" in source
    )
    assert "Date.now() - cached.loadedAt < 60_000" in source
    assert "visitedAreas.has" in source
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


def test_strategy_experiment_history_supports_flat_summary_shape() -> None:
    source = (
        _repo_root()
        / "app/dashboard/research-section.tsx"
    ).read_text(encoding="utf-8")

    assert "function experimentSummaryMetric(" in source
    assert "summary.return_pct ?? null" in source
    assert "summary.max_drawdown_pct ?? null" in source
    assert "summary.win_rate_pct ?? null" in source
    assert "experimentSummaryMetric(exp)" in source
    assert "const strategy = detail ? experimentSummaryMetric(detail) : {};" in source
    assert "const tabs:" in source
    assert "directional" in source
    assert "hasBenchmarkComparison" in source
    assert "isDirectionalSwingExperiment(detail)" in source
    assert '<DirectionalTradesPanel windows={windows} />' in source
    assert '<DirectionalDiagnosticsPanel detail={detail} />' in source
    assert 'label="Mean holding"' in source
    assert 'label="Mean allocation"' in source
    assert 'label="Slippage"' in source
    assert "max-h-[80vh] min-h-0" in source

