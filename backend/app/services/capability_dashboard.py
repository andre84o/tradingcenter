from __future__ import annotations

from datetime import datetime
from typing import Any


_NOTICE_STATES = {
    "decision",
    "definition",
    "working",
    "internal",
    "done",
}

_STATE_PRIORITY = {
    "decision": 0,
    "definition": 1,
    "internal": 2,
    "working": 3,
    "done": 4,
}

_FEATURE_LABELS_SV = {
    "price settles beyond pattern": "pris stänger utanför mönstret",
    "flag origin stop level": "stoppnivå vid flaggans start",
    "resistance retest as support": "återtest av motstånd som stöd",
    "head and shoulders pattern": "huvud-och-axlar-mönster",
    "confirmed symmetrical triangle breakout": (
        "bekräftat utbrott ur symmetrisk triangel"
    ),
    "major multi year resistance level": (
        "större flerårig motståndsnivå"
    ),
    "repeated resistance rejection history": (
        "upprepade avvisningar vid motstånd"
    ),
    "neckline retest rejection": "avvisning vid återtest av neckline",
    "bull trap reversal confirmation": (
        "bekräftelse av vändning efter bull trap"
    ),
    "major resistance zone upper": (
        "övre gräns i större motståndszon"
    ),
    "major resistance level": "större motståndsnivå",
    "price at major resistance": "pris vid större motstånd",
    "measured move target reached": "uppmätt kursmål nått",
    "handle breakout": "utbrott ur handtaget",
    "new support level": "ny stödnivå",
    "price at resistance": "pris vid motstånd",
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


def _feature_name_sv(value: Any) -> str:
    base = _feature_name(value)
    translated = _FEATURE_LABELS_SV.get(base.lower())
    return translated or base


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


def _updated_at(row: dict[str, Any]) -> Any:
    return (
        row.get("generation_created_at")
        or row.get("approval_created_at")
        or row.get("decision_created_at")
        or row.get("last_seen_at")
        or row.get("first_seen_at")
    )


def _timestamp(value: Any) -> float:
    if isinstance(value, datetime):
        return value.timestamp()
    text = _text(value)
    if not text:
        return 0.0
    try:
        return datetime.fromisoformat(
            text.replace("Z", "+00:00")
        ).timestamp()
    except ValueError:
        return 0.0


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
    source_label = _source_label(row)

    return {
        "id": f"{candidate_id}:{feature_key}",
        "candidate_id": candidate_id or None,
        "feature_key": feature_key,
        "feature_name": _feature_name(feature_key),
        "feature_name_sv": _feature_name_sv(feature_key),
        "source_id": (
            _text(row.get("research_source_id")) or None
        ),
        "source_label": source_label,
        "source_labels": [source_label] if source_label else [],
        "occurrence_count": 1,
        "state": state,
        "requires_operator_action": requires_operator_action,
        "message_sv": message_sv,
        "message_en": message_en,
        "updated_at": _updated_at(row),
    }


def build_capability_dashboard_notice(
    row: dict[str, Any],
) -> dict[str, Any]:
    feature = _feature_name(
        row.get("normalized_feature_key")
        or row.get("feature_key")
    )
    feature_sv = _feature_name_sv(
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
                f"Systemet saknade {feature_sv} och har byggt och "
                "verifierat funktionen för Research."
            ),
            message_en=(
                f"The system was missing {feature} and has built and "
                "verified it for Research."
            ),
        )

    if approval_status == "OPERATOR_REJECTED":
        return _notice(
            row=row,
            state="done",
            requires_operator_action=False,
            message_sv=(
                f"Arbetet med {feature_sv} stoppades efter ditt beslut. "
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
                f"Åtgärden för {feature_sv} är godkänd. Systemet "
                "hanterar nästa Research-steg."
            ),
            message_en=(
                f"The action for {feature} is approved. The system is "
                "handling the next Research step."
            ),
        )

    if gap_code == "PATTERN_DEFINITION_MISSING" or (
        next_action == "DEFINE_DETERMINISTIC_CONCEPT"
    ):
        return _notice(
            row=row,
            state="definition",
            requires_operator_action=False,
            message_sv=(
                "Systemet saknar en exakt och testbar definition för hur "
                "begreppet ska identifieras."
            ),
            message_en=(
                f"Research uses {feature}, but the concept does not yet "
                "have an exact, testable definition."
            ),
        )

    if approval_status == "PENDING_OPERATOR_APPROVAL":
        if next_action == "CONNECT_EXTERNAL_DATA":
            sv = (
                f"Researchen kräver {feature_sv}, men datan finns inte i "
                "systemet. Du behöver godkänna en extern datakälla."
            )
            en = (
                f"Research requires {feature}, but that data is not "
                "available in the system. You need to approve an external "
                "data source."
            )
        elif next_action == "DESIGN_NEW_PRIMITIVE":
            sv = (
                f"Researchen kräver {feature_sv}, men systemet saknar en "
                "grundfunktion som behövs för att bygga den. Ditt beslut "
                "behövs innan arbetet går vidare."
            )
            en = (
                f"Research requires {feature}, but the system is missing "
                "a core building block. Your decision is required before "
                "work can continue."
            )
        elif next_action == "REVIEW_FEATURE_SPEC":
            sv = (
                f"Beskrivningen av {feature_sv} är inte tillräckligt "
                "säker för automatisk byggning och behöver granskas."
            )
            en = (
                f"The description of {feature} is not safe enough for "
                "automatic generation and needs review."
            )
        else:
            sv = (
                f"Systemet behöver ditt beslut om {feature_sv} innan "
                "Research kan fortsätta."
            )
            en = (
                f"The system needs your decision about {feature} before "
                "Research can continue."
            )
        return _notice(
            row=row,
            state="decision",
            requires_operator_action=True,
            message_sv=sv,
            message_en=en,
        )

    if disposition == "INTERNAL_FIX" or gap_domain == "internal_defect":
        return _notice(
            row=row,
            state="internal",
            requires_operator_action=False,
            message_sv=(
                "Systemet har hittat ett internt kodfel som blockerar "
                "den här Research-funktionen. Koden behöver rättas innan "
                "idén kan testas."
            ),
            message_en=(
                f"The system found an internal problem around {feature}. "
                "The code needs to be fixed before the idea can be tested."
            ),
        )

    if gap_code == "SOURCE_PARAMETER_MISSING":
        return _notice(
            row=row,
            state="working",
            requires_operator_action=False,
            message_sv=(
                f"Källan nämner {feature_sv}, men saknar tillräckliga "
                "parametrar. Systemet behöver läsa om källan."
            ),
            message_en=(
                f"The source mentions {feature}, but does not provide "
                "enough parameters. The system needs to re-read the source."
            ),
        )

    if disposition == "AUTO_BUILDABLE":
        return _notice(
            row=row,
            state="working",
            requires_operator_action=False,
            message_sv=(
                f"Systemet saknar {feature_sv}, men kan bygga funktionen "
                "automatiskt för Research."
            ),
            message_en=(
                f"The system is missing {feature}, but can build it "
                "automatically for Research."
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
                f"Behovet av {feature_sv} är löst och Research kan "
                "använda funktionen."
            ),
            message_en=(
                f"The need for {feature} is resolved and Research can use it."
            ),
        )

    if disposition == "CANNOT_BUILD":
        return _notice(
            row=row,
            state="decision",
            requires_operator_action=True,
            message_sv=(
                "Systemet kan inte bygga den här Research-funktionen "
                "säkert med informationen som finns nu. Ett beslut eller "
                "tydligare underlag behövs innan arbetet kan fortsätta."
            ),
            message_en=(
                f"Research needs {feature}, but the system cannot build "
                "it safely with the information currently available."
            ),
        )

    return _notice(
        row=row,
        state="working",
        requires_operator_action=False,
        message_sv=(
            "Systemet har registrerat behovet och avgör nästa säkra "
            "Research-steg automatiskt."
        ),
        message_en=(
            f"Research needs {feature}. The system has recorded the need "
            "and is determining the next safe step."
        ),
    )


