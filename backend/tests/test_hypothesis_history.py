from app.services.hypothesis_history import (
    evaluate_hypothesis_history_gate,
    prior_hypothesis_record,
)


def _selected(*, identity: str, rule_id: str, subject: str = "feature:x"):
    return {
        "hypothesis_seed": {
            "hypothesis_identity_fingerprint": identity,
            "rule_subject_key": subject,
            "rule_knowledge_item_ids": [rule_id],
            "context_knowledge_item_ids": ["context-1"],
        }
    }


def test_exact_hypothesis_same_evidence_is_duplicate_noop() -> None:
    selected = _selected(identity="a" * 64, rule_id="rule-1")
    prior = prior_hypothesis_record(
        selected_hypothesis=selected,
        run_id="run-1",
    )

    result = evaluate_hypothesis_history_gate(
        selected_hypothesis=selected,
        prior_hypotheses=[prior],
    )

    assert result["decision"] == "DUPLICATE_NOOP"
    assert result["allow_evolution"] is False
    assert result["matching_prior_run_ids"] == ["run-1"]


def test_exact_hypothesis_new_evidence_is_retest_eligible() -> None:
    old = _selected(identity="a" * 64, rule_id="rule-1")
    new = _selected(identity="a" * 64, rule_id="rule-2")
    prior = prior_hypothesis_record(selected_hypothesis=old)

    result = evaluate_hypothesis_history_gate(
        selected_hypothesis=new,
        prior_hypotheses=[prior],
    )

    assert result["decision"] == "RETEST_ELIGIBLE"
    assert result["allow_evolution"] is True


def test_same_subject_new_identity_is_variant() -> None:
    old = _selected(identity="a" * 64, rule_id="rule-1")
    new = _selected(identity="b" * 64, rule_id="rule-2")
    prior = prior_hypothesis_record(selected_hypothesis=old)

    result = evaluate_hypothesis_history_gate(
        selected_hypothesis=new,
        prior_hypotheses=[prior],
    )

    assert result["decision"] == "VARIANT"
    assert result["allow_evolution"] is True
