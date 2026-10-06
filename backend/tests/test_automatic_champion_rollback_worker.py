from pathlib import Path


def test_paper_shadow_wires_rollback_before_pending_activation() -> None:
    source = (
        Path(__file__).parents[1]
        / "app"
        / "workers"
        / "paper_shadow.py"
    ).read_text(encoding="utf-8")

    apply_call = source.index(
        "rollback_repository.evaluate_current"
    )
    pending = source.index(
        "ensure_pending_for_current_champion",
        apply_call,
    )

    assert apply_call < pending
    assert "paper_automatic_rollback_enabled" in source
    assert "automatic_rollbacks_registered" in source
