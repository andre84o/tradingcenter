from app.services.seed_genome_capability import (
    CONTRACT_VERSION,
    build_seed_genome_capability_statuses,
)


def _audit() -> dict:
    return {
        "components": {
            "quant": {"contribution_available": True},
            "macro": {"contribution_available": True},
            "news": {"contribution_available": False},
            "chief": {"contribution_available": False},
        },
        "genomes": [
            {
                "lineage": "momentum-day",
                "buy_reachable": True,
                "reachability_status": "CURRENTLY_REACHABLE",
                "entry_threshold": 0.26,
                "max_reachable_buy_score": 0.5625,
                "current_state_max_score": 0.46875,
                "required_quant_score": 0.5546666667,
                "required_macro_state": "current",
                "blocking_components": ["news"],
            },
            {
                "lineage": "balanced-day",
                "buy_reachable": True,
                "reachability_status": "CURRENTLY_UNREACHABLE",
                "entry_threshold": 0.34,
                "max_reachable_buy_score": 0.4594594595,
                "current_state_max_score": 0.2702702703,
                "required_quant_score": 1.258,
                "required_macro_state": "bullish_or_risk_on",
                "blocking_components": ["news"],
            },
            {
                "lineage": "news-reactive-day",
                "buy_reachable": True,
                "reachability_status": "CURRENTLY_UNREACHABLE",
                "entry_threshold": 0.31,
                "max_reachable_buy_score": 0.3513513514,
                "current_state_max_score": 0.1891891892,
                "required_quant_score": 1.6385714286,
                "required_macro_state": "bullish_or_risk_on",
                "blocking_components": ["news"],
            },
            {
                "lineage": "conservative-day",
                "buy_reachable": False,
                "reachability_status": "STRUCTURALLY_UNREACHABLE",
                "entry_threshold": 0.48,
                "max_reachable_buy_score": 0.4411764706,
                "current_state_max_score": 0.2941176471,
                "required_quant_score": 1.632,
                "required_macro_state": "insufficient_even_bullish",
                "blocking_components": ["news"],
            },
            {
                "lineage": "macro-swing",
                "buy_reachable": True,
                "reachability_status": "CURRENTLY_UNREACHABLE",
                "entry_threshold": 0.30,
                "max_reachable_buy_score": 0.575,
                "current_state_max_score": 0.15,
                "required_quant_score": 2.0,
                "required_macro_state": "bullish_or_risk_on",
                "blocking_components": ["news"],
            },
        ],
    }


def _by_lineage(rows: list[dict]) -> dict[str, dict]:
    return {row["lineage"]: row for row in rows}


def test_seed_capability_statuses_map_runtime_to_ui_states() -> None:
    rows = build_seed_genome_capability_statuses(_audit())
    by_lineage = _by_lineage(rows)

    assert by_lineage["momentum-day"]["status"] == "READY"
    assert (
        by_lineage["balanced-day"]["status"]
        == "CURRENTLY_UNREACHABLE"
    )
    assert (
        by_lineage["macro-swing"]["status"]
        == "CURRENTLY_UNREACHABLE"
    )

    news = by_lineage["news-reactive-day"]
    assert news["status"] == "INCOMPATIBLE_WITH_RUNTIME"
    assert news["missing_required_components"] == ["news"]
    assert news["reason_code"] == "required_component_unavailable"

    conservative = by_lineage["conservative-day"]
    assert conservative["status"] == "INCOMPATIBLE_WITH_RUNTIME"
    assert conservative["missing_required_components"] == ["news"]
    assert conservative["max_reachable_buy_score"] < (
        conservative["entry_threshold"]
    )


def test_contract_declares_required_and_optional_components() -> None:
    rows = _by_lineage(
        build_seed_genome_capability_statuses(_audit())
    )

    assert rows["momentum-day"]["required_components"] == ["quant"]
    assert rows["balanced-day"]["required_components"] == [
        "quant",
        "macro",
    ]
    assert rows["news-reactive-day"]["required_components"] == [
        "quant",
        "news",
    ]
    assert rows["conservative-day"]["required_components"] == [
        "quant",
        "macro",
        "news",
    ]
    assert rows["macro-swing"]["required_components"] == [
        "quant",
        "macro",
    ]
    assert all(
        row["contract_version"] == CONTRACT_VERSION
        for row in rows.values()
    )


def test_structural_unreachability_is_incompatible_without_missing_required() -> None:
    audit = _audit()
    audit["components"]["news"]["contribution_available"] = True
    conservative = next(
        row
        for row in audit["genomes"]
        if row["lineage"] == "conservative-day"
    )
    conservative["blocking_components"] = []

    rows = _by_lineage(
        build_seed_genome_capability_statuses(audit)
    )
    status = rows["conservative-day"]

    assert status["missing_required_components"] == []
    assert status["status"] == "INCOMPATIBLE_WITH_RUNTIME"
    assert status["reason_code"] == (
        "buy_threshold_structurally_unreachable"
    )


def test_statuses_have_zero_execution_authority() -> None:
    for row in build_seed_genome_capability_statuses(_audit()):
        assert row["authority"] == {
            "trade_decision": False,
            "paper": False,
            "live": False,
        }
