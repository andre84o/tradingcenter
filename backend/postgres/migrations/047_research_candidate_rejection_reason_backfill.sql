begin;

-- Historical Research candidates that completed walk-forward validation could
-- be rejected by Challenger eligibility without a top-level rejection_reason.
-- Preserve every existing validation field and add only the missing diagnostic
-- summary. This does not change eligibility, strategy results, PAPER state,
-- Champion state, or execution authority.
with targets as (
  select
    sc.id,
    coalesce(
      nullif(
        sc.validation_summary
          -> 'challenger_eligibility'
          ->> 'reason',
        ''
      ),
      'challenger_eligibility_failed'
    ) as rejection_reason,
    coalesce(
      (
        select jsonb_agg(check_entry.key order by check_entry.key)
        from jsonb_each(
          coalesce(
            sc.validation_summary
              -> 'challenger_eligibility'
              -> 'checks',
            '{}'::jsonb
          )
        ) as check_entry(key, value)
        where check_entry.value ->> 'passed' = 'false'
      ),
      '[]'::jsonb
    ) as failed_challenger_checks
  from public.strategy_candidates sc
  where sc.status = 'rejected'
    and sc.validation_summary ->> 'final_status' = 'rejected'
    and coalesce(
          sc.validation_summary ->> 'rejection_reason',
          ''
        ) = ''
    and coalesce(
          (
            sc.validation_summary
              -> 'challenger_eligibility'
              ->> 'eligible'
          )::boolean,
          false
        ) = false
    and sc.validation_summary ? 'challenger_eligibility'
)
update public.strategy_candidates sc
set
  validation_summary = jsonb_set(
    jsonb_set(
      sc.validation_summary,
      '{rejection_reason}',
      to_jsonb(targets.rejection_reason),
      true
    ),
    '{failed_challenger_checks}',
    targets.failed_challenger_checks,
    true
  ),
  updated_at = now()
from targets
where sc.id = targets.id;

commit;
