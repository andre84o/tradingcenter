from __future__ import annotations

from typing import Any


_NOTICE_STATES = {
    "attention",
    "working",
    "done",
    "blocked",
    "info",
}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _feature_name(value: Any) -> str:
    raw = _text(value)
    if not raw:
        return "den här funktionen"

    known_upper = {
        "rsi",
        "macd",
        "vwap",
        "atr",
        "ema",
        "sma",
        "ohlcv",
        "poc",
    }
    words = raw.replace("-", "_").split("_")
    formatted: list[str] = []
    for word in words:
        token = word.strip()
        if not token:
            continue
        formatted.append(
            token.upper()
            if token.lower() in known_upper
            else token
        )
    return " ".join(formatted) or raw


def _source_label(row: dict[str, Any]) -> str | None:
    for key in (
        "source_title",
        "original_filename",
        "candidate_title",
    ):
        value = _text(row.get(key))
        if value:
            return value
    source_type = _text(row.get("source_type"))
    if source_type == "youtube":
        return "YouTube-källa"
    if source_type:
        return "Research-källa"
    return None


def _notice(
    *,
    row: dict[str, Any],
    state: str,
    requires_operator_action: bool,
    message_sv: str,
    message_en: str,
) -> dict[str, Any]:
    if state not in _NOTICE_STATES:
        raise ValueError(f"Unsupported capability notice state: {state}")

    candidate_id = _text(row.get("candidate_id"))
    feature_key = _text(
        row.get("normalized_feature_key")
        or row.get("feature_key")
    )
    updated_at = (
        row.get("generation_created_at")
        or row.get("approval_created_at")
        or row.get("decision_created_at")
        or row.get("last_seen_at")
        or row.get("first_seen_at")
    )

    return {
        "id": f"{candidate_id}:{feature_key}",
        "candidate_id": candidate_id or None,
        "feature_key": feature_key,
        "feature_name": _feature_name(feature_key),
        "source_id": (
            _text(row.get("research_source_id")) or None
        ),
        "source_label": _source_label(row),
        "state": state,
        "requires_operator_action": requires_operator_action,
        "message_sv": message_sv,
        "message_en": message_en,
        "updated_at": updated_at,
    }


