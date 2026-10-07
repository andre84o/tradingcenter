from pathlib import Path


def test_paper_shadow_wires_health_halt_before_rollback_before_activation() -> None:
    source = (
        Path(__file__).parents[1]
        / "app"
        / "workers"
        / "paper_shadow.py"
    ).read_text(encoding="utf-8")

    health_halt = source.index(
        "health_halt_repository.evaluate_current"
    )
    rollback = source.index(
        "rollback_repository.evaluate_current"
    )
    pending = source.index(
        "ensure_pending_for_current_champion",
        rollback,
    )

    assert health_halt < rollback < pending
    assert "paper_champion_health_halt_enabled" in source
    assert "paper_automatic_rollback_enabled" in source
    assert "champion_health_halts_registered" in source
    assert "automatic_rollbacks_registered" in source
    assert "trigger_evidence" in source
