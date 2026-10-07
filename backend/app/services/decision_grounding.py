from __future__ import annotations

from typing import Any


DECISION_GROUNDING_VERSION = "decision-grounding-v1"


def build_decision_grounding(
    *,
    decision: dict[str, Any],
    intelligence_outputs: list[dict[str, Any]],
) -> dict[str, Any]:
    quant_ids = decision.get("intelligence_quant_snapshot_ids") or []
    if not isinstance(quant_ids, list):
        quant_ids = []
    source_manifest = (
        decision.get("market_intelligence_snapshot_source_manifest") or []
    )
    if not isinstance(source_manifest, list):
        source_manifest = []
    market_snapshot_id = decision.get("market_intelligence_snapshot_id")

    rows: list[dict[str, Any]] = []
    for output in intelligence_outputs:
        role = str(output.get("role") or "unknown").lower()
        source_urls = output.get("source_urls") or []
        if not isinstance(source_urls, list):
            source_urls = []

        if role == "quant" and quant_ids:
            status = "QUANT_SNAPSHOT_LINKED"
            explanation = (
                f"AI-rollen {role} är kopplad till "
                f"{len(quant_ids)} sparade quant-snapshots."
            )
            evidence = [
                f"quant_snapshot:{value}"
                for value in quant_ids
            ]
        elif role in {"macro", "news"} and (
            market_snapshot_id or source_manifest or source_urls
        ):
            status = "SOURCE_LINKED"
            source_count = max(len(source_manifest), len(source_urls))
            explanation = (
                f"AI-rollen {role} är kopplad till sparad "
                f"marknads-/källproveniens ({source_count} källreferenser)."
            )
            evidence = [
                f"market_intelligence_snapshot:{market_snapshot_id}"
            ] if market_snapshot_id else []
        elif role in {"critic", "synthesis"} and (
            quant_ids or market_snapshot_id
        ):
            status = "RUNTIME_CONTEXT_LINKED"
            explanation = (
                f"AI-rollen {role} är kopplad till den sparade "
                "runtime-kontext som användes i samma Intelligence Run."
            )
            evidence = []
            if quant_ids:
                evidence.append("quant_context")
            if market_snapshot_id:
                evidence.append(
                    f"market_intelligence_snapshot:{market_snapshot_id}"
                )
        else:
            status = "NOT_VERIFIABLE"
            explanation = (
                f"AI-rollen {role} saknar tillräcklig sparad "
                "källkoppling för verifiering i denna provenance-version."
            )
            evidence = []

        rows.append(
            {
                "role": role,
                "provider": output.get("provider"),
                "model": output.get("model"),
                "status": status,
                "explanation_sv": explanation,
                "evidence_refs": evidence,
                "semantic_fact_check": False,
            }
        )

    linked = sum(
        1 for row in rows
        if row["status"] != "NOT_VERIFIABLE"
    )
    total = len(rows)
    if total:
        summary = (
            f"{linked} av {total} AI-utdata är kopplade till sparade "
            "quant-/marknadskällor. Kopplingen visar vilken data AI:n "
            "hade tillgång till, men påstår inte att varje AI-påstående "
            "är semantiskt faktagranskat."
        )
    else:
        summary = "Ingen AI-utdata är länkad till beslutet."

    return {
        "version": DECISION_GROUNDING_VERSION,
        "verification_scope": (
            "provenance_linkage_not_semantic_fact_check_v1"
        ),
        "linked_output_count": linked,
        "output_count": total,
        "explanation_sv": summary,
        "outputs": rows,
        "authority": {
            "observational_only": True,
            "decision_effect": False,
            "risk_guard_mutation": False,
            "paper_mutation": False,
            "live_execution": False,
        },
    }


__all__ = [
    "DECISION_GROUNDING_VERSION",
    "build_decision_grounding",
]
