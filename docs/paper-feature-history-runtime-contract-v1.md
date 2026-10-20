# PAPER Feature History Runtime Contract v1

Status: **frozen contract; runtime provider implemented**

Update 2026-10-20: the provider now exists as
`build_paper_feature_history` in `backend/app/services/paper_feature_history.py`
and reports `PAPER_FEATURE_HISTORY_RUNTIME_CONTRACT_VERSION`. PAPER
`feature_history` support for `research_rule_spec_v1` Champions and the
Stateful Champion PAPER end-to-end test are implemented and tested (see the
README). The contract text below is unchanged and remains the boundary the
provider must satisfy; the original "not implemented" status referred to the
change that introduced this document.

This contract defines the boundary that the future PAPER `feature_history`
provider must satisfy before a history/stateful `research_rule_spec_v1`
Champion can execute. It grants no PAPER or LIVE authority by itself.

## Versions

- Runtime contract: `paper-feature-history-runtime-contract-v1`
- Feature history schema: `feature-history-schema-v1`
- Requirement manifest: `history-requirement-manifest-v1`
- Feature evaluation semantics remain versioned independently by
  `FEATURE_ENGINE_VERSION`.

## Cutoff and no-lookahead rule

The history cutoff is anchored to the Quant snapshot's
`source_candle_open_time`, never to a later worker/wall-clock timestamp.

For the timeframe being built, the newest eligible candle is the candle whose
`open_time` is equal to or earlier than that snapshot anchor. The provider
must not append a candle that became visible only after the snapshot used for
the decision was produced.

The provider must therefore fail closed when the relevant snapshot anchor is
missing, malformed or cannot be reconciled with the candle source.

## Requirement fingerprint

`history_requirement_fingerprint` describes **what candle history the
immutable Strategy Version requires**, not the identity of the Strategy
Version itself.

The canonical manifest contains:

- runtime contract version;
- feature-history schema version;
- feature-engine version;
- strategy type;
- sorted `timeframe_minutes -> required_bars` requirements.

Two Strategy Versions with identical history-input requirements may have the
same requirement fingerprint. Their separate immutable
`strategy_version_id` remains mandatory in PAPER authority and decision
audit.

## Feature-history schema

A runtime history payload is keyed by timeframe and contains the exact required
tail of closed candles for that timeframe. Before use, the future shared
builder/provider must verify:

1. candles are strictly chronological;
2. there are no timeframe gaps;
3. the exact required number of bars is available;
4. no selected candle lies beyond the Quant snapshot cutoff;
5. the source is reproducible through immutable/finalized candle provenance;
6. the schema and requirement fingerprints match the activated Strategy
   Version's expected values.

Any mismatch is fail-closed.

## Feature-history fingerprint

`feature_history_fingerprint` describes **the exact normalized candle history
that a specific decision received**. It is separate from
`history_requirement_fingerprint`, which describes what the Strategy Version
requires.

The fingerprint must be computed deterministically from the canonical
`feature-history-schema-v1` payload after cutoff, ordering, continuity and
required-bar validation have passed. The canonical fingerprint input must
include, for every selected timeframe and candle, the fields that affect
history evaluation plus enough provenance to identify the finalized source.
At minimum this includes:

- exchange/source identity;
- symbol;
- timeframe;
- candle `open_time`;
- canonical OHLC values;
- any additional candle fields consumed by the history engine;
- finalized/immutable provenance identity or version.

The fingerprint must not depend on mutable database row IDs, worker timing,
JSON insertion order or other operational metadata that does not change
evaluation semantics.

For the same Strategy Version, same finalized candle data, same Quant snapshot
anchor and same runtime/schema/engine versions, the resulting
`feature_history_fingerprint` must be identical in Historical Research and
PAPER.

A fingerprint mismatch during deterministic replay is an audit failure and
must never be silently accepted as equivalent history.

## PAPER decision audit and provenance

Every PAPER decision that evaluates a history/stateful Strategy Version must
persist enough metadata to reproduce and explain the exact history input
without storing a duplicate copy of every candle in every decision.

The decision audit must include at least:

- `strategy_version_id`;
- runtime contract version;
- `feature_engine_version`;
- `feature_history_schema_version`;
- `history_requirement_fingerprint`;
- `feature_history_fingerprint`;
- `feature_history_start_at`;
- `feature_history_end_at`;
- `feature_history_candle_count`;
- `feature_history_source`;
- `feature_history_build_duration_ms`;
- the Quant snapshot anchor(s) used to establish the cutoff.

For multi-timeframe history, start/end/count and snapshot anchors may be stored
per timeframe, provided the overall audit remains deterministic and
unambiguous.

The audit must reference immutable/finalized candle provenance rather than
assuming that `market_candles` or `historical_candles` will remain unchanged
forever. If the finalized source cannot reproduce the exact canonical
`feature_history` and its fingerprint, the decision is not considered fully
reproducible.

The audit path is observational only. Audit persistence must not grant
execution authority, change Risk Guard behavior or alter the strategy signal.

## Authority boundary

History availability does not create execution authority.

Only the exact `strategy_version_id` belonging to the current ACTIVE Champion
may receive PAPER history input. A research candidate, Challenger, stale
Champion, or merely history-compatible genome remains unauthorized.

LIVE authority remains false.

## Fail-closed reason vocabulary

The v1 contract reserves these reason codes for the shared builder/provider and
audit path:

