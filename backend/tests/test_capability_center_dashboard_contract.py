from pathlib import Path


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def test_capability_center_is_a_research_dashboard_tab() -> None:
    research = (
        _repo_root() / "app/dashboard/research-section.tsx"
    ).read_text(encoding="utf-8")
    shell = (
        _repo_root() / "app/dashboard/dashboard-view-shell.tsx"
    ).read_text(encoding="utf-8")
    component = (
        _repo_root() / "app/dashboard/capability-center-section.tsx"
    ).read_text(encoding="utf-8")

    assert '"capabilities"' in research
    assert "CapabilityCenterSection" in research
    assert "t.research.tabs.capabilities" in shell
    assert "/v1/research/capability-notices?limit=100" in component
    assert 'active={area === "capabilities"}' in research


def test_capability_center_uses_plain_language_not_raw_status_codes() -> None:
    component = (
        _repo_root() / "app/dashboard/capability-center-section.tsx"
    ).read_text(encoding="utf-8")
    service = (
        _repo_root() / "backend/app/services/capability_dashboard.py"
    ).read_text(encoding="utf-8")

    assert "message_sv" in component
    assert "notice.message_sv" in component
    assert "lang === \"sv\"" not in component
    assert "build_disposition" not in component
    assert "approval_status" not in component
    assert "PENDING_OPERATOR_APPROVAL" not in component
    assert "AUTO_BUILDABLE" not in component

    assert "Du behöver godkänna en extern datakälla" in service
    assert "Koden behöver rättas" in service
    assert "automatiskt för Research" in service


def test_capability_center_keeps_dashboard_read_only() -> None:
    component = (
        _repo_root() / "app/dashboard/capability-center-section.tsx"
    ).read_text(encoding="utf-8")
    main = (
        _repo_root() / "backend/app/main.py"
    ).read_text(encoding="utf-8")

    assert '@protected_api.get("/research/capability-notices")' in main
    assert "/research/capability-notices" in component
    assert 'method: "POST"' not in component
    assert "approve" not in component.lower()
    assert "reject" not in component.lower()


def test_tauri_menu_exposes_capability_center() -> None:
    source = (
        _repo_root() / "src-tauri/src/lib.rs"
    ).read_text(encoding="utf-8")

    assert '"research:capabilities"' in source
    assert '"System Needs"' in source


def test_capability_center_groups_and_uses_swedish_24h_time() -> None:
    component = (
        _repo_root() / "app/dashboard/capability-center-section.tsx"
    ).read_text(encoding="utf-8")
    main = (
        _repo_root() / "backend/app/main.py"
    ).read_text(encoding="utf-8")

    assert "build_capability_dashboard_notices(rows)" in main
    assert "occurrence_count" in component
    assert "source_labels" in component
    assert 'decision: 0' in component
    assert 'definition: 1' in component
    assert 'internal: 2' in component
    assert 'working: 3' in component
    assert 'done: 4' in component
    assert 'timeZone: "Europe/Stockholm"' in component
    assert 'hourCycle: "h23"' in component
    assert 'part("year")' in component
    assert 'part("month")' in component
    assert 'part("day")' in component
    assert 'part("hour")' in component
    assert 'part("minute")' in component
    assert "translations.sv.capabilityCenter" in component


def test_capability_center_matches_five_status_human_model() -> None:
    component = (
        _repo_root() / "app/dashboard/capability-center-section.tsx"
    ).read_text(encoding="utf-8")
    translations = (
        _repo_root() / "app/i18n/translations.ts"
    ).read_text(encoding="utf-8")
    service = (
        _repo_root() / "backend/app/services/capability_dashboard.py"
    ).read_text(encoding="utf-8")

    for label in (
        "Behöver definition",
        "Behöver ditt beslut",
        "Systemet hanterar",
        "Internt fel",
        "Klart",
    ):
        assert label in translations

    assert 'attention' not in component
    assert 'blocked' not in component
    assert '"info"' not in service
    assert '"internal"' in service
    assert '"decision"' in service
    assert "capabilityTitle(notice)" in component
    assert "ruleUsage(count)" in component
    assert "ui.status" in component
    assert "ui.source" in component
    assert "ui.sources" in component
