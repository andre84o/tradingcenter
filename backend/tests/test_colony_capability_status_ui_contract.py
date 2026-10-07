from pathlib import Path


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def test_colony_agent_cards_render_runtime_capability_status_light() -> None:
    overview = (
        _repo_root() / "app/dashboard/overview-content.tsx"
    ).read_text(encoding="utf-8")

    assert "CapabilityStatusLight" in overview
    assert "monitoring?.genome_capability_statuses" in overview
    assert "capabilityByLineage.get(agent.lineage)" in overview
    assert "CURRENTLY UNREACHABLE" in overview
    assert "INCOMPATIBLE WITH RUNTIME" in overview
    assert "Current max" in overview
    assert "title={label}" not in overview


def test_page_does_not_pass_capability_statuses_to_archetype_cards() -> None:
    page = (
        _repo_root() / "app/dashboard/page.tsx"
    ).read_text(encoding="utf-8")

    assert "capabilityStatuses" not in page
