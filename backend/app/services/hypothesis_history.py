from __future__ import annotations

from typing import Any

from app.services.knowledge_bank import canonical_fingerprint


HYPOTHESIS_HISTORY_GATE_VERSION = "hypothesis-history-dedup-retest-v1"


def hypothesis_evidence_fingerprint(
    seed: dict[str, Any] | None,
) -> str:
    seed = seed if isinstance(seed, dict) else {}
    rule_ids = sorted({
        str(value).strip()
        for value in (seed.get("rule_knowledge_item_ids") or [])
        if str(value or "").strip()
    })
    context_ids = sorted({
        str(value).strip()
        for value in (seed.get("context_knowledge_item_ids") or [])
        if str(value or "").strip()
    })
    return canonical_fingerprint(
        {
            "rule_knowledge_item_ids": rule_ids,
            "context_knowledge_item_ids": context_ids,
        }
    )


def prior_hypothesis_record(
    *,
    selected_hypothesis: dict[str, Any],
    run_id: str | None = None,
    trigger_id: int | None = None,
    trigger_fingerprint: str | None = None,
    synthesis_fingerprint: str | None = None,
) -> dict[str, Any]:
    seed = selected_hypothesis.get("hypothesis_seed")
    seed = seed if isinstance(seed, dict) else {}
    return {
        "run_id": run_id,
        "trigger_id": trigger_id,
        "trigger_fingerprint": trigger_fingerprint,
        "synthesis_fingerprint": synthesis_fingerprint,
        "hypothesis_identity_fingerprint": str(
            seed.get("hypothesis_identity_fingerprint") or ""
        ).strip(),
        "rule_subject_key": str(
            seed.get("rule_subject_key") or ""
        ).strip(),
        "evidence_fingerprint": hypothesis_evidence_fingerprint(seed),
    }


def evaluate_hypothesis_history_gate(
    *,
    selected_hypothesis: dict[str, Any] | None,
    prior_hypotheses: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    authority = {
        "candidate_creation": False,
        "automatic_test_start": False,
        "paper_mutation": False,
        "risk_guard_mutation": False,
        "promotion": False,
        "live_execution": False,
    }
    if not isinstance(selected_hypothesis, dict):
        return {
            "version": HYPOTHESIS_HISTORY_GATE_VERSION,
            "decision": "NO_SELECTION",
            "allow_evolution": False,
            "reason": "no_selected_hypothesis",
            "matching_prior_count": 0,
            "matching_prior_run_ids": [],
            "authority": authority,
        }

    current = prior_hypothesis_record(
        selected_hypothesis=selected_hypothesis
    )
    identity = current["hypothesis_identity_fingerprint"]
    subject = current["rule_subject_key"]
    evidence = current["evidence_fingerprint"]
    prior = [
        row for row in (prior_hypotheses or [])
        if isinstance(row, dict)
    ]

    exact = [
        row for row in prior
        if str(row.get("hypothesis_identity_fingerprint") or "").strip()
        == identity
    ]
    exact_evidence = [
        row for row in exact
        if str(row.get("evidence_fingerprint") or "").strip()
        == evidence
    ]
    subject_matches = [
        row for row in prior
        if str(row.get("rule_subject_key") or "").strip() == subject
    ]

    if exact_evidence:
        decision = "DUPLICATE_NOOP"
        allow = False
        reason = "same_hypothesis_same_persisted_evidence"
        matches = exact_evidence
    elif exact:
        decision = "RETEST_ELIGIBLE"
        allow = True
        reason = "same_hypothesis_new_evidence"
        matches = exact
    elif subject_matches:
        decision = "VARIANT"
        allow = True
        reason = "same_rule_subject_new_hypothesis_identity"
        matches = subject_matches
    else:
        decision = "NOVEL"
        allow = True
        reason = "new_hypothesis_identity"

        matches = []

    return {
        "version": HYPOTHESIS_HISTORY_GATE_VERSION,
        "decision": decision,
        "allow_evolution": allow,
        "reason": reason,
        "hypothesis_identity_fingerprint": identity,
        "rule_subject_key": subject,
        "evidence_fingerprint": evidence,
        "matching_prior_count": len(matches),
        "matching_prior_run_ids": sorted({
            str(row.get("run_id"))
            for row in matches
            if row.get("run_id")
        }),
        "authority": authority,
    }


__all__ = [
    "HYPOTHESIS_HISTORY_GATE_VERSION",
    "evaluate_hypothesis_history_gate",
    "hypothesis_evidence_fingerprint",
    "prior_hypothesis_record",
]
