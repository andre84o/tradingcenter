from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
from typing import Any


MARKET_INTEL_SNAPSHOT_VERSION = "market-intel-snapshot-v1"
MARKET_INTEL_CONTENT_FINGERPRINT_VERSION = "market-intel-content-v1"

# Per-cycle bookkeeping fields that change on every worker poll even when the
# underlying news/macro evidence is identical. They remain part of the
# immutable snapshot fingerprint; only the content fingerprint ignores them.
_VOLATILE_NEWS_FIELDS = frozenset(
    {"generated_at", "source_status", "summary"}
)


def _json_safe(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, dict):
        return {
            str(key): _json_safe(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def _fingerprint(value: Any) -> str:
    payload = json.dumps(
        _json_safe(value),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return sha256(payload.encode("utf-8")).hexdigest()


def _source_manifest(
    *,
    news_context: dict[str, Any],
    macro_context: dict[str, Any],
    available_at: datetime,
) -> list[dict[str, Any]]:
    manifest: list[dict[str, Any]] = []
    for event in news_context.get("events") or []:
        if not isinstance(event, dict):
            continue
        provider = str(event.get("source") or "unknown")
        source_id = str(
            event.get("url")
            or event.get("headline")
            or provider
        )
        manifest.append(
            {
                "kind": "market_event",
                "provider": provider,
                "source_id": source_id[:1000],
                "source_timestamp": event.get("event_time"),
                "available_at": available_at,
            }
        )

    series = macro_context.get("series") or {}
    if isinstance(series, dict):
        for series_id, item in sorted(series.items()):
            if not isinstance(item, dict):
                continue
            manifest.append(
                {
                    "kind": "macro_series",
                    "provider": str(
                        macro_context.get("provider") or "fred"
                    ),
                    "source_id": str(series_id),
                    "source_timestamp": item.get("date"),
                    "available_at": available_at,
                    "source_url": item.get("source_url"),
                }
            )
    return manifest


def snapshot_content_fingerprint(
    snapshot: dict[str, Any] | None,
) -> str | None:
    """Fingerprint the evidence content of a snapshot.

    ``snapshot_fingerprint`` binds observed_at/available_at, so two snapshots
    with identical news/macro evidence never share it. Consumers that only
    care about evidence content (for example the Macro cache) use this
    timestamp-free fingerprint instead. The FRED as-of date is retained so a
    cached interpretation never crosses a point-in-time vintage boundary.
    """
    if not isinstance(snapshot, dict):
        return None
    news = snapshot.get("news_context")
    macro = snapshot.get("macro_context")
    if not isinstance(news, dict) or not isinstance(macro, dict):
        return None
    content = {
        "content_fingerprint_version": (
            MARKET_INTEL_CONTENT_FINGERPRINT_VERSION
        ),
        "schema_version": snapshot.get("schema_version"),
        "symbols": sorted(
            str(item).strip().upper()
            for item in (snapshot.get("symbols") or [])
            if str(item).strip()
        ),
        "news_context": {
            key: value
            for key, value in news.items()
            if key not in _VOLATILE_NEWS_FIELDS
        },
        "macro_context": dict(macro),
    }
    return _fingerprint(content)


def build_market_intelligence_snapshot(
    *,
    symbols: list[str],
    news_context: dict[str, Any],
    macro_context: dict[str, Any],
    observed_at: datetime | None = None,
    available_at: datetime | None = None,
) -> dict[str, Any]:
    observed = (
        observed_at or datetime.now(timezone.utc)
    ).astimezone(timezone.utc)
    available = (
        available_at or observed
    ).astimezone(timezone.utc)
    if available < observed:
        raise ValueError(
            "market intelligence available_at cannot precede observed_at"
        )

    normalized_symbols = sorted(
        {
            str(symbol).strip().upper()
            for symbol in symbols
            if str(symbol).strip()
        }
    )
    manifest = _source_manifest(
        news_context=news_context,
        macro_context=macro_context,
        available_at=available,
    )
    canonical = {
        "schema_version": MARKET_INTEL_SNAPSHOT_VERSION,
        "observed_at": observed,
        "available_at": available,
        "symbols": normalized_symbols,
        "source_manifest": manifest,
        "news_context": dict(news_context),
        "macro_context": dict(macro_context),
    }
    return {
        **_json_safe(canonical),
        "snapshot_fingerprint": _fingerprint(canonical),
        "authority": {
            "execution_authority": False,
            "paper_mutation_authority": False,
            "risk_guard_mutation_authority": False,
            "promotion_authority": False,
            "live_execution_authority": False,
        },
    }
