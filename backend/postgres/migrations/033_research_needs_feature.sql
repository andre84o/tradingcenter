begin;

alter table public.strategy_candidates
  drop constraint if exists strategy_candidates_status_check;

alter table public.strategy_candidates
  add constraint strategy_candidates_status_check
  check (
    status in (
      'draft',
      'queued_backtest',
      'backtesting',
      'walk_forward',
      'validated',
      'needs_feature',
      'rejected',
      'challenger',
      'promoted',
      'archived'
    )
  );

update public.strategy_candidates
set
  status = 'needs_feature',
  validation_summary =
    (coalesce(validation_summary, '{}'::jsonb) - 'rejection_reason')
    || jsonb_build_object(
      'final_status', 'needs_feature',
      'feature_gap', jsonb_build_object(
        'reason', 'feature_support_required',
        'required_features',
          coalesce(
            genome #> '{rule_spec,required_features}',
            '[]'::jsonb
          ),
        'concept_evidence',
          coalesce(evidence -> 'concepts', '[]'::jsonb),
        'next_action', 'implement_feature_adapter',
        'resume_policy', 'reextract_source_after_feature_support'
      ),
      'challenger_eligibility',
        coalesce(
          validation_summary -> 'challenger_eligibility',
          '{}'::jsonb
        )
        || jsonb_build_object(
          'eligible', false,
          'paper_promotion_allowed', false,
          'reason', 'feature_support_required'
        )
    ),
  updated_at = now()
where origin_type = 'research_source'
  and status = 'rejected'
  and validation_summary ->> 'rejection_reason'
    = 'missing_or_unsupported_features';

commit;
