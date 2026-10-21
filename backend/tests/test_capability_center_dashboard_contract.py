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


def _capability_center() -> str:
    return (
        _repo_root() / "app/dashboard/capability-center.tsx"
    ).read_text(encoding="utf-8")


def _capability_model() -> str:
    return (
        _repo_root() / "app/dashboard/capability-center-model.ts"
    ).read_text(encoding="utf-8")


def test_capability_center_is_a_sage_dashboard_section() -> None:
    dashboard = (
        _repo_root() / "app/dashboard/sage-dashboard.tsx"
    ).read_text(encoding="utf-8")

    # The section label is translated (app/i18n/dashboard/dashboard.ts).
    assert '{ id: "sg-capability", key: "capability" }' in dashboard
    assert 'capability: "Capability center"' in _i18n("dashboard")
    assert "<CapabilityCenterTile apiUrl={apiUrl}" in dashboard
    assert 'id="sg-capability"' in _capability_center()
    assert (
        'CAPABILITY_PATH = "/v1/research/capability-notices?limit=100"'
        in _capability_model()
    )


def test_capability_center_reads_and_acts_only_through_known_endpoints() -> None:
    main = (
        _repo_root() / "backend/app/main.py"
    ).read_text(encoding="utf-8")
    model = _capability_model()

    assert '@protected_api.get("/research/capability-notices")' in main
    for route in (
        '@protected_api.get("/research/capability-notices/{issue_id}")',
        '@protected_api.get("/research/capability-notices/{issue_id}/prompt")',
        '@protected_api.post("/research/capability-notices/{issue_id}/analyze")',
        '@protected_api.post("/research/capability-notices/{issue_id}/repair")',
        '@protected_api.post("/research/capability-notices/{issue_id}/reject-plan")',
    ):
        assert route in main, route
    # The list hook stays a read; the only writes are the three buttons.
    tiles = _sage_tiles()
    hook = tiles.split("export function useCapabilities", 1)[1].split(
        "function useJobs", 1
    )[0]
    assert "apiGet<CapabilityPayload>" in hook
    assert 'method: "POST"' not in hook
    assert model.count('method: "POST"') == 1
    # No merge or deploy action exists anywhere in the Capability Center.
    for forbidden in ("merge", "deploy"):
        assert f"/{forbidden}" not in model


def test_capability_center_renders_codes_through_i18n() -> None:
    learning = _i18n("learning")
    center = _capability_center()
    for label in (
        'resolved_verified: "Löst och verifierat"',
        'resolved_verified: "Resolved and verified"',
        'in_progress: "Åtgärd pågår"',
        'missing_definition: "Saknad definition"',
        'code_defect: "Kodfel"',
        'approve: "Godkänn AI-fix"',
        'copy: "Kopiera prompt"',
        'generate: "Generera prompt"',
        'context: "Visa teknisk kontext"',
    ):
        assert label in learning, label
    # The ten report questions are asked in both languages.
    for q in range(1, 11):
        assert center.count(f"q={{c.detail.q{q}}}") == 1
        assert learning.count(f"q{q}: ") == 2
    # Backend free text is no longer the card message.
    assert "message_sv" not in center
    # The Workers tile that repeated these counts is gone; nothing in the
    # dashboard reads the old pre-bucket summary fields.
    dashboard = (
        _repo_root() / "app/dashboard/sage-dashboard.tsx"
    ).read_text(encoding="utf-8")
    for old in ("needs_decision", "needs_definition", "system_working"):
        assert old not in dashboard, old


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
