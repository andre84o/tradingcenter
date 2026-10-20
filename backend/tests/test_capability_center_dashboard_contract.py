from pathlib import Path


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _sage_tiles() -> str:
    return (
        _repo_root() / "app/dashboard/sage-live-tiles.tsx"
    ).read_text(encoding="utf-8")


def _i18n(area: str) -> str:
    return (
        _repo_root() / f"app/i18n/dashboard/{area}.ts"
    ).read_text(encoding="utf-8")


def test_capability_center_is_a_sage_dashboard_section() -> None:
    tiles = _sage_tiles()
    dashboard = (
        _repo_root() / "app/dashboard/sage-dashboard.tsx"
    ).read_text(encoding="utf-8")

    # The section label is translated (app/i18n/dashboard/dashboard.ts).
    assert '{ id: "sg-capability", key: "capability" }' in dashboard
    assert 'capability: "Capability center"' in _i18n("dashboard")
    assert 'id="sg-capability"' in tiles
    assert "/v1/research/capability-notices?limit=100" in tiles


def test_capability_center_reads_the_read_only_notice_endpoint() -> None:
    tiles = _sage_tiles()
    main = (
        _repo_root() / "backend/app/main.py"
    ).read_text(encoding="utf-8")

    assert '@protected_api.get("/research/capability-notices")' in main
    capability = tiles.split("export function useCapabilities", 1)[1].split(
        "function useJobs", 1
    )[0]
    assert "apiGet<CapabilityPayload>" in capability
    assert 'method: "POST"' not in capability


def test_capability_center_uses_plain_language_not_raw_status_codes() -> None:
    tiles = _sage_tiles()

    # Notice states are plain-language labels in both languages
    # (app/i18n/dashboard/learning.ts), not raw status codes.
    learning = _i18n("learning")
    for label in (
        'decision: "Behöver beslut"',
        'definition: "Behöver definition"',
        'internal: "Internt fel"',
        'decision: "Needs decision"',
        'internal: "Internal error"',
    ):
        assert label in learning, label
    assert "n.message_sv" in tiles
    assert "n.feature_name_sv || n.feature_name" in tiles


def test_tauri_menu_is_file_only() -> None:
    """The desktop app keeps only the Fil menu; navigation and the language
    switch live in the dashboard itself (the capability center is a tile)."""
    source = (
        _repo_root() / "src-tauri/src/lib.rs"
    ).read_text(encoding="utf-8")

    assert "Menu::with_items(app, &[&fil])" in source
    for removed in ('"Research"', '"Analys"', '"Monitoring"', '"Language"', '"research:capabilities"', "menu-navigate", "menu-view", "menu-language"):
        assert removed not in source, removed
    for kept in ('"minimize"', '"fullscreen"', '"logout"', "menu-logout"):
        assert kept in source, kept
