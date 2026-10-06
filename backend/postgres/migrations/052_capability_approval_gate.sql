begin;

create table if not exists public.research_capability_approval_requests (
  id bigserial primary key,
  request_fingerprint text not null unique,
  request_version text not null,
  gate_version text not null,
  decision_fingerprint text not null unique,
  candidate_id uuid not null,
  research_source_id uuid,
  normalized_feature_key text not null,
  build_disposition text not null,
  requested_action text not null,
  approval_class text not null,
  approval_mode text not null
    check (
      approval_mode in (
        'AUTO_POLICY',
        'OPERATOR',
        'BLOCKED',
        'NONE'
      )
    ),
  status text not null
    check (
      status in (
        'AUTO_APPROVED',
        'PENDING_OPERATOR_APPROVAL',
        'OPERATOR_APPROVED',
        'OPERATOR_REJECTED',
        'BLOCKED',
        'NO_ACTION'
      )
    ),
  operator_required boolean not null default false,
  next_stage_authorized boolean not null default false,
  generator_eligible boolean not null default false,
  gate_reason text not null,
  decision_snapshot jsonb not null default '{}'::jsonb,
  authority jsonb not null default '{}'::jsonb,
  reviewed_by text,
  review_reason text,
  reviewed_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists
  research_capability_approval_requests_status_idx
on public.research_capability_approval_requests (
  status,
  approval_mode,
  created_at desc
);

create index if not exists
  research_capability_approval_requests_candidate_idx
on public.research_capability_approval_requests (
  candidate_id,
  normalized_feature_key,
  created_at desc
);

create table if not exists public.research_capability_approval_events (
  id bigserial primary key,
  event_fingerprint text not null unique,
  request_fingerprint text not null references
    public.research_capability_approval_requests(request_fingerprint),
  decision_fingerprint text not null,
  candidate_id uuid not null,
  normalized_feature_key text not null,
  event_type text not null
    check (
      event_type in (
        'auto_approved',
        'approval_requested',
        'operator_approved',
        'operator_rejected',
        'blocked',
        'no_action',
        'request_created'
      )
    ),
  status text not null,
  actor text not null,
  reason text,
  payload jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create index if not exists
  research_capability_approval_events_request_idx
on public.research_capability_approval_events (
  request_fingerprint,
  created_at,
  id
);

commit;
