from pathlib import Path


def test_walk_forward_completion_projects_historical_knowledge() -> None:
    source = (
        Path(__file__).parents[1]
        / "app"
        / "services"
        / "walk_forward_runner.py"
    ).read_text(encoding="utf-8")

    completed = source.index('status="completed"')
    projection = source.index(
        "project_completed_historical_validation_knowledge",
        completed,
    )

    assert projection > completed
    assert "experiment_result_preserved=true" in source
    assert "repair_path=" in source
    assert "backfill_knowledge_historical_validation" in source
    assert "automatic_hypothesis_creation=false" in source
    assert "automatic_test_start=false" in source
    assert "execution_authority=false" in source
