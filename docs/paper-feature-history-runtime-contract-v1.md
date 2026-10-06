# PAPER Feature History Runtime Contract v1

Status: **frozen contract; runtime provider not implemented by this change**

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
- `strategy_version_mismatch`

The current activation block
`paper_feature_history_unavailable` stays in place until the shared builder,
immutable provenance and PAPER provider are implemented and verified.

## Next implementation boundary

The next step after this contract is a Shared Feature History Builder used by
both Historical Research and PAPER. Existing backtest history slicing should
move behind that shared implementation without changing historical
no-lookahead semantics.