- `missing_quant_source_candle_open_time`
- `invalid_history_requirement`
- `history_requirement_fingerprint_mismatch`
- `feature_history_schema_mismatch`
- `feature_history_source_not_reproducible`
- `feature_history_not_strictly_ordered`
- `feature_history_gap`
- `insufficient_feature_history`
- `feature_history_outside_snapshot_cutoff`
- `feature_history_fingerprint_mismatch`
- `strategy_version_mismatch`

The provider keeps `paper_feature_history_unavailable` as a runtime
fail-closed reason when the requesting agent is not the exact current ACTIVE
PAPER Champion. The former blanket activation incompatibility for every
history/stateful adapter is removed only after the focused verification matrix
and Stateful Champion PAPER E2E pass.

## Required verification matrix

Implementation is not complete merely because the provider can return candles.
Focused tests must prove all of the following:

1. the current/in-progress candle is never included;
2. a candle after the Quant snapshot cutoff is never included;
3. a gap inside the required window fails closed;
4. too few required candles fail closed;
5. out-of-order or duplicate candles fail closed;
6. a requirement-fingerprint mismatch fails closed;
7. a feature-history schema/version mismatch fails closed;
8. an unreproducible or mutable-only source fails closed;
9. a `feature_history_fingerprint` mismatch is detected;
10. a non-current, non-ACTIVE or wrong `strategy_version_id` cannot receive
    PAPER history authority;
11. history is not built for strategies that do not require it;
12. Historical Research and PAPER produce the same normalized
    `feature_history` and fingerprint for the same Strategy Version, same
    finalized candle data and same decision/snapshot anchor;
13. existing Historical Research no-lookahead behavior remains unchanged after
    moving history construction behind the shared builder.

These tests must be focused and deterministic. They must not require a large
walk-forward, expensive AI calls or changes to PAPER/LIVE configuration.

## Stateful Champion PAPER E2E acceptance test

The runtime change is not complete until a focused end-to-end test proves the
full controlled path:

```text
source-derived stateful research_rule_spec_v1
-> Historical Research validation using Shared Feature History Builder
-> immutable Strategy Version
-> Challenger
-> Champion
-> ACTIVE PAPER activation
-> PAPER Feature History Provider
-> strict Quant-snapshot cutoff
-> complete finalized feature_history
-> deterministic rule evaluation
-> Activation Authority Gate
-> existing Risk Guard
-> PAPER BUY/SELL execution
```

The E2E must explicitly prove that:

- the exact ACTIVE Champion `strategy_version_id` is used;
- the same frozen history requirements and engine/schema versions are used;
- the current or next candle never enters `feature_history`;
- a relevant candle gap or missing bar blocks evaluation;
- the persisted `feature_history_fingerprint` matches a deterministic replay;
- no research-only candidate, Challenger or stale Champion gains authority;
- Risk Guard semantics are unchanged;
- LIVE remains unchanged and unauthorized.

Passing this E2E is the acceptance criterion for removing
`paper_feature_history_unavailable` from an otherwise compatible stateful
Champion path.

## Runtime implementation status

The Shared Feature History Builder, strict completeness/continuity validation,
Historical Research migration and deterministic
`feature-history-fingerprint-v1` are implemented.

Historical Research and PAPER use the same source-agnostic history fingerprint:
the fingerprint describes the exact normalized OHLC history, cutoff and frozen
history requirement. Provenance identity is audited separately, so the same
Strategy Version, finalized candle content and snapshot anchor produce the same
`feature_history_fingerprint` in Research and PAPER.

The canonical immutable provenance source is
`public.finalized_candle_versions` with
`finalized-candle-provenance-v1`. Selected source candles are materialized as
append-only versions, and PAPER records both version IDs and content
fingerprints in its decision audit. The earlier
`public.finalized_feature_history_candles` table is retained only for
migration/backward compatibility and is not the canonical runtime source.

Migration `046_provenance_canonicalization.sql` preserves the two historical
`045_*` migrations unchanged and bridges every legacy candle fingerprint to a
canonical `finalized_candle_versions.id` through the append-only
`legacy_feature_history_candle_mappings` table. Legacy PAPER audit rows are
never rewritten. The migration fails atomically if a legacy audit fingerprint
cannot be mapped. Because the legacy candle schema did not persist VWAP, the
bridge records `vwap = NULL` rather than reconstructing a value from mutable
source tables.

The focused provider verification matrix covers future-candle exclusion,
cutoff enforcement, gaps, insufficient/duplicate/out-of-order history,
requirement/schema mismatch, provenance failure, fingerprint mismatch, exact
ACTIVE Champion identity, non-history bypass and Research/PAPER fingerprint
parity. Existing Historical Research no-lookahead tests remain in place.

The Stateful Champion PAPER E2E proves:

```text
source-grounded stateful research_rule_spec_v1
-> Shared Feature History Builder
-> immutable Strategy Version
-> Challenger
-> Champion
-> ACTIVE PAPER activation
-> finalized-candle PAPER provider
-> deterministic stateful signal
-> Activation Authority Gate
-> existing Risk Guard
-> PAPER fill
-> persisted audit + deterministic replay
```

Accordingly, the blanket activation incompatibility for every history/stateful
adapter is removed. Only history specs that satisfy the frozen source-grounded
runtime contract may become PAPER-compatible, and the runtime provider still
fails closed unless the exact current ACTIVE Champion, snapshot cutoff,
complete finalized history and matching Strategy Version are present.

Risk Guard semantics, Promotion Gate thresholds and LIVE authority remain
unchanged.
