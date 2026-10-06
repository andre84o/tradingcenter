from pathlib import Path


def test_paper_shadow_wires_auto_rollback_before_pending_activation() -> None:
    source = (
        Path(__file__).parents[1]
        / "app"
        / "workers"
        / "paper_shadow.py"
    ).read_text(encoding="utf-8")

    rollback = source.index(
        "rollback_repository.evaluate_next("
    )
    pending = source.index(
        "ensure_pending_for_current_champion()",
        rollback,
    )

    assert rollback < pending
    assert "apply=True" in source[rollback:pending]
    assert "paper_champion_auto_rollback_enabled" in source


def test_seeded_rollback_reuses_existing_incumbent() -> None:
    source = (
        Path(__file__).parents[1]
        / "app"
        / "services"
        / "paper_activation.py"
    ).read_text(encoding="utf-8")

    assert "restored_seeded_incumbent" in source
    assert '"seed_source"' in source
    assert '"active_paper_agent"' in source
    assert '"execution_authority": False' in source
