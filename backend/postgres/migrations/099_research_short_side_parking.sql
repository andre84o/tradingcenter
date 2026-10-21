-- Research Learning: park short and two-sided candidates instead of
-- rejecting them (docs/research-document-books.md, "Direction";
-- docs/architecture.md, "Research candidate direction").
--
-- The research backtest adapter is long-only spot. Until now every candidate
-- whose direction was not 'long' was rejected by candidate validation with
-- rejection_reason 'long_only_spot_adapter', although its rules were fine.
-- New code parks such candidates as status 'needs_feature' with
-- validation_summary.feature_gap.feature = 'short_side_execution', so they
-- stay re-testable once short execution and a short-capable backtest
-- adapter exist. This migration moves the existing ones to the same state:
--
-- * Only research candidates with status 'rejected', rejection_reason
--   'long_only_spot_adapter' and adapter_blockers exactly
--   ["long_only_spot_adapter"] are moved. A candidate with any other hard
--   blocker (contradictory rules, invalid exit policy, no timeframes, ...)
--   stays rejected.
-- * The old reason is kept as validation_summary.previous_rejection_reason;
--   rejection_reason is removed; final_status becomes 'needs_feature'.
-- * One research_feature_gaps row per moved candidate records the known
--   external capability gap (normalized_feature_key 'short_side_execution',
--   gap_domain 'external_gap', gap_code 'SHORT_SIDE_EXECUTION_MISSING',
--   status 'blocked', resolver_version 'short-side-park-v1'). The Feature
--   Builder, schema re-extraction, the capability backfill, B1 and the AI
--   code repair never act on it.
--
-- Idempotent: a second run finds no matching rejected candidate and the gap
-- insert does nothing on conflict. No PAPER/LIVE, Risk Guard, order or
-- activation table is touched, and nothing here enables short trading.
begin;

update public.strategy_candidates
set
  status = 'needs_feature',
  validation_summary =
    (coalesce(validation_summary, '{}'::jsonb) - 'rejection_reason')
    || jsonb_build_object(
      'final_status', 'needs_feature',
      'stage', 'direction_parked',
      'adapter_blockers', '[]'::jsonb,
      'previous_rejection_reason', 'long_only_spot_adapter',
      'previous_adapter_blockers',
        coalesce(validation_summary -> 'adapter_blockers', '[]'::jsonb),
      'feature_gap', jsonb_build_object(
        'feature', 'short_side_execution',
        'reason',
          case
            when lower(coalesce(genome #>> '{rule_spec,direction}', ''))
                 = 'short'
            then 'short_side_execution_not_supported'
            else 'direction_ambiguous'
          end,
        'required_features', '[]'::jsonb,
        'concept_evidence', '[]'::jsonb,
        'next_action',
          case
            when lower(coalesce(genome #>> '{rule_spec,direction}', ''))
                 = 'short'
            then 'await_short_side_execution_support'
            else 'resolve_direction_from_source_evidence'
          end,
        'resume_policy',
          'revalidate_after_short_execution_and_short_backtest_adapter',
        'resolutions', '[]'::jsonb,
        'field', 'direction',
        'observed_value',
          coalesce(
            nullif(lower(genome #>> '{rule_spec,direction}'), ''),
            'unspecified'
          ),
        'allowed_values', '["long"]'::jsonb,
        'direction_ambiguous',
          lower(coalesce(genome #>> '{rule_spec,direction}', ''))
            <> 'short',
        'execution_authority', false
      ),
      'challenger_eligibility',
        coalesce(
          validation_summary -> 'challenger_eligibility',
          '{}'::jsonb
        )
        || jsonb_build_object(
          'eligible', false,
          'paper_promotion_allowed', false,
          'reason',
            case
              when lower(coalesce(genome #>> '{rule_spec,direction}', ''))
                   = 'short'
              then 'short_side_execution_not_supported'
              else 'direction_ambiguous'
            end
        ),
      'paper_promotion_allowed', false
    ),
  updated_at = now()
where origin_type = 'research_source'
  and status = 'rejected'
  and validation_summary ->> 'rejection_reason' = 'long_only_spot_adapter'
  and coalesce(validation_summary -> 'adapter_blockers', 'null'::jsonb)
    = '["long_only_spot_adapter"]'::jsonb
  and lower(coalesce(genome #>> '{rule_spec,direction}', '')) <> 'long';

insert into public.research_feature_gaps (
  candidate_id,
  research_source_id,
  feature_key,
  normalized_feature_key,
  status,
  resolver_version,
  registry_version,
  resolution,
  source_evidence,
  gap_domain,
  gap_code,
  capability_ir,
  capability_classifier_version
)
select
  c.id,
  c.research_source_id,
  'short_side_execution',
  'short_side_execution',
  'blocked',
  'short-side-park-v1',
  'short-side-park-v1',
  jsonb_build_object(
    'feature_key', 'short_side_execution',
    'status', 'blocked',
    'reason', c.validation_summary #>> '{feature_gap,reason}',
    'observed_direction',
      c.validation_summary #>> '{feature_gap,observed_value}',
    'direction_ambiguous',
      coalesce(
        (c.validation_summary #>> '{feature_gap,direction_ambiguous}')::boolean,
        true
      ),
    'requires',
      '["short_side_execution", "short_capable_backtest_adapter"]'::jsonb,
    'auto_repair', false,
    'execution_authority', false
  ),
  '[]'::jsonb,
  'external_gap',
  'SHORT_SIDE_EXECUTION_MISSING',
  jsonb_build_object(
    'target', jsonb_build_object(
      'key', 'execution.short_side',
      'mode', 'execution_capability',
      'builder_status', 'blocked',
      'builder_reason', c.validation_summary #>> '{feature_gap,reason}'
    ),
    'missing_requirements', jsonb_build_array(
      jsonb_build_object(
        'requirement_key', 'execution.short_side',
        'requirement_type', 'capability',
        'role', 'target',
        'resolution', jsonb_build_object(
          'reason', c.validation_summary #>> '{feature_gap,reason}'
        )
      ),
      jsonb_build_object(
        'requirement_key', 'analysis.backtest.short_side_adapter',
        'requirement_type', 'capability',
        'role', 'dependency',
        'resolution', jsonb_build_object(
          'reason', 'long_only_spot_adapter'
        )
      )
    ),
    'policy', 'short-side-park-v1'
  ),
  'short-side-park-v1'
from public.strategy_candidates c
where c.origin_type = 'research_source'
  and c.status = 'needs_feature'
  and c.validation_summary #>> '{feature_gap,feature}' = 'short_side_execution'
on conflict (candidate_id, normalized_feature_key) do nothing;

commit;
