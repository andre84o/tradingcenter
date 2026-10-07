from app.services.decision_grounding import build_decision_grounding


def test_grounding_links_quant_and_macro_without_claiming_fact_check() -> None:
    result = build_decision_grounding(
        decision={
            "intelligence_quant_snapshot_ids": [11, 12],
            "market_intelligence_snapshot_id": "snapshot-1",
            "market_intelligence_snapshot_source_manifest": [
                {"provider": "fred", "source_id": "CPI"}
            ],
        },
        intelligence_outputs=[
            {"role": "quant", "provider": "deepseek"},
            {"role": "macro", "provider": "anthropic"},
        ],
    )

    assert result["linked_output_count"] == 2
    assert result["outputs"][0]["status"] == "QUANT_SNAPSHOT_LINKED"
    assert result["outputs"][1]["status"] == "SOURCE_LINKED"
    assert result["outputs"][0]["semantic_fact_check"] is False
    assert "påstår inte" in result["explanation_sv"]


def test_grounding_fails_open_to_not_verifiable() -> None:
    result = build_decision_grounding(
        decision={},
        intelligence_outputs=[
            {"role": "macro", "provider": "anthropic"},
        ],
    )

    assert result["linked_output_count"] == 0
    assert result["outputs"][0]["status"] == "NOT_VERIFIABLE"