def build_capability_dashboard_notices(
    rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}

    for row in rows:
        notice = build_capability_dashboard_notice(row)
        key = _text(notice.get("feature_key"))
        if not key:
            key = _text(notice.get("id"))

        existing = grouped.get(key)
        if existing is None:
            grouped[key] = {
                **notice,
                "id": f"feature:{key}",
            }
            continue

        existing["occurrence_count"] = int(
            existing.get("occurrence_count") or 1
        ) + 1

        labels = list(existing.get("source_labels") or [])
        for label in notice.get("source_labels") or []:
            if label not in labels:
                labels.append(label)
        existing["source_labels"] = labels
        existing["source_label"] = labels[0] if labels else None

        current_state = _text(existing.get("state"))
        incoming_state = _text(notice.get("state"))
        current_rank = _STATE_PRIORITY.get(current_state, 99)
        incoming_rank = _STATE_PRIORITY.get(incoming_state, 99)
        replace = incoming_rank < current_rank
        if incoming_rank == current_rank:
            replace = _timestamp(notice.get("updated_at")) > _timestamp(
                existing.get("updated_at")
            )

        if replace:
            preserved_count = existing["occurrence_count"]
            preserved_labels = existing["source_labels"]
            grouped[key] = {
                **notice,
                "id": f"feature:{key}",
                "occurrence_count": preserved_count,
                "source_labels": preserved_labels,
                "source_label": (
                    preserved_labels[0]
                    if preserved_labels
                    else None
                ),
            }
        elif _timestamp(notice.get("updated_at")) > _timestamp(
            existing.get("updated_at")
        ):
            existing["updated_at"] = notice.get("updated_at")

    return sorted(
        grouped.values(),
        key=lambda notice: (
            _STATE_PRIORITY.get(_text(notice.get("state")), 99),
            -_timestamp(notice.get("updated_at")),
            _text(notice.get("feature_name_sv")).lower(),
        ),
    )


def build_capability_dashboard_summary(
    notices: list[dict[str, Any]],
) -> dict[str, int]:
    summary = {
        "total": len(notices),
        "needs_decision": 0,
        "needs_definition": 0,
        "system_working": 0,
        "internal_error": 0,
        "done": 0,
    }
    for notice in notices:
        state = _text(notice.get("state"))
        if state == "decision":
            summary["needs_decision"] += 1
        elif state == "definition":
            summary["needs_definition"] += 1
        elif state == "working":
            summary["system_working"] += 1
        elif state == "internal":
            summary["internal_error"] += 1
        elif state == "done":
            summary["done"] += 1
    return summary