def build_capability_dashboard_notice(
    row: dict[str, Any],
) -> dict[str, Any]:
    feature = _feature_name(
        row.get("normalized_feature_key")
        or row.get("feature_key")
    )
    gap_domain = _text(row.get("gap_domain"))
    gap_code = _text(row.get("gap_code"))
    gap_status = _text(row.get("gap_status"))
    disposition = _text(row.get("build_disposition"))
    next_action = _text(
        row.get("requested_action")
        or row.get("next_action")
    )
    approval_status = _text(row.get("approval_status"))
    generation_status = _text(row.get("generation_status"))

    if generation_status == "GENERATED_VERIFIED":
        return _notice(
            row=row,
            state="done",
            requires_operator_action=False,
            message_sv=(
                f"Systemet saknade {feature} och har byggt och "
                "verifierat den för Research. Du behöver inte göra något."
            ),
            message_en=(
                f"The system was missing {feature} and has built and "
                "verified it for Research. No action is needed from you."
            ),
        )

    if approval_status == "OPERATOR_REJECTED":
        return _notice(
            row=row,
            state="blocked",
            requires_operator_action=False,
            message_sv=(
                f"Arbetet med {feature} stoppades efter ditt beslut. "
                "Researchen går inte vidare med den delen."
            ),
            message_en=(
                f"Work on {feature} was stopped after your decision. "
                "Research will not continue with that part."
            ),
        )

    if approval_status == "OPERATOR_APPROVED":
        return _notice(
            row=row,
            state="working",
            requires_operator_action=False,
            message_sv=(
                f"Du har godkänt åtgärden för {feature}. Systemet "
                "hanterar nästa Research-steg."
            ),
            message_en=(
                f"You approved the action for {feature}. The system is "
                "handling the next Research step."
            ),
        )

    if approval_status == "PENDING_OPERATOR_APPROVAL":
        if next_action == "CONNECT_EXTERNAL_DATA":
            sv = (
                f"Idén kräver {feature}, men den datan finns inte i "
                "systemet. Du behöver godkänna en extern datakälla innan "
                "Research kan fortsätta."
            )
            en = (
                f"The idea requires {feature}, but that data is not "
                "available in the system. You need to approve an external "
                "data source before Research can continue."
            )
        elif next_action == "DESIGN_NEW_PRIMITIVE":
            sv = (
                f"Idén kräver {feature}, men systemet saknar en "
                "grundfunktion som behövs för att bygga den. Det kräver "
                "ditt godkännande."
            )
            en = (
                f"The idea requires {feature}, but the system is missing "
                "a core building block needed to create it. Your approval "
                "is required."
            )
        elif next_action == "REVIEW_FEATURE_SPEC":
            sv = (
                f"Idén använder {feature}, men beskrivningen är inte "
                "tillräckligt säker för automatisk byggning. Den behöver "
                "granskas innan Research kan fortsätta."
            )
            en = (
                f"The idea uses {feature}, but the description is not "
                "safe enough for automatic generation. It needs review "
                "before Research can continue."
            )
        else:
            sv = (
                f"Systemet behöver ett beslut från dig om {feature} "
                "innan Research kan fortsätta."
            )
            en = (
                f"The system needs a decision from you about {feature} "
                "before Research can continue."
            )
        return _notice(
            row=row,
            state="attention",
            requires_operator_action=True,
            message_sv=sv,
            message_en=en,
        )

    if disposition == "INTERNAL_FIX" or gap_domain == "internal_defect":
        return _notice(
            row=row,
            state="attention",
            requires_operator_action=True,
            message_sv=(
                f"Systemet hittade ett internt fel kring {feature}. "
                "Koden behöver rättas innan den här idén kan testas."
            ),
            message_en=(
                f"The system found an internal problem around {feature}. "
                "The code needs to be fixed before this idea can be tested."
            ),
        )

    if gap_code == "SOURCE_PARAMETER_MISSING":
        return _notice(
            row=row,
            state="working",
            requires_operator_action=False,
            message_sv=(
                f"Källan nämner {feature}, men saknar tillräckliga "
                "parametrar. Systemet behöver läsa om källan innan den "
                "kan testas."
            ),
            message_en=(
                f"The source mentions {feature}, but does not provide "
                "enough parameters. The system needs to re-read the "
                "source before it can be tested."
            ),
        )

    if (
        gap_code == "PATTERN_DEFINITION_MISSING"
        or next_action == "DEFINE_DETERMINISTIC_CONCEPT"
    ):
        return _notice(
            row=row,
            state="attention",
            requires_operator_action=True,
            message_sv=(
                f"Källan använder {feature}, men regeln är för otydligt "
                "definierad. En exakt definition behövs innan den kan testas."
            ),
            message_en=(
                f"The source uses {feature}, but the rule is too vague. "
                "An exact definition is needed before it can be tested."
            ),
        )

    if disposition == "AUTO_BUILDABLE":
        return _notice(
            row=row,
            state="working",
            requires_operator_action=False,
            message_sv=(
                f"Systemet saknar {feature}, men kan bygga den "
                "automatiskt för Research. Du behöver inte göra något."
            ),
            message_en=(
                f"The system is missing {feature}, but can build it "
                "automatically for Research. No action is needed from you."
            ),
        )

    if (
        disposition == "NO_ACTION"
        or gap_domain == "resolved"
        or gap_status.startswith("resolved_")
    ):
        return _notice(
            row=row,
            state="done",
            requires_operator_action=False,
            message_sv=(
                f"Behovet av {feature} är löst och Research kan använda den."
            ),
            message_en=(
                f"The need for {feature} is resolved and Research can use it."
            ),
        )

    if disposition == "CANNOT_BUILD":
        return _notice(
            row=row,
            state="blocked",
            requires_operator_action=True,
            message_sv=(
                f"Researchen behöver {feature}, men systemet kan inte "
                "bygga den säkert med informationen som finns nu."
            ),
            message_en=(
                f"Research needs {feature}, but the system cannot build "
                "it safely with the information currently available."
            ),
        )

    return _notice(
        row=row,
        state="info",
        requires_operator_action=False,
        message_sv=(
            f"Researchen behöver {feature}. Systemet har registrerat "
            "behovet och avgör nästa säkra steg."
        ),
        message_en=(
            f"Research needs {feature}. The system has recorded the need "
            "and is determining the next safe step."
        ),
    )


def build_capability_dashboard_summary(
    notices: list[dict[str, Any]],
) -> dict[str, int]:
    summary = {
        "total": len(notices),
        "needs_attention": 0,
        "system_working": 0,
        "done": 0,
        "blocked": 0,
    }
    for notice in notices:
        state = _text(notice.get("state"))
        if bool(notice.get("requires_operator_action")):
            summary["needs_attention"] += 1
        if state == "working":
            summary["system_working"] += 1
        elif state == "done":
            summary["done"] += 1
        elif state == "blocked":
            summary["blocked"] += 1
    return summary
