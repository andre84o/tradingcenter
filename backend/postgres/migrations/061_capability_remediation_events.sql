begin;

alter table public.research_capability_approval_events
  drop constraint if exists
    research_capability_approval_events_event_type_check;

alter table public.research_capability_approval_events
  add constraint research_capability_approval_events_event_type_check
  check (
    event_type in (
      'auto_approved',
      'approval_requested',
      'operator_approved',
      'operator_rejected',
      'blocked',
      'no_action',
      'request_created',
      'remediation_queued',
      'remediation_blocked',
      'remediation_noop'
    )
  );

commit;
